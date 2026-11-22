"""Import USD files into the Unreal project as Static Mesh / Material assets.

Runs inside Unreal's Python, normally headless via the pythonscript commandlet:

    UnrealEditor-Cmd.exe <abs>/SAS_DT_Demo.uproject -run=pythonscript
        -script="<abs>/tools/usd/import_usd_to_ue.py <usd file or folder> <dest content path>"

Uses the legacy USD Importer (USD Importer plugin): geometry + materials only, no actors.
Prints one JSON summary line prefixed with TWIN_USD_IMPORT_RESULT= for the caller to parse.
"""

import json
import os
import sys

import unreal

USD_EXTENSIONS = (".usd", ".usda", ".usdc", ".usdz")


def find_usd_files(source):
    if os.path.isfile(source):
        return [source]
    files = []
    for name in sorted(os.listdir(source)):
        if name.lower().endswith(USD_EXTENSIONS):
            files.append(os.path.join(source, name))
    return files


def make_options():
    options = unreal.UsdStageImportOptions()
    options.set_editor_property("import_actors", False)
    options.set_editor_property("import_geometry", True)
    options.set_editor_property("import_materials", True)
    return options


def describe(asset_path):
    asset = unreal.load_asset(asset_path)
    info = {"path": asset_path, "class": asset.get_class().get_name() if asset else None}
    if isinstance(asset, unreal.StaticMesh):
        bounds = asset.get_bounds()
        info["size_cm"] = [round(bounds.box_extent.x * 2, 2), round(bounds.box_extent.y * 2, 2), round(bounds.box_extent.z * 2, 2)]
        info["center_cm"] = [round(bounds.origin.x, 2), round(bounds.origin.y, 2), round(bounds.origin.z, 2)]
        materials = []
        for index in range(asset.get_num_sections(0)):
            material = asset.get_material(index)
            if material:
                entry = {"slot": index, "path": material.get_path_name(), "class": material.get_class().get_name()}
                if isinstance(material, unreal.MaterialInstance) and material.get_editor_property("parent"):
                    entry["parent"] = material.get_editor_property("parent").get_path_name()
                materials.append(entry)
        info["materials"] = materials
    return info


def main(argv):
    if len(argv) < 2:
        raise SystemExit("usage: import_usd_to_ue.py <usd file or folder> <dest content path>")
    source, destination = argv[0], argv[1]
    result = {"source": source, "destination": destination, "files": [], "assets": [], "errors": []}

    for usd_file in find_usd_files(source):
        task = unreal.AssetImportTask()
        task.set_editor_property("filename", usd_file)
        stem = os.path.splitext(os.path.basename(usd_file))[0]
        task.set_editor_property("destination_path", destination + "/" + stem)
        task.set_editor_property("automated", True)
        task.set_editor_property("replace_existing", True)
        task.set_editor_property("save", True)
        task.set_editor_property("options", make_options())
        unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
        imported = [str(p) for p in task.get_editor_property("imported_object_paths")]
        result["files"].append({"file": usd_file, "imported": imported})
        if not imported:
            result["errors"].append("nothing imported from " + usd_file)
        for path in imported:
            result["assets"].append(describe(path))

    # print() is not captured in commandlet logs; unreal.log() is.
    unreal.log("TWIN_USD_IMPORT_RESULT=" + json.dumps(result))


main(sys.argv[1:])
