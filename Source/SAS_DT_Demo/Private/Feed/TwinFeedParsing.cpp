// Mini Warehouse Twin - pure feed parsing.

#include "Feed/TwinFeedParsing.h"

#include "Dom/JsonObject.h"
#include "Misc/DefaultValueHelper.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"

namespace TwinFeed
{
	namespace
	{
		/** Largest integer a double represents exactly (2^53). */
		constexpr double MaxExactSeq = 9007199254740992.0;

		bool HasDigit(const FString& Text)
		{
			for (const TCHAR Char : Text)
			{
				if (FChar::IsDigit(Char))
				{
					return true;
				}
			}
			return false;
		}

		/** Strict numeric parse: [+-]d[.d][e[+-]d], at least one digit, finite. Rejects "-", ".", "1.2x". */
		bool TryParseDouble(const FString& Text, double& OutValue)
		{
			const FString Trimmed = Text.TrimStartAndEnd();
			double Value = 0.0;
			if (!HasDigit(Trimmed) || !FDefaultValueHelper::ParseDouble(Trimmed, Value) || !FMath::IsFinite(Value))
			{
				return false;
			}
			OutValue = Value;
			return true;
		}

		bool TryParseInt64(const FString& Text, int64& OutValue)
		{
			const FString Trimmed = Text.TrimStartAndEnd();
			if (!HasDigit(Trimmed) || !Trimmed.IsNumeric() || Trimmed.Contains(TEXT(".")))
			{
				return false;
			}
			OutValue = FCString::Atoi64(*Trimmed);
			return true;
		}

		bool TryGetNumber(const TSharedPtr<FJsonObject>& Object, const TCHAR* Key, double& OutValue)
		{
			const TSharedPtr<FJsonValue> Value = Object->TryGetField(Key);
			if (!Value.IsValid() || Value->Type != EJson::Number || !FMath::IsFinite(Value->AsNumber()))
			{
				return false;
			}
			OutValue = Value->AsNumber();
			return true;
		}

		FString GetStringOrEmpty(const TSharedPtr<FJsonObject>& Object, const TCHAR* Key)
		{
			FString Out;
			Object->TryGetStringField(Key, Out);
			return Out;
		}
	}

	bool ParseSampleJson(const FString& Json, FAgvSample& OutSample)
	{
		TSharedPtr<FJsonObject> Object;
		const TSharedRef<TJsonReader<TCHAR>> Reader = TJsonReaderFactory<TCHAR>::Create(Json);
		if (!FJsonSerializer::Deserialize(Reader, Object) || !Object.IsValid())
		{
			return false;
		}

		double Seq = 0.0;
		FAgvSample Sample;
		if (!TryGetNumber(Object, TEXT("seq"), Seq)
			|| !TryGetNumber(Object, TEXT("t"), Sample.T)
			|| !TryGetNumber(Object, TEXT("x"), Sample.X)
			|| !TryGetNumber(Object, TEXT("y"), Sample.Y)
			|| !TryGetNumber(Object, TEXT("theta"), Sample.Theta))
		{
			return false;
		}
		if (Seq < 0.0 || Seq > MaxExactSeq || Seq != FMath::FloorToDouble(Seq))
		{
			return false;
		}
		Sample.Seq = static_cast<int64>(Seq);

		TryGetNumber(Object, TEXT("speed"), Sample.Speed);
		Sample.State = GetStringOrEmpty(Object, TEXT("state"));
		Sample.Event = GetStringOrEmpty(Object, TEXT("event"));
		Sample.LoadId = GetStringOrEmpty(Object, TEXT("load_id"));
		Sample.MissionId = GetStringOrEmpty(Object, TEXT("mission_id"));

		OutSample = MoveTemp(Sample);
		return true;
	}

