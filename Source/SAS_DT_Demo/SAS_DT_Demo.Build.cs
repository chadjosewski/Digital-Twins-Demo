// Mini Warehouse Twin - primary game module.

using UnrealBuildTool;

public class SAS_DT_Demo : ModuleRules
{
	public SAS_DT_Demo(ReadOnlyTargetRules Target) : base(Target)
	{
		PCHUsage = PCHUsageMode.UseExplicitOrSharedPCHs;

		PublicDependencyModuleNames.AddRange(new string[] { "Core", "CoreUObject", "Engine" });

		// Feed (M3): MQTT transport plus JSON payload parsing.
		PrivateDependencyModuleNames.AddRange(new string[] { "MQTTCore", "Json", "JsonUtilities" });
	}
}
