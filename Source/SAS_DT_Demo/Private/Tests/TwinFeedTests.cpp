// Mini Warehouse Twin - feed parsing automation tests.
// Run: Automation RunTests SAS_DT_Demo.   (project.yaml commands.test)

#include "Feed/TwinFeedParsing.h"
#include "Misc/AutomationTest.h"

#if WITH_DEV_AUTOMATION_TESTS

namespace TwinFeedTestFixtures
{
	// Header in the data-contract order, LF line endings, last column empty on the first row.
	const TCHAR* const ValidCsv =
		TEXT("seq,t,x,y,theta,speed,state,event,load_id,mission_id\n")
		TEXT("1,0.000,5.000,10.000,0.0000,0.000,IDLE,,,\n")
		TEXT("2,0.100,5.050,10.000,0.0000,0.500,MOVING,MISSION_START,,M-0001\n")
		TEXT("3,0.200,5.110,9.990,-1.5708,0.600,LOADING,LOAD_PICKED,L-0001,M-0001\n");

	// File lines: 1 header, 2 ok, 3 blank, 4 bad x, 5 too few columns, 6 ok, 7 x is "-", 8 ok (exponent).
	const TCHAR* const CsvWithBadRows =
		TEXT("seq,t,x,y,theta,speed,state,event,load_id,mission_id\r\n")
		TEXT("1,0.000,5.000,10.000,0.0000,0.000,IDLE,,,\r\n")
		TEXT("\r\n")
		TEXT("2,0.100,abc,10.000,0.0000,0.000,IDLE,,,\r\n")
		TEXT("3,0.200,5.000,10.000\r\n")
		TEXT("4,0.300,5.200,10.000,0.0000,0.000,IDLE,,,\r\n")
		TEXT("5,0.400,-,10.000,0.0000,0.000,IDLE,,,\r\n")
		TEXT("6,0.500,1e-05,10.000,0.0000,0.000,IDLE,,,\r\n");
	const TArray<int32> CsvWithBadRowsSkippedLines = { 4, 5, 7 };

	const TCHAR* const CsvWithoutSeq =
		TEXT("t,x,y,theta\n")
		TEXT("0.0,1.0,2.0,0.5\n")
		TEXT("0.1,1.1,2.0,0.5\n");

	const TCHAR* const CsvMissingTheta =
		TEXT("seq,t,x,y\n")
		TEXT("1,0.0,1.0,2.0\n");

	const TCHAR* const ValidJson =
		TEXT("{\"seq\":1234,\"t\":123.4,\"x\":4.2,\"y\":10.0,\"theta\":1.5708,\"speed\":1.2,")
		TEXT("\"state\":\"MOVING\",\"event\":\"LOAD_DROPPED\",\"load_id\":\"L-0007\",\"mission_id\":\"M-0007\"}");

	const TCHAR* const JsonMinimal = TEXT("{\"seq\":5,\"t\":0.5,\"x\":1,\"y\":2,\"theta\":-3.1}");
	const TCHAR* const JsonMissingTheta = TEXT("{\"seq\":5,\"t\":0.5,\"x\":1,\"y\":2}");
	const TCHAR* const JsonThetaAsString = TEXT("{\"seq\":5,\"t\":0.5,\"x\":1,\"y\":2,\"theta\":\"0.5\"}");
	const TCHAR* const JsonSeqFractional = TEXT("{\"seq\":1.5,\"t\":0.5,\"x\":1,\"y\":2,\"theta\":0}");
	const TCHAR* const JsonSeqNegative = TEXT("{\"seq\":-1,\"t\":0.5,\"x\":1,\"y\":2,\"theta\":0}");
	const TCHAR* const NotJson = TEXT("seq=5;t=0.5");

