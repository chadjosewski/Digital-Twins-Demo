// Mini Warehouse Twin - live MQTT telemetry feed.

#include "Feed/TwinFeedSubsystem.h"

#include "Containers/Queue.h"
#include "Containers/Ticker.h"
#include "Engine/World.h"
#include "HAL/IConsoleManager.h"
#include "HAL/PlatformTime.h"
#include "IMQTTClient.h"
#include "IMQTTCoreModule.h"
#include "MQTTClientMessage.h"
#include "MQTTShared.h"
#include "SAS_DT_Demo.h"

#include <atomic>

/**
 * Shared between the MQTT receive threads and the game thread. The plugin-side lambdas hold only
 * a weak pointer to it, never to the subsystem, so once the inbox is released they are inert.
 */
struct FTwinFeedInbox
{
	TQueue<FString, EQueueMode::Mpsc> Payloads;

	/** Last connect result (EMQTTConnectReturnCode), or -1 when none is pending. */
	std::atomic<int32> PendingConnectResult{ -1 };
};

namespace
{
	constexpr int32 ConnectAccepted = static_cast<int32>(EMQTTConnectReturnCode::Accepted);

	/**
	 * Clients released before their connect was accepted. Such a client can still hold itself alive
	 * from its own plugin thread (pending connect future), and destroying it there or while its thread
	 * sleeps in OpenSocket hangs or crashes. They are parked here and never destroyed: a bounded leak of
	 * one client per outage or reconnect request. Heap-allocated so no static destructor runs at exit.
	 */
	TArray<TSharedPtr<IMQTTClient, ESPMode::ThreadSafe>>& ParkedClients()
	{
		static TArray<TSharedPtr<IMQTTClient, ESPMode::ThreadSafe>>* Parked = new TArray<TSharedPtr<IMQTTClient, ESPMode::ThreadSafe>>();
		return *Parked;
	}
}

void UTwinFeedSubsystem::ConnectMqtt(const FString& Host, int32 Port, const FString& Topic)
{
	const bool bSameTarget = Host == BrokerHost && Port == BrokerPort && Topic == FeedTopic;
	if (bWantConnection && bSameTarget && (Status == ETwinFeedStatus::Connecting || Status == ETwinFeedStatus::Live))
	{
		UE_LOG(LogTwin, Verbose, TEXT("ConnectMqtt ignored: already %s to %s:%d"), *UEnum::GetValueAsString(Status), *Host, Port);
		return;
	}

	BrokerHost = Host;
	BrokerPort = Port;
	FeedTopic = Topic;
	bWantConnection = true;
	ParseErrorCount = 0;
	DroppedSampleCount = 0;
	AcceptedSampleCount = 0;
	Gate.Reset();
	Gate.RestartThresholdSeconds = RestartThresholdSeconds;
	LastMessageWallTime = 0.0;
	CreateClient(/*bAnnounceConnecting*/ true);
}

void UTwinFeedSubsystem::DisconnectMqtt()
{
	bWantConnection = false;
	ReleaseClient();
	SetStatus(ETwinFeedStatus::Disconnected);
}

void UTwinFeedSubsystem::Deinitialize()
{
	bWantConnection = false;
	ReleaseClient();
	Super::Deinitialize();
}

bool UTwinFeedSubsystem::DoesSupportWorldType(const EWorldType::Type WorldType) const
{
	return WorldType == EWorldType::Game || WorldType == EWorldType::PIE;
}

TStatId UTwinFeedSubsystem::GetStatId() const
{
	RETURN_QUICK_DECLARE_CYCLE_STAT(UTwinFeedSubsystem, STATGROUP_Tickables);
}

