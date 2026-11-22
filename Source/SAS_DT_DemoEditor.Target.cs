// Mini Warehouse Twin - editor target.

using UnrealBuildTool;

public class SAS_DT_DemoEditorTarget : TargetRules
{
	public SAS_DT_DemoEditorTarget(TargetInfo Target) : base(Target)
	{
		Type = TargetType.Editor;
		DefaultBuildSettings = BuildSettingsVersion.Latest;
		IncludeOrderVersion = EngineIncludeOrderVersion.Latest;
		ExtraModuleNames.Add("SAS_DT_Demo");
	}
}
