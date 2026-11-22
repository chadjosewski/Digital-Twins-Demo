// Mini Warehouse Twin - AGV telemetry feed types.

#pragma once

#include "CoreMinimal.h"
#include "TwinFeedTypes.generated.h"

/** Health of the live MQTT telemetry feed (design/gdd/mini-warehouse-twin.md, States and Transitions). */
UENUM(BlueprintType)
enum class ETwinFeedStatus : uint8
{
	Disconnected,
	Connecting,
	Live,
	Stale
};

/**
 * One AGV telemetry sample: one CSV row or one MQTT message.
 * Map frame: meters, right-handed, Z-up, Theta in radians counter-clockwise from +X
 * (convert with the F1 map-to-world formula before use in Unreal space).
 */
USTRUCT(BlueprintType)
struct SAS_DT_DEMO_API FAgvSample
{
	GENERATED_BODY()

	/** Monotonic sequence number from the replayer; guards against reordered MQTT delivery. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	int64 Seq = 0;

	/** Feed time in seconds since the start of the run. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	double T = 0.0;

	/** Position in the map frame, meters. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	double X = 0.0;

	/** Position in the map frame, meters. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	double Y = 0.0;

	/** Heading in radians, counter-clockwise from +X, in [-pi, pi]. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	double Theta = 0.0;

	/** Ground speed, m/s. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	double Speed = 0.0;

	/** IDLE, MOVING, LOADING, UNLOADING, CHARGING or FAULT. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	FString State;

	/** Empty, or MISSION_START, LOAD_PICKED, LOAD_DROPPED (present only on the row where it happens). */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	FString Event;

	/** Load identifier, e.g. L-0007; empty when not carrying. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	FString LoadId;

	/** Mission identifier, e.g. M-0007; empty between missions. */
	UPROPERTY(BlueprintReadOnly, Category = "Twin|Feed")
	FString MissionId;
};
