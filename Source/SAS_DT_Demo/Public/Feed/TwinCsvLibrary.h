// Mini Warehouse Twin - Blueprint access to the in-engine CSV feed and text-file output.

#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "Feed/TwinFeedTypes.h"
#include "TwinCsvLibrary.generated.h"

/**
 * CSV feed loading for the deterministic CsvLive / CsvSequencer modes (no broker), plus a
 * text-file writer used for synthetic-capture label JSON (design/gdd/mini-warehouse-twin.md, R4/R7).
 */
UCLASS()
class SAS_DT_DEMO_API UTwinCsvLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/**
	 * Parses feed CSV text (header row; t, x, y, theta required).
	 * @return false if the header is unusable. OutSkippedRows counts malformed data rows.
	 */
	UFUNCTION(BlueprintCallable, Category = "Twin|Feed")
	static bool ParseFeedCsv(const FString& CsvText, TArray<FAgvSample>& OutSamples, int32& OutSkippedRows);

	/**
	 * Loads and parses a feed CSV. Relative paths resolve against the project directory,
	 * e.g. "Content/Data/Feed/agv_run_01.csv".
	 */
	UFUNCTION(BlueprintCallable, Category = "Twin|Feed")
	static bool LoadFeedCsv(const FString& FilePath, TArray<FAgvSample>& OutSamples, int32& OutSkippedRows);

	/**
	 * Writes Text to FilePath as UTF-8 (no BOM), creating missing directories.
	 * Relative paths resolve against the project directory.
	 */
	UFUNCTION(BlueprintCallable, Category = "Twin|IO")
	static bool SaveStringToFile(const FString& FilePath, const FString& Text);

	/** Resolves a project-relative path to an absolute path (absolute paths pass through). */
	UFUNCTION(BlueprintPure, Category = "Twin|IO")
	static FString ResolveProjectPath(const FString& FilePath);
};
