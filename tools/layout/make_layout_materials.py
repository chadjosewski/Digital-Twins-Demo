"""One-off, HEADLESS ONLY: create/update the layout material instances under /Game/Twin/Materials/Layout/.

They are MaterialInstanceConstants of the UsdPreviewSurface parent the USD import already uses
(discovered from an imported instance), with a flat BaseColor/Roughness/Metallic. build_layout.py
only loads them (with fallbacks), so it never creates assets inside the editor.

    UnrealEditor-Cmd.exe <uproject> -run=pythonscript -script="<abs>/tools/layout/make_layout_materials.py"

Logs one line: TWIN_LAYOUT_MATERIALS_RESULT=<json>.
"""

import json

import unreal

FOLDER = "/Game/Twin/Materials/Layout"
PARENT_FROM = "/Game/Twin/Meshes/Warehouse/SM_Bollard/SM_Bollard/Materials/MI_M_Bollard_Yellow.MI_M_Bollard_Yellow"
# name: (linear BaseColor RGB, Roughness, Metallic)
SPECS = {
    "MI_Layout_Floor": ((0.20, 0.20, 0.21), 0.7, 0.0),
    "MI_Layout_Wall": ((0.50, 0.52, 0.55), 0.85, 0.0),
    "MI_Layout_KickWall": ((0.28, 0.28, 0.29), 0.9, 0.0),
    "MI_Layout_LineYellow": ((0.85, 0.55, 0.0), 0.6, 0.0),
    "MI_Layout_LineWhite": ((0.80, 0.80, 0.80), 0.6, 0.0),
}


def main():
    result = {"folder": FOLDER, "created": [], "updated": [], "errors": []}
    if "-run=" not in unreal.SystemLibrary.get_command_line().lower():
        result["errors"].append("refusing to run outside a commandlet (assets are created headless only)")
        unreal.log_error("TWIN_LAYOUT_MATERIALS_RESULT=" + json.dumps(result))
        return
    ref = unreal.EditorAssetLibrary.load_asset(PARENT_FROM)
    parent = ref.get_editor_property("parent") if ref else None
    if parent is None:
        result["errors"].append("parent not found via " + PARENT_FROM)
        unreal.log_error("TWIN_LAYOUT_MATERIALS_RESULT=" + json.dumps(result))
        return
    result["parent"] = parent.get_path_name()
    tools = unreal.AssetToolsHelpers.get_asset_tools()
    mel = unreal.MaterialEditingLibrary
    for name, (rgb, rough, metal) in sorted(SPECS.items()):
        path = FOLDER + "/" + name
        if unreal.EditorAssetLibrary.does_asset_exist(path):
            mic = unreal.EditorAssetLibrary.load_asset(path)
            result["updated"].append(path)
        else:
            mic = tools.create_asset(name, FOLDER, unreal.MaterialInstanceConstant,
                                     unreal.MaterialInstanceConstantFactoryNew())
            result["created"].append(path)
        if mic is None:
            result["errors"].append("could not create " + path)
            continue
        mel.set_material_instance_parent(mic, parent)
        mel.set_material_instance_vector_parameter_value(mic, "BaseColor", unreal.LinearColor(rgb[0], rgb[1], rgb[2], 1.0))
        mel.set_material_instance_scalar_parameter_value(mic, "UseBaseColorTexture", 0.0)
        mel.set_material_instance_scalar_parameter_value(mic, "Roughness", rough)
        mel.set_material_instance_scalar_parameter_value(mic, "Metallic", metal)
        mel.update_material_instance(mic)
        if not unreal.EditorAssetLibrary.save_loaded_asset(mic, False):
            result["errors"].append("save failed " + path)
    unreal.log("TWIN_LAYOUT_MATERIALS_RESULT=" + json.dumps(result))


main()