void UTwinFeedSubsystem::Tick(float DeltaTime)
{
	Super::Tick(DeltaTime);

	if (Inbox.IsValid())
	{
		const int32 ConnectResult = Inbox->PendingConnectResult.exchange(-1);
		if (ConnectResult >= 0 && ClientConnectResult < 0)
		{
			ClientConnectResult = ConnectResult;
			if (ConnectResult == ConnectAccepted)
			{
				UE_LOG(LogTwin, Log, TEXT("MQTT connected to %s:%d"), *BrokerHost, BrokerPort);
			}
			else
			{
				UE_LOG(LogTwin, Warning, TEXT("MQTT connect to %s:%d refused (code %d); retrying in %.1f s"),
					*BrokerHost, BrokerPort, ConnectResult, ReconnectTimeoutSeconds);
				SetStatus(ETwinFeedStatus::Disconnected);
			}
		}
		DrainInbox();
	}

	UpdateWatchdog();
}

void UTwinFeedSubsystem::CreateClient(bool bAnnounceConnecting)
{
	ReleaseClient();
	if (!bWantConnection)
	{
		return;
	}

	Inbox = MakeShared<FTwinFeedInbox, ESPMode::ThreadSafe>();
	ConnectStartWallTime = FPlatformTime::Seconds();
	ClientConnectResult = -1;

	if (bAnnounceConnecting)
	{
		SetStatus(ETwinFeedStatus::Connecting);
		// A status handler may have disconnected or reconnected us.
		if (!bWantConnection || !Inbox.IsValid() || Client.IsValid())
		{
			return;
		}
	}

	// Always a fresh client: the module caches one weak client per URL, and reusing a released or
	// still-connecting one returns null or queues a second CONNECT (fatal checkNoEntry in the plugin).
	Client = IMQTTCoreModule::Get().GetOrCreateClient(FMQTTURL(BrokerHost, static_cast<uint32>(BrokerPort)), /*bForceNew*/ true);
	if (!Client.IsValid())
	{
		UE_LOG(LogTwin, Error, TEXT("MQTT client could not be created for %s:%d"), *BrokerHost, BrokerPort);
		Inbox.Reset();
		SetStatus(ETwinFeedStatus::Disconnected);
		return;
	}

	// Bind before Connect so no message is missed. Runs on MQTT/task-graph threads: only enqueue.
	const TWeakPtr<FTwinFeedInbox, ESPMode::ThreadSafe> WeakInbox = Inbox;
	Client->OnMessage().AddLambda([WeakInbox](const FMQTTClientMessage& Message)
	{
		if (const TSharedPtr<FTwinFeedInbox, ESPMode::ThreadSafe> PinnedInbox = WeakInbox.Pin())
		{
			PinnedInbox->Payloads.Enqueue(Message.GetPayloadAsString());
		}
	});

	const TWeakPtr<IMQTTClient, ESPMode::ThreadSafe> WeakClient = Client;
	const FString Topic = FeedTopic;
	Client->Connect().Next([WeakInbox, WeakClient, Topic](EMQTTConnectReturnCode ReturnCode)
	{
		// Released clients must not subscribe; the subsystem owns the client while the inbox is alive.
		const TSharedPtr<FTwinFeedInbox, ESPMode::ThreadSafe> PinnedInbox = WeakInbox.Pin();
		if (!PinnedInbox.IsValid())
		{
			return;
		}
		if (ReturnCode == EMQTTConnectReturnCode::Accepted)
		{
			if (const TSharedPtr<IMQTTClient, ESPMode::ThreadSafe> PinnedClient = WeakClient.Pin())
			{
				// QoS 0 only: the 5.8.3 plugin never acknowledges incoming QoS > 0 messages.
				PinnedClient->Subscribe({ TPair<FString, EMQTTQualityOfService>(Topic, EMQTTQualityOfService::Once) });
			}
		}
		PinnedInbox->PendingConnectResult.store(static_cast<int32>(ReturnCode));
	});

	UE_LOG(LogTwin, Log, TEXT("MQTT connecting to %s:%d, topic '%s'"), *BrokerHost, BrokerPort, *FeedTopic);
}