	constexpr double Tolerance = 1e-9;
	constexpr double RestartThresholdSeconds = 2.0;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FFeedCsvParseTest, "SAS_DT_Demo.Feed.CsvParseReadsContractRowsAndSkipsMalformed",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FFeedCsvParseTest::RunTest(const FString& Parameters)
{
	using namespace TwinFeedTestFixtures;

	TArray<FAgvSample> Samples;
	int32 Skipped = -1;
	TestTrue(TEXT("valid CSV parses"), TwinFeed::ParseFeedCsv(ValidCsv, Samples, Skipped));
	TestEqual(TEXT("valid CSV row count"), Samples.Num(), 3);
	TestEqual(TEXT("valid CSV skipped rows"), Skipped, 0);
	if (Samples.Num() == 3)
	{
		TestEqual(TEXT("seq read from column"), Samples[2].Seq, static_cast<int64>(3));
		TestEqual(TEXT("t"), Samples[2].T, 0.2, Tolerance);
		TestEqual(TEXT("x"), Samples[2].X, 5.11, Tolerance);
		TestEqual(TEXT("y"), Samples[2].Y, 9.99, Tolerance);
		TestEqual(TEXT("negative theta"), Samples[2].Theta, -1.5708, Tolerance);
		TestEqual(TEXT("speed"), Samples[2].Speed, 0.6, Tolerance);
		TestEqual(TEXT("state"), Samples[2].State, FString(TEXT("LOADING")));
		TestEqual(TEXT("event"), Samples[2].Event, FString(TEXT("LOAD_PICKED")));
		TestEqual(TEXT("load_id"), Samples[2].LoadId, FString(TEXT("L-0001")));
		TestEqual(TEXT("mission_id"), Samples[2].MissionId, FString(TEXT("M-0001")));
		TestTrue(TEXT("empty trailing columns stay empty"), Samples[0].Event.IsEmpty() && Samples[0].MissionId.IsEmpty());
	}

	TArray<int32> SkippedLines;
	TestTrue(TEXT("CSV with bad rows still parses"), TwinFeed::ParseFeedCsv(CsvWithBadRows, Samples, Skipped, nullptr, &SkippedLines));
	TestEqual(TEXT("bad rows skipped (bad number, too few columns, lone '-')"), Skipped, 3);
	TestTrue(FString::Printf(TEXT("skipped rows report their file line numbers (got [%s], want 4, 5, 7)"),
		*FString::JoinBy(SkippedLines, TEXT(", "), [](int32 Line) { return FString::FromInt(Line); })),
		SkippedLines == CsvWithBadRowsSkippedLines);
	TestEqual(TEXT("good rows kept, blank and CRLF lines tolerated"), Samples.Num(), 3);
	if (Samples.Num() == 3)
	{
		TestEqual(TEXT("row after bad rows keeps its seq"), Samples[1].Seq, static_cast<int64>(4));
		TestEqual(TEXT("exponent notation is accepted"), Samples[2].X, 0.00001, Tolerance);
	}

	TestTrue(TEXT("CSV without seq column parses"), TwinFeed::ParseFeedCsv(CsvWithoutSeq, Samples, Skipped));
	TestEqual(TEXT("rows without seq column"), Samples.Num(), 2);
	TestEqual(TEXT("no rows skipped without seq"), Skipped, 0);
	if (Samples.Num() == 2)
	{
		TestEqual(TEXT("seq defaults to 1-based row number"), Samples[1].Seq, static_cast<int64>(2));
	}

	FString Error;
	TestFalse(TEXT("missing required column is rejected"), TwinFeed::ParseFeedCsv(CsvMissingTheta, Samples, Skipped, &Error));
	TestTrue(TEXT("error names the missing column"), Error.Contains(TEXT("theta")));
	TestFalse(TEXT("empty text is rejected"), TwinFeed::ParseFeedCsv(FString(), Samples, Skipped));

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FFeedJsonParseTest, "SAS_DT_Demo.Feed.JsonParseReadsPayloadAndRejectsInvalid",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FFeedJsonParseTest::RunTest(const FString& Parameters)
{
	using namespace TwinFeedTestFixtures;

	FAgvSample Sample;
	TestTrue(TEXT("full payload parses"), TwinFeed::ParseSampleJson(ValidJson, Sample));
	TestEqual(TEXT("seq"), Sample.Seq, static_cast<int64>(1234));
	TestEqual(TEXT("t"), Sample.T, 123.4, Tolerance);
	TestEqual(TEXT("x"), Sample.X, 4.2, Tolerance);
	TestEqual(TEXT("theta"), Sample.Theta, 1.5708, Tolerance);
	TestEqual(TEXT("speed"), Sample.Speed, 1.2, Tolerance);
	TestEqual(TEXT("state"), Sample.State, FString(TEXT("MOVING")));
	TestEqual(TEXT("event"), Sample.Event, FString(TEXT("LOAD_DROPPED")));
	TestEqual(TEXT("load_id"), Sample.LoadId, FString(TEXT("L-0007")));
	TestEqual(TEXT("mission_id"), Sample.MissionId, FString(TEXT("M-0007")));

	FAgvSample Minimal;
	TestTrue(TEXT("optional fields may be absent"), TwinFeed::ParseSampleJson(JsonMinimal, Minimal));
	TestTrue(TEXT("absent strings are empty"), Minimal.State.IsEmpty() && Minimal.Event.IsEmpty());

	FAgvSample Untouched;
	Untouched.Seq = 99;
	TestFalse(TEXT("missing theta is rejected"), TwinFeed::ParseSampleJson(JsonMissingTheta, Untouched));
	TestFalse(TEXT("string-typed number is rejected"), TwinFeed::ParseSampleJson(JsonThetaAsString, Untouched));
	TestFalse(TEXT("fractional seq is rejected"), TwinFeed::ParseSampleJson(JsonSeqFractional, Untouched));
	TestFalse(TEXT("negative seq is rejected"), TwinFeed::ParseSampleJson(JsonSeqNegative, Untouched));
	TestFalse(TEXT("non-JSON is rejected"), TwinFeed::ParseSampleJson(NotJson, Untouched));
	TestEqual(TEXT("output untouched on failure"), Untouched.Seq, static_cast<int64>(99));

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FFeedSequenceOrderingTest, "SAS_DT_Demo.Feed.SequenceDropsReorderedAndDetectsRestart",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FFeedSequenceOrderingTest::RunTest(const FString& Parameters)
{
	using namespace TwinFeedTestFixtures;
	using TwinFeed::ESequenceDecision;

	// Boundary values below are the point of the test.
	TestTrue(TEXT("first sample is accepted"),
		TwinFeed::ClassifySequence(1, 0.0, /*bHasAccepted*/ false, 0, 0.0, RestartThresholdSeconds) == ESequenceDecision::Accept);
	TestTrue(TEXT("seq 0 is a valid first sample"),
		TwinFeed::ClassifySequence(0, 0.0, /*bHasAccepted*/ false, 0, 0.0, RestartThresholdSeconds) == ESequenceDecision::Accept);
	TestTrue(TEXT("newer sample is accepted"),
		TwinFeed::ClassifySequence(11, 1.0, true, 10, 0.9, RestartThresholdSeconds) == ESequenceDecision::Accept);
	TestTrue(TEXT("duplicate is dropped"),
		TwinFeed::ClassifySequence(10, 0.9, true, 10, 0.9, RestartThresholdSeconds) == ESequenceDecision::Drop);
	TestTrue(TEXT("reordered older sample is dropped"),
		TwinFeed::ClassifySequence(8, 0.7, true, 10, 0.9, RestartThresholdSeconds) == ESequenceDecision::Drop);
	TestTrue(TEXT("backwards time within threshold is still a drop"),
		TwinFeed::ClassifySequence(1, 0.0, true, 10, 1.9, RestartThresholdSeconds) == ESequenceDecision::Drop);
	TestTrue(TEXT("replayer loop looks like a restart"),
		TwinFeed::ClassifySequence(1, 0.0, true, 9001, 900.0, RestartThresholdSeconds) == ESequenceDecision::Restart);

	return true;
}

IMPLEMENT_SIMPLE_AUTOMATION_TEST(FFeedSequenceGateTest, "SAS_DT_Demo.Feed.SequenceGateConfirmsRestartOnlyAfterTwoSamples",
	EAutomationTestFlags::EditorContext | EAutomationTestFlags::ProductFilter)

bool FFeedSequenceGateTest::RunTest(const FString& Parameters)
{
	using namespace TwinFeedTestFixtures;
	using TwinFeed::ESequenceDecision;

	TwinFeed::FSequenceGate Gate;
	Gate.RestartThresholdSeconds = RestartThresholdSeconds;

	// Normal run: accept, then drop a duplicate.
	TestTrue(TEXT("first sample accepted"), Gate.Submit(1, 0.0) == ESequenceDecision::Accept);
	TestTrue(TEXT("next sample accepted"), Gate.Submit(2, 0.1) == ESequenceDecision::Accept);
	TestTrue(TEXT("duplicate dropped"), Gate.Submit(2, 0.1) == ESequenceDecision::Drop);

	// End of a 900 s run, then the replayer loops: the first new-run sample is held, the second confirms.
	Gate.Reset();
	TestTrue(TEXT("late-run sample accepted"), Gate.Submit(9001, 900.0) == ESequenceDecision::Accept);
	TestTrue(TEXT("first restart candidate held back"), Gate.Submit(1, 0.0) == ESequenceDecision::Drop);
	TestTrue(TEXT("candidate is pending"), Gate.bRestartPending);
	TestTrue(TEXT("second restart sample confirms the restart"), Gate.Submit(2, 0.1) == ESequenceDecision::Restart);
	TestEqual(TEXT("gate continues from the new run"), Gate.LastSeq, static_cast<int64>(2));

	// A single stray old sample must not reset the run.
	Gate.Reset();
	TestTrue(TEXT("mid-run sample accepted"), Gate.Submit(100, 10.0) == ESequenceDecision::Accept);
	TestTrue(TEXT("stray old sample held back"), Gate.Submit(1, 0.0) == ESequenceDecision::Drop);
	TestTrue(TEXT("run continues normally"), Gate.Submit(101, 10.1) == ESequenceDecision::Accept);
	TestFalse(TEXT("pending restart cleared"), Gate.bRestartPending);
	TestEqual(TEXT("no restart happened"), Gate.LastSeq, static_cast<int64>(101));

	return true;
}

#endif // WITH_DEV_AUTOMATION_TESTS
