// Mini Warehouse Twin - live MQTT telemetry feed (design/gdd/mini-warehouse-twin.md, R4).

#pragma once

#include "CoreMinimal.h"
#include "Subsystems/WorldSubsystem.h"
#include "Feed/TwinFeedParsing.h"
#include "Feed/TwinFeedTypes.h"
#include "TwinFeedSubsystem.generated.h"

class IMQTTClient;
struct FTwinFeedInbox;

DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FOnTwinFeedSample, const FAgvSample&, Sample);
DECLARE_DYNAMIC_MULTICAST_DELEGATE_OneParam(FOnTwinFeedStatusChanged, ETwinFeedStatus, NewStatus);
DECLARE_DYNAMIC_MULTICAST_DELEGATE(FOnTwinFeedRestarted);

/**
 * Owns the engine MQTT client for the live AGV feed and hands samples to Blueprint on the game thread.
 *
 * The 5.8.3 MQTT plugin delivers messages on task-graph threads and never acknowledges QoS > 0,
 * so this subsystem subscribes at QoS 0, queues raw payloads from the receive thread, and parses
 * and broadcasts them in Tick. Never bind gameplay logic to the plugin's Blueprint MQTT nodes.
 * Exists only in Game and PIE worlds.
 */
UCLASS()
class SAS_DT_DEMO_API UTwinFeedSubsystem : public UTickableWorldSubsystem
{
	GENERATED_BODY()

public:
	/** Fired on the game thread for every accepted sample, in sequence order. */
	UPROPERTY(BlueprintAssignable, Category = "Twin|Feed")
	FOnTwinFeedSample OnSample;

	/**
	 * Fired on the game thread, after OnSample, for samples whose Event is not empty. Also fired for a
	 * late (reordered) event sample that was too old to use as a pose, so handlers must be idempotent
	 * (dedupe LOAD_DROPPED by LoadId).
	 */
	UPROPERTY(BlueprintAssignable, Category = "Twin|Feed")
	FOnTwinFeedSample OnEvent;

	/** Fired when the feed status changes (Disconnected, Connecting, Live, Stale). */
	UPROPERTY(BlueprintAssignable, Category = "Twin|Feed")
	FOnTwinFeedStatusChanged OnFeedStatusChanged;

	/** Fired when the replayer restarted its run (sequence and feed time went backwards). Reset KPIs and trails. */
	UPROPERTY(BlueprintAssignable, Category = "Twin|Feed")
	FOnTwinFeedRestarted OnFeedRestarted;

	/** Seconds without a message before the feed is reported Stale. */
	UPROPERTY(BlueprintReadWrite, Category = "Twin|Feed")
	float StaleTimeoutSeconds = 2.0f;

	/** Seconds without a message (or without a successful connect) before the client is recreated. */
	UPROPERTY(BlueprintReadWrite, Category = "Twin|Feed")
	float ReconnectTimeoutSeconds = 5.0f;

	/** A backwards jump in feed time larger than this, with an older sequence, is treated as a replayer restart. */
	UPROPERTY(BlueprintReadWrite, Category = "Twin|Feed")
	float RestartThresholdSeconds = 2.0f;

	/**
	 * Connects to the broker and subscribes to Topic at QoS 0. Use 127.0.0.1, not localhost
	 * (the plugin socket is IPv4 only). Safe to call again to switch broker or topic; a call with
	 * unchanged settings while Connecting or Live is ignored.
	 */
	UFUNCTION(BlueprintCallable, Category = "Twin|Feed")
	void ConnectMqtt(const FString& Host = TEXT("127.0.0.1"), int32 Port = 1883, const FString& Topic = TEXT("twin/agv/AGV-01/telemetry"));

	/** Disconnects and stops reconnect attempts. */
	UFUNCTION(BlueprintCallable, Category = "Twin|Feed")
	void DisconnectMqtt();

	/** Current feed health. */
	UFUNCTION(BlueprintPure, Category = "Twin|Feed")
	ETwinFeedStatus GetStatus() const { return Status; }

	/** Payloads that were not valid feed JSON since the last connect. */
	UFUNCTION(BlueprintPure, Category = "Twin|Feed")
	int32 GetParseErrorCount() const { return ParseErrorCount; }

	/** Duplicate or reordered samples discarded since the last connect. */
	UFUNCTION(BlueprintPure, Category = "Twin|Feed")
	int32 GetDroppedSampleCount() const { return DroppedSampleCount; }

	/** Samples accepted and broadcast since the last connect. */
	UFUNCTION(BlueprintPure, Category = "Twin|Feed")
	int32 GetAcceptedSampleCount() const { return AcceptedSampleCount; }

	/** Writes status and counters to the log (console: Twin.Feed.Stats). */
	void LogStats() const;

	// UTickableWorldSubsystem
	virtual void Deinitialize() override;
	virtual void Tick(float DeltaTime) override;
	virtual TStatId GetStatId() const override;

protected:
	virtual bool DoesSupportWorldType(const EWorldType::Type WorldType) const override;

private:
	/** Always creates a fresh plugin client (bForceNew); the module caches one weak client per URL. */
	void CreateClient(bool bAnnounceConnecting);
	/** Detaches the current client and retires it without destroying it on a plugin thread. */
	void ReleaseClient();
	void SetStatus(ETwinFeedStatus NewStatus);
	void DrainInbox();
	void UpdateWatchdog();

	TSharedPtr<IMQTTClient, ESPMode::ThreadSafe> Client;
	TSharedPtr<FTwinFeedInbox, ESPMode::ThreadSafe> Inbox;

	FString BrokerHost;
	int32 BrokerPort = 1883;
	FString FeedTopic;
	bool bWantConnection = false;

	ETwinFeedStatus Status = ETwinFeedStatus::Disconnected;

	/** First connect result of the current client (EMQTTConnectReturnCode), or -1 while pending. */
	int32 ClientConnectResult = -1;

	/** Incremented whenever the client is released; guards DrainInbox against re-entrant Blueprint handlers. */
	uint32 ClientGeneration = 0;

	/** Sequence ordering and replayer-restart detection. */
	TwinFeed::FSequenceGate Gate;
	double LastMessageWallTime = 0.0;
	double ConnectStartWallTime = 0.0;
	int32 ParseErrorCount = 0;
	int32 DroppedSampleCount = 0;
	int32 AcceptedSampleCount = 0;
};