void UTwinFeedSubsystem::ReleaseClient()
{
	++ClientGeneration;

	// Releasing the inbox makes the plugin-side lambdas inert (they only hold weak pointers).
	Inbox.Reset();

	if (Client.IsValid())
	{
		TSharedPtr<IMQTTClient, ESPMode::ThreadSafe> OldClient = MoveTemp(Client);
		Client.Reset();
		OldClient->Disconnect();

		if (ClientConnectResult == ConnectAccepted)
		{
			// Connected: its thread is in ProcessMessages, so destroying it on the game thread is safe.
			// Wait ~1 s so in-flight message tasks (which capture the raw client) and the DISCONNECT finish.
			FTSTicker::GetCoreTicker().AddTicker(FTickerDelegate::CreateLambda(
				[HeldClient = MoveTemp(OldClient)](float) mutable
				{
					HeldClient.Reset();
					return false;
				}), 1.0f);
		}
		else
		{
			ParkedClients().Add(MoveTemp(OldClient));
		}
	}

	ClientConnectResult = -1;
}

void UTwinFeedSubsystem::SetStatus(ETwinFeedStatus NewStatus)
{
	if (Status == NewStatus)
	{
		return;
	}
	Status = NewStatus;
	UE_LOG(LogTwin, Log, TEXT("Feed status: %s"), *UEnum::GetValueAsString(NewStatus));
	OnFeedStatusChanged.Broadcast(NewStatus);
}

void UTwinFeedSubsystem::DrainInbox()
{
	// Any broadcast below may run Blueprint code that disconnects or reconnects; stop if it did.
	const uint32 Generation = ClientGeneration;
	auto ClientChanged = [this, Generation]() { return Generation != ClientGeneration || !Inbox.IsValid(); };

	FString Payload;
	while (!ClientChanged() && Inbox->Payloads.Dequeue(Payload))
	{
		FAgvSample Sample;
		if (!TwinFeed::ParseSampleJson(Payload, Sample))
		{
			++ParseErrorCount;
			UE_LOG(LogTwin, Verbose, TEXT("Discarded unparseable payload: %s"), *Payload.Left(200));
			continue;
		}

		const TwinFeed::ESequenceDecision Decision = Gate.Submit(Sample.Seq, Sample.T);
		if (Decision == TwinFeed::ESequenceDecision::Drop)
		{
			++DroppedSampleCount;
			// A reordered sample is too old to use as a pose, but its event must not be lost (F1).
			// Restart candidates are excluded: they belong to the next run.
			if (!Gate.bRestartPending && Sample.Seq < Gate.LastSeq && !Sample.Event.IsEmpty())
			{
				OnEvent.Broadcast(Sample);
				if (ClientChanged()) { return; }
			}
			continue;
		}

		if (Decision == TwinFeed::ESequenceDecision::Restart)
		{
			UE_LOG(LogTwin, Log, TEXT("Feed restart detected at seq %lld, t %.2f"), Sample.Seq, Sample.T);
			OnFeedRestarted.Broadcast();
			if (ClientChanged()) { return; }
		}

		LastMessageWallTime = FPlatformTime::Seconds();
		SetStatus(ETwinFeedStatus::Live);
		if (ClientChanged()) { return; }

		++AcceptedSampleCount;
		if (AcceptedSampleCount % 100 == 0)
		{
			UE_LOG(LogTwin, Log, TEXT("Feed: %d samples accepted (last seq %lld, t %.1f s, state %s)"),
				AcceptedSampleCount, Sample.Seq, Sample.T, *Sample.State);
		}

		OnSample.Broadcast(Sample);
		if (ClientChanged()) { return; }

		if (!Sample.Event.IsEmpty())
		{
			OnEvent.Broadcast(Sample);
		}
	}
}

