// Mini Warehouse Twin - Blueprint access to the in-engine CSV feed and text-file output.

#include "Feed/TwinCsvLibrary.h"

#include "Feed/TwinFeedParsing.h"
#include "HAL/FileManager.h"
#include "Misc/FileHelper.h"
#include "Misc/Paths.h"
#include "SAS_DT_Demo.h"

bool UTwinCsvLibrary::ParseFeedCsv(const FString& CsvText, TArray<FAgvSample>& OutSamples, int32& OutSkippedRows)
{
	FString Error;
	TArray<int32> SkippedLines;
	const bool bOk = TwinFeed::ParseFeedCsv(CsvText, OutSamples, OutSkippedRows, &Error, &SkippedLines);
	if (!bOk)
	{
		UE_LOG(LogTwin, Error, TEXT("Feed CSV rejected: %s"), *Error);
	}
	else if (OutSkippedRows > 0)
	{
		constexpr int32 MaxLinesToList = 10;
		TArray<FString> Listed;
		for (int32 Index = 0; Index < SkippedLines.Num() && Index < MaxLinesToList; ++Index)
		{
			Listed.Add(FString::FromInt(SkippedLines[Index]));
		}
		UE_LOG(LogTwin, Warning, TEXT("Feed CSV: %d malformed row(s) skipped (lines %s%s)"),
			OutSkippedRows, *FString::Join(Listed, TEXT(", ")), SkippedLines.Num() > MaxLinesToList ? TEXT(", ...") : TEXT(""));
	}
	return bOk;
}

bool UTwinCsvLibrary::LoadFeedCsv(const FString& FilePath, TArray<FAgvSample>& OutSamples, int32& OutSkippedRows)
{
	OutSamples.Reset();
	OutSkippedRows = 0;

	const FString FullPath = ResolveProjectPath(FilePath);
	FString Text;
	if (!FFileHelper::LoadFileToString(Text, *FullPath))
	{
		UE_LOG(LogTwin, Error, TEXT("Feed CSV not found or unreadable: %s"), *FullPath);
		return false;
	}

	const bool bOk = ParseFeedCsv(Text, OutSamples, OutSkippedRows);
	if (bOk)
	{
		UE_LOG(LogTwin, Log, TEXT("Loaded %d feed samples from %s"), OutSamples.Num(), *FullPath);
	}
	return bOk;
}

bool UTwinCsvLibrary::SaveStringToFile(const FString& FilePath, const FString& Text)
{
	const FString FullPath = ResolveProjectPath(FilePath);
	IFileManager::Get().MakeDirectory(*FPaths::GetPath(FullPath), /*Tree*/ true);
	const bool bOk = FFileHelper::SaveStringToFile(Text, *FullPath, FFileHelper::EEncodingOptions::ForceUTF8WithoutBOM);
	if (!bOk)
	{
		UE_LOG(LogTwin, Error, TEXT("Could not write %s"), *FullPath);
	}
	return bOk;
}

FString UTwinCsvLibrary::ResolveProjectPath(const FString& FilePath)
{
	if (FPaths::IsRelative(FilePath))
	{
		return FPaths::ConvertRelativePathToFull(FPaths::ProjectDir(), FilePath);
	}
	return FilePath;
}
