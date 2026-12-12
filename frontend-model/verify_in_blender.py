"""可选的 Blender GLB 导入、骨骼、材质与动作核对脚本。"""

import bpy
from pathlib import Path


def verify_model(path: Path):
    """导入 GLB 并确认其包含可用的骨骼、材质和动画。"""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    bpy.ops.import_scene.gltf(filepath=str(path))
    armatures = [item for item in bpy.data.objects if item.type == "ARMATURE"]
    meshes = [item for item in bpy.data.objects if item.type == "MESH"]
    materials = [item for item in bpy.data.materials]
    if not armatures or len(armatures[0].data.bones) < 8:
        raise SystemExit("GLB imported without the expected articulated rig")
    if not meshes or not materials:
        raise SystemExit("GLB imported without meshes or materials")
    if not bpy.data.actions:
        raise SystemExit("GLB imported without an animation action")
    print(f"Blender import verified: {len(meshes)} meshes, {len(armatures[0].data.bones)} bones, {len(materials)} materials, {len(bpy.data.actions)} actions")


if __name__ == "__main__":
    import sys
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    path = Path(args[0]) if args else Path(__file__).resolve().parent.parent / "museum/static/models/signal-moth-studio.glb"
    verify_model(path)