	bool ParseFeedCsv(const FString& Text, TArray<FAgvSample>& OutSamples, int32& OutSkippedRows, FString* OutError, TArray<int32>* OutSkippedLines)
	{
		OutSamples.Reset();
		OutSkippedRows = 0;
		if (OutSkippedLines)
		{
			OutSkippedLines->Reset();
		}

		// Keep empty lines so indices map to file line numbers; blank lines are skipped below.
		TArray<FString> Lines;
		Text.ParseIntoArrayLines(Lines, /*InCullEmpty*/ false);

		int32 HeaderIndex = INDEX_NONE;
		for (int32 Index = 0; Index < Lines.Num(); ++Index)
		{
			if (!Lines[Index].TrimStartAndEnd().IsEmpty())
			{
				HeaderIndex = Index;
				break;
			}
		}
		if (HeaderIndex == INDEX_NONE)
		{
			if (OutError) { *OutError = TEXT("CSV is empty"); }
			return false;
		}

		TArray<FString> Header;
		Lines[HeaderIndex].TrimStartAndEnd().ParseIntoArray(Header, TEXT(","), /*InCullEmpty*/ false);
		TMap<FString, int32> Columns;
		for (int32 Index = 0; Index < Header.Num(); ++Index)
		{
			Columns.Add(Header[Index].TrimStartAndEnd().ToLower(), Index);
		}

		for (const TCHAR* Required : { TEXT("t"), TEXT("x"), TEXT("y"), TEXT("theta") })
		{
			if (!Columns.Contains(Required))
			{
				if (OutError) { *OutError = FString::Printf(TEXT("CSV header is missing required column '%s'"), Required); }
				return false;
			}
		}

		auto ColumnOf = [&Columns](const TCHAR* Name) { const int32* Found = Columns.Find(Name); return Found ? *Found : INDEX_NONE; };
		const int32 ColSeq = ColumnOf(TEXT("seq"));
		const int32 ColT = ColumnOf(TEXT("t"));
		const int32 ColX = ColumnOf(TEXT("x"));
		const int32 ColY = ColumnOf(TEXT("y"));
		const int32 ColTheta = ColumnOf(TEXT("theta"));
		const int32 ColSpeed = ColumnOf(TEXT("speed"));
		const int32 ColState = ColumnOf(TEXT("state"));
		const int32 ColEvent = ColumnOf(TEXT("event"));
		const int32 ColLoad = ColumnOf(TEXT("load_id"));
		const int32 ColMission = ColumnOf(TEXT("mission_id"));

		auto SkipLine = [&OutSkippedRows, OutSkippedLines](int32 LineIndex)
		{
			++OutSkippedRows;
			if (OutSkippedLines)
			{
				OutSkippedLines->Add(LineIndex + 1);
			}
		};

		int64 RowNumber = 0;
		TArray<FString> Fields;
		for (int32 LineIndex = HeaderIndex + 1; LineIndex < Lines.Num(); ++LineIndex)
		{
			const FString Line = Lines[LineIndex].TrimStartAndEnd();
			if (Line.IsEmpty())
			{
				continue;
			}
			++RowNumber;

			Line.ParseIntoArray(Fields, TEXT(","), /*InCullEmpty*/ false);
			if (Fields.Num() != Header.Num())
			{
				SkipLine(LineIndex);
				continue;
			}

			FAgvSample Sample;
			bool bOk = TryParseDouble(Fields[ColT], Sample.T)
				&& TryParseDouble(Fields[ColX], Sample.X)
				&& TryParseDouble(Fields[ColY], Sample.Y)
				&& TryParseDouble(Fields[ColTheta], Sample.Theta);

			if (bOk && ColSeq != INDEX_NONE)
			{
				bOk = TryParseInt64(Fields[ColSeq], Sample.Seq);
			}
			else
			{
				Sample.Seq = RowNumber;
			}

			if (bOk && ColSpeed != INDEX_NONE && !Fields[ColSpeed].TrimStartAndEnd().IsEmpty())
			{
				bOk = TryParseDouble(Fields[ColSpeed], Sample.Speed);
			}

			if (!bOk)
			{
				SkipLine(LineIndex);
				continue;
			}

			if (ColState != INDEX_NONE) { Sample.State = Fields[ColState].TrimStartAndEnd(); }
			if (ColEvent != INDEX_NONE) { Sample.Event = Fields[ColEvent].TrimStartAndEnd(); }
			if (ColLoad != INDEX_NONE) { Sample.LoadId = Fields[ColLoad].TrimStartAndEnd(); }
			if (ColMission != INDEX_NONE) { Sample.MissionId = Fields[ColMission].TrimStartAndEnd(); }

			OutSamples.Add(MoveTemp(Sample));
		}

		return true;
	}

	ESequenceDecision ClassifySequence(int64 Seq, double T, bool bHasAccepted, int64 LastSeq, double LastT, double RestartThresholdSeconds)
	{
		if (!bHasAccepted || Seq > LastSeq)
		{
			return ESequenceDecision::Accept;
		}
		if (LastT - T > RestartThresholdSeconds)
		{
			return ESequenceDecision::Restart;
		}
		return ESequenceDecision::Drop;
	}

	void FSequenceGate::Reset()
	{
		bHasAccepted = false;
		bRestartPending = false;
		LastSeq = 0;
		LastT = 0.0;
	}

	ESequenceDecision FSequenceGate::Submit(int64 Seq, double T)
	{
		const ESequenceDecision Decision = ClassifySequence(Seq, T, bHasAccepted, LastSeq, LastT, RestartThresholdSeconds);
		if (Decision == ESequenceDecision::Restart && !bRestartPending)
		{
			// First restart-like sample: hold judgement until the next one agrees.
			bRestartPending = true;
			return ESequenceDecision::Drop;
		}

		bRestartPending = false;
		if (Decision == ESequenceDecision::Drop)
		{
			return ESequenceDecision::Drop;
		}

		bHasAccepted = true;
		LastSeq = Seq;
		LastT = T;
		return Decision;
	}
}
