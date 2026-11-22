// Mini Warehouse Twin - pure feed parsing (no I/O; unit-tested in Private/Tests/TwinFeedTests.cpp).

#pragma once

#include "CoreMinimal.h"
#include "Feed/TwinFeedTypes.h"

namespace TwinFeed
{
	/** Result of checking an incoming sample against the last accepted one. */
	enum class ESequenceDecision : uint8
	{
		/** Newer than the last accepted sample. */
		Accept,
		/** Duplicate or reordered sample from the same run; discard. */
		Drop,
		/** Older sequence AND feed time jumped backwards past the threshold: the replayer restarted (--loop). */
		Restart
	};

	/**
	 * Parses one MQTT payload: a JSON object with snake_case keys
	 * seq, t, x, y, theta (required) and speed, state, event, load_id, mission_id (optional).
	 * Numbers must be finite; seq must be a non-negative integer.
	 * @return false if the payload is not a JSON object or a required field is missing or invalid.
	 */
	SAS_DT_DEMO_API bool ParseSampleJson(const FString& Json, FAgvSample& OutSample);

	/**
	 * Parses feed CSV text. The header row names the columns; t, x, y and theta are required,
	 * seq, speed, state, event, load_id and mission_id are optional (seq defaults to the 1-based row number).
	 * Fields must not contain commas or quotes. Blank lines are ignored; CRLF is accepted.
	 * @param OutSkippedRows rows that could not be parsed (wrong column count or invalid number).
	 * @param OutError set when the header is unusable.
	 * @param OutSkippedLines optional 1-based line numbers of the skipped rows.
	 * @return false if the header is missing or lacks a required column.
	 */
	SAS_DT_DEMO_API bool ParseFeedCsv(const FString& Text, TArray<FAgvSample>& OutSamples, int32& OutSkippedRows,
		FString* OutError = nullptr, TArray<int32>* OutSkippedLines = nullptr);

	/** Stateless ordering decision for a sample (Seq, T) given the last accepted (LastSeq, LastT). */
	SAS_DT_DEMO_API ESequenceDecision ClassifySequence(int64 Seq, double T, bool bHasAccepted, int64 LastSeq, double LastT, double RestartThresholdSeconds);

	/**
	 * Stateful ordering guard for the live feed. A restart is confirmed only by two consecutive
	 * restart-like samples, so one stray old sample cannot reset the run.
	 */
	struct SAS_DT_DEMO_API FSequenceGate
	{
		double RestartThresholdSeconds = 2.0;
		bool bHasAccepted = false;
		bool bRestartPending = false;
		int64 LastSeq = 0;
		double LastT = 0.0;

		void Reset();

		/** @return Accept or Restart when the sample should be used (state is updated), Drop otherwise. */
		ESequenceDecision Submit(int64 Seq, double T);
	};
}
