"""独立检查 Signal Moth GLB 头部、网格、骨骼权重和动作通道。"""

from __future__ import annotations

import json
from pathlib import Path
import struct


ROOT = Path(__file__).resolve().parent.parent
ASSET = ROOT / "museum" / "static" / "models" / "signal-moth-studio.glb"
COMPONENT = {5126: ("f", 4), 5123: ("H", 2), 5121: ("B", 1)}
WIDTH = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}


def read_glb(path: Path):
    """读取 GLB JSON 与二进制 chunk，并检查容器长度。"""
    data = path.read_bytes()
    magic, version, total = struct.unpack_from("<4sII", data)
    if magic != b"glTF" or version != 2 or total != len(data):
        raise ValueError("Invalid GLB header or declared file size")
    json_length, json_type = struct.unpack_from("<I4s", data, 12)
    if json_type != b"JSON":
        raise ValueError("The first GLB chunk is not JSON")
    document = json.loads(data[20:20 + json_length].decode("utf-8"))
    bin_header = 20 + json_length
    bin_length, bin_type = struct.unpack_from("<I4s", data, bin_header)
    if bin_type != b"BIN\0" or bin_header + 8 + bin_length != len(data):
        raise ValueError("Invalid GLB binary chunk")
    return document, data[bin_header + 8:bin_header + 8 + bin_length]


def accessor_values(document, binary, accessor_index):
    """解码属性访问器，用于核对顶点范围和蒙皮权重。"""
    accessor = document["accessors"][accessor_index]
    view = document["bufferViews"][accessor["bufferView"]]
    fmt, component_size = COMPONENT[accessor["componentType"]]
    width = WIDTH[accessor["type"]]
    stride = view.get("byteStride", component_size * width)
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    return [struct.unpack_from("<" + fmt * width, binary, start + index * stride)
            for index in range(accessor["count"]) ]


def verify(path: Path = ASSET):
    """确认 GLB 具有指定角色部件、有效权重和可播放骨骼动画。"""
    document, binary = read_glb(path)
    skin = document["skins"][0]
    assert len(skin["joints"]) >= 8, "Expected articulated body, wing, antenna, and leg joints"
    assert len(document["materials"]) >= 5, "Expected distinct PBR materials"
    assert len(document["animations"]) >= 1 and len(document["animations"][0]["channels"]) >= 4, "Expected wing and antenna animation channels"
    material_names = {material.get("name") for material in document["materials"]}
    assert "Sunlit yellow scarf" in material_names and "Glow mint" in material_names, "Expected scarf and luminous antenna materials"
    mesh_names = {mesh.get("name") for mesh in document["meshes"]}
    assert {"Scarf ring", "Scarf piping", "Left wing", "Right wing", "Left signal tip", "Right signal tip"} <= mesh_names, "Expected key character details"
    assert document["asset"].get("extras", {}).get("source") == "/memes/static/exhibits/signal-moth-model-sheet.svg", "The official design source must remain in the asset record"
    skinned = 0
    for node in document["nodes"]:
        if "mesh" not in node:
            continue
        skinned += 1
        primitive = document["meshes"][node["mesh"]]["primitives"][0]
        attributes = primitive["attributes"]
        positions = accessor_values(document, binary, attributes["POSITION"])
        joints = accessor_values(document, binary, attributes["JOINTS_0"])
        weights = accessor_values(document, binary, attributes["WEIGHTS_0"])
        assert len(positions) == len(joints) == len(weights), "Vertex attribute counts differ"
        assert all(len(position) == 3 and all(abs(value) < 10_000 for value in position) for position in positions), "Invalid vertex position"
        assert all(max(row) < len(skin["joints"]) for row in joints), "Joint slot is outside the skin"
        assert all(abs(sum(row) - 1.0) < 1e-5 for row in weights), "Skin weights must sum to one"
    assert skinned >= 12, f"Expected separately addressable model parts, got {skinned}"
    for wing_name in ("Left wing", "Right wing"):
        mesh = next(item for item in document["meshes"] if item["name"] == wing_name)
        position_count = document["accessors"][mesh["primitives"][0]["attributes"]["POSITION"]]["count"]
        assert position_count >= 150, "Wing outlines should retain sampled curves rather than a low-poly polygon"
    print(f"GLB verified: {path.stat().st_size:,} bytes, {skinned} skinned parts, {len(skin['joints'])} joints, {len(document['materials'])} materials, {len(document['animations'][0]['channels'])} animation channels")


if __name__ == "__main__":
    verify()
