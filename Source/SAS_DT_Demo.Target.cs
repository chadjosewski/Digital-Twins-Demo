// Mini Warehouse Twin - game target.

using UnrealBuildTool;

public class SAS_DT_DemoTarget : TargetRules
{
	public SAS_DT_DemoTarget(TargetInfo Target) : base(Target)
	{
		Type = TargetType.Game;
		DefaultBuildSettings = BuildSettingsVersion.Latest;
		IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
		ExtraModuleNames.Add("SAS_DT_Demo");
	}
}