void UTwinFeedSubsystem::UpdateWatchdog()
{
	if (!bWantConnection)
	{
		return;
	}

	const double Now = FPlatformTime::Seconds();
	const double SinceConnect = Now - ConnectStartWallTime;
	const double Reference = LastMessageWallTime > ConnectStartWallTime ? LastMessageWallTime : ConnectStartWallTime;
	const double Silence = Now - Reference;

	if (Status == ETwinFeedStatus::Live && Silence > StaleTimeoutSeconds)
	{
		SetStatus(ETwinFeedStatus::Stale);
	}
	if (Status == ETwinFeedStatus::Connecting && SinceConnect > ReconnectTimeoutSeconds)
	{
		// Broker down: the plugin keeps retrying the socket for this client; report it and wait.
		SetStatus(ETwinFeedStatus::Disconnected);
	}
	if (!bWantConnection || ClientConnectResult < 0)
	{
		// Never recreate while a connect is pending (CL-1): one client per outage.
		return;
	}

	const bool bRefused = ClientConnectResult != ConnectAccepted;
	const bool bLost = !bRefused && Client.IsValid() && !Client->IsConnected();
	if ((bRefused || bLost) && Status != ETwinFeedStatus::Live && SinceConnect > ReconnectTimeoutSeconds)
	{
		UE_LOG(LogTwin, Log, TEXT("MQTT client %s; recreating"), bRefused ? TEXT("refused") : TEXT("disconnected"));
		CreateClient(/*bAnnounceConnecting*/ false);
	}
}

void UTwinFeedSubsystem::LogStats() const
{
	UE_LOG(LogTwin, Display, TEXT("Feed stats: status=%s accepted=%d dropped=%d parse_errors=%d last_seq=%lld last_t=%.2f broker=%s:%d topic=%s parked_clients=%d"),
		*UEnum::GetValueAsString(Status), AcceptedSampleCount, DroppedSampleCount, ParseErrorCount,
		Gate.LastSeq, Gate.LastT, *BrokerHost, BrokerPort, *FeedTopic, ParkedClients().Num());
}

namespace
{
	UTwinFeedSubsystem* FindFeedSubsystem(UWorld* World, const TCHAR* Command)
	{
		UTwinFeedSubsystem* Feed = World ? World->GetSubsystem<UTwinFeedSubsystem>() : nullptr;
		if (!Feed)
		{
			UE_LOG(LogTwin, Warning, TEXT("%s: no feed subsystem in this world (it exists in Game and PIE worlds only)"), Command);
		}
		return Feed;
	}

	FAutoConsoleCommandWithWorldAndArgs GTwinFeedConnectCommand(
		TEXT("Twin.Feed.Connect"),
		TEXT("Connect the AGV feed. Twin.Feed.Connect [Host=127.0.0.1] [Port=1883] [Topic=twin/agv/AGV-01/telemetry]"),
		FConsoleCommandWithWorldAndArgsDelegate::CreateLambda([](const TArray<FString>& Args, UWorld* World)
		{
			if (UTwinFeedSubsystem* Feed = FindFeedSubsystem(World, TEXT("Twin.Feed.Connect")))
			{
				const FString Host = Args.IsValidIndex(0) ? Args[0] : FString(TEXT("127.0.0.1"));
				const int32 Port = Args.IsValidIndex(1) ? FCString::Atoi(*Args[1]) : 1883;
				const FString Topic = Args.IsValidIndex(2) ? Args[2] : FString(TEXT("twin/agv/AGV-01/telemetry"));
				Feed->ConnectMqtt(Host, Port, Topic);
			}
		}));

	FAutoConsoleCommandWithWorldAndArgs GTwinFeedStatsCommand(
		TEXT("Twin.Feed.Stats"),
		TEXT("Log AGV feed status and counters."),
		FConsoleCommandWithWorldAndArgsDelegate::CreateLambda([](const TArray<FString>& Args, UWorld* World)
		{
			if (const UTwinFeedSubsystem* Feed = FindFeedSubsystem(World, TEXT("Twin.Feed.Stats")))
			{
				Feed->LogStats();
			}
		}));
}
