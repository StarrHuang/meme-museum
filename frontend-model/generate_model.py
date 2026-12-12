"""生成可旋转、可播放翼拍动作的 Signal Moth GLB 资产。"""

from __future__ import annotations

import json
import math
from pathlib import Path
import struct


ROOT = Path(__file__).resolve().parent.parent
OUTPUT = ROOT / "museum" / "static" / "models" / "signal-moth-studio.glb"
SKIN_JOINTS = ["RigRoot", "Torso", "WingLeft", "WingLeftTip", "WingRight", "WingRightTip", "Head", "AntennaLeft", "AntennaRight", "LegLeft", "LegRight"]
JOINT_SLOT = {name: index for index, name in enumerate(SKIN_JOINTS)}


class GLBBuilder:
    """收集 glTF 节点、网格、访问器和二进制缓冲区。"""

    def __init__(self):
        self.binary = bytearray()
        self.views = []
        self.accessors = []
        self.meshes = []
        self.nodes = []

    def add_view(self, data: bytes, target: int | None = None) -> int:
        """按 glTF 四字节边界追加一段二进制数据。"""
        while len(self.binary) % 4:
            self.binary.append(0)
        offset = len(self.binary)
        self.binary.extend(data)
        view = {"buffer": 0, "byteOffset": offset, "byteLength": len(data)}
        if target:
            view["target"] = target
        self.views.append(view)
        return len(self.views) - 1

    def add_accessor(self, values, component: int, kind: str, *, target=None, minimum=None, maximum=None):
        """创建访问器并记录其顶点属性或索引用途。"""
        flat = [number for row in values for number in row] if values and isinstance(values[0], (list, tuple)) else values
        code = {5126: "f", 5123: "H", 5121: "B"}[component]
        packed = struct.pack("<" + code * len(flat), *flat)
        view = self.add_view(packed, target)
        width = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}[kind]
        count = len(flat) // width
        accessor = {"bufferView": view, "componentType": component, "count": count, "type": kind}
        if minimum is not None:
            accessor["min"] = minimum
        if maximum is not None:
            accessor["max"] = maximum
        self.accessors.append(accessor)
        return len(self.accessors) - 1

    def add_mesh(self, name, geometry, material, joint, weight_function=None, vertex_colors=None):
        """把一个角色部件写为带骨骼权重的独立网格。"""
        positions, normals, indices = geometry
        slots, weights = [], []
        for position in positions:
            assignment = weight_function(position) if weight_function else (joint, joint, 0.0)
            first, second, mix = assignment
            if mix <= 0:
                slots.append([JOINT_SLOT[first], 0, 0, 0])
                weights.append([1.0, 0.0, 0.0, 0.0])
            elif mix >= 1:
                slots.append([JOINT_SLOT[second], 0, 0, 0])
                weights.append([1.0, 0.0, 0.0, 0.0])
            else:
                slots.append([JOINT_SLOT[first], JOINT_SLOT[second], 0, 0])
                weights.append([1.0 - mix, mix, 0.0, 0.0])
        low = [min(row[i] for row in positions) for i in range(3)]
        high = [max(row[i] for row in positions) for i in range(3)]
        attributes = {
            "POSITION": self.add_accessor(positions, 5126, "VEC3", target=34962, minimum=low, maximum=high),
            "NORMAL": self.add_accessor(normals, 5126, "VEC3", target=34962),
            "JOINTS_0": self.add_accessor(slots, 5123, "VEC4", target=34962),
            "WEIGHTS_0": self.add_accessor(weights, 5126, "VEC4", target=34962),
        }
        if vertex_colors is not None:
            attributes["COLOR_0"] = self.add_accessor(vertex_colors, 5126, "VEC3", target=34962)
        index_accessor = self.add_accessor(indices, 5123, "SCALAR", target=34963)
        self.meshes.append({"name": name, "primitives": [{"attributes": attributes, "indices": index_accessor,
                                                           "material": material, "mode": 4}]})
        self.nodes.append({"name": name, "mesh": len(self.meshes) - 1, "skin": 0})
        return len(self.nodes) - 1


def ellipsoid(center, radii, rings=14, slices=24):
    """生成带解析法线的椭球网格。"""
    vertices, normals, indices = [], [], []
    cx, cy, cz = center
    rx, ry, rz = radii
    for row in range(rings + 1):
        theta = math.pi * row / rings
        for col in range(slices + 1):
            phi = math.tau * col / slices
            nx, ny, nz = math.sin(theta) * math.cos(phi), math.cos(theta), math.sin(theta) * math.sin(phi)
            vertices.append([cx + rx * nx, cy + ry * ny, cz + rz * nz])
            normal = [nx / rx, ny / ry, nz / rz]
            length = math.sqrt(sum(value * value for value in normal))
            normals.append([value / length for value in normal])
    for row in range(rings):
        for col in range(slices):
            a = row * (slices + 1) + col
            b, c, d = a + 1, a + slices + 2, a + slices + 1
            indices.extend([a, b, c, a, c, d])
    return vertices, normals, indices


def torus_y(major=0.34, tube=0.12, y=0.08, around=36, cross=12):
    """生成环绕躯干的围巾带。"""
    vertices, normals, indices = [], [], []
    for a in range(around + 1):
        theta = math.tau * a / around
        for b in range(cross + 1):
            phi = math.tau * b / cross
            radial = math.cos(phi)
            vertices.append([(major + tube * radial) * math.cos(theta), y + tube * math.sin(phi),
                             (major + tube * radial) * math.sin(theta)])
            normal = [radial * math.cos(theta), math.sin(phi), radial * math.sin(theta)]
            normals.append(normal)
    for a in range(around):
        for b in range(cross):
            i = a * (cross + 1) + b
            # 外向法线要求反转环向与管向的顶点顺序。
            indices.extend([i, i + cross + 2, i + cross + 1, i, i + 1, i + cross + 2])
    return vertices, normals, indices


def quadratic_curve(start, control, end, steps=8):
    """按二次贝塞尔曲线采样翅膀轮廓和翅脉。"""
    points = []
    for index in range(steps):
        t = index / steps
        inverse = 1 - t
        points.append([inverse * inverse * start[0] + 2 * inverse * t * control[0] + t * t * end[0],
                       inverse * inverse * start[1] + 2 * inverse * t * control[1] + t * t * end[1]])
    return points


def wing_depth(span):
    """根据翼展把翼缘沿身体后方折入，保留三视图厚度。"""
    return -.08 - .95 * max(0.0, min(1.0, (span - .25) / 1.37))


def wing(sign):
    """按设定稿的四段曲线生成一侧有厚度的翼片。"""
    outline = []
    start = (.25, .58)
    curves = [((1.18, 1.42), (1.62, .55)),
              ((1.66, .20), (.97, .07)),
              ((1.45, -.24), (1.15, -.74)),
              ((.72, -.83), (.33, -.50))]
    for control, end in curves:
        outline.extend(quadratic_curve(start, control, end, steps=8))
        start = end
    ring = []
    for x, y in outline:
        ring.append([sign * x, y, wing_depth(x)])
    center = [sign * .72, .09, -.08]
    vertices, normals, indices = [], [], []
    vertices.extend([center, *ring]); normals.extend([[0, 0, 1] for _ in range(len(ring) + 1)])
    for index in range(len(ring)):
        indices.extend([0, index + 1, (index + 1) % len(ring) + 1])
    base = len(vertices)
    back_center = [center[0], center[1], center[2] - .08]
    back_ring = [[x, y, z - .08] for x, y, z in ring]
    vertices.extend([back_center, *back_ring]); normals.extend([[0, 0, -1] for _ in range(len(ring) + 1)])
    for index in range(len(ring)):
        indices.extend([base, base + (index + 1) % len(ring) + 1, base + index + 1])
        front_a, front_b = index + 1, (index + 1) % len(ring) + 1
        back_a, back_b = base + index + 1, base + (index + 1) % len(ring) + 1
        edge = [ring[index], ring[(index + 1) % len(ring)], back_ring[(index + 1) % len(ring)], back_ring[index]]
        edge_base = len(vertices)
        vertices.extend(edge)
        ax, ay = ring[(index + 1) % len(ring)][0] - ring[index][0], ring[(index + 1) % len(ring)][1] - ring[index][1]
        length = math.hypot(ax, ay) or 1
        side_normal = [ay / length, -ax / length, 0]
        normals.extend([side_normal] * 4)
        indices.extend([edge_base, edge_base + 1, edge_base + 2, edge_base, edge_base + 2, edge_base + 3])
    return vertices, normals, indices


def tube(start, end, radius=.025, sides=9):
    """生成具有圆截面的肢体、触角或翼脉段。"""
    direction = [end[i] - start[i] for i in range(3)]
    length = math.sqrt(sum(value * value for value in direction)) or 1
    axis = [value / length for value in direction]
    helper = [0, 1, 0] if abs(axis[1]) < .92 else [1, 0, 0]
    cross = [axis[1] * helper[2] - axis[2] * helper[1], axis[2] * helper[0] - axis[0] * helper[2], axis[0] * helper[1] - axis[1] * helper[0]]
    norm = math.sqrt(sum(value * value for value in cross)) or 1
    u = [value / norm for value in cross]
    v = [axis[1] * u[2] - axis[2] * u[1], axis[2] * u[0] - axis[0] * u[2], axis[0] * u[1] - axis[1] * u[0]]
    vertices, normals, indices = [], [], []
    for point in (start, end):
        for side in range(sides):
            angle = math.tau * side / sides
            normal = [math.cos(angle) * u[i] + math.sin(angle) * v[i] for i in range(3)]
            vertices.append([point[i] + radius * normal[i] for i in range(3)])
            normals.append(normal)
    for side in range(sides):
        nxt = (side + 1) % sides
        indices.extend([side, nxt, sides + nxt, side, sides + nxt, sides + side])
    return vertices, normals, indices


def combine(*geometries):
    """合并多个已独立计算法线的网格部件。"""
    positions, normals, indices = [], [], []
    for vertices, vertex_normals, faces in geometries:
        offset = len(positions)
        positions.extend(vertices)
        normals.extend(vertex_normals)
        indices.extend(index + offset for index in faces)
    return positions, normals, indices


def curved_tube(points, radius=.012, sides=7):
    """沿平滑采样点拼接短圆管，生成弯曲翅脉。"""
    return combine(*(tube(start, end, radius, sides) for start, end in zip(points, points[1:])))


def inverse_translation(position):
    """按 glTF 列主序生成静止姿态的逆绑定矩阵。"""
    x, y, z = position
    return [1,0,0,0, 0,1,0,0, 0,0,1,0, -x,-y,-z,1]


def make_glb():
    """写入含 PBR 材质、11 根骨骼和翼拍动画的自包含 GLB。"""
    builder = GLBBuilder()
    materials = [
        {"name": "Moonlit wing", "pbrMetallicRoughness": {"baseColorFactor": [1,1,1,1], "metallicFactor": .02, "roughnessFactor": .7}},
        {"name": "Warm ivory body", "pbrMetallicRoughness": {"baseColorFactor": [.82,.75,.62,1], "metallicFactor": 0, "roughnessFactor": .84}},
        {"name": "Midnight face", "pbrMetallicRoughness": {"baseColorFactor": [.11,.17,.26,1], "metallicFactor": .03, "roughnessFactor": .5}},
        {"name": "Sunlit yellow scarf", "pbrMetallicRoughness": {"baseColorFactor": [.98,.76,.31,1], "metallicFactor": .02, "roughnessFactor": .66}},
        {"name": "Signal gold", "pbrMetallicRoughness": {"baseColorFactor": [.96,.78,.35,1], "metallicFactor": .05, "roughnessFactor": .48}},
        {"name": "Glow mint", "pbrMetallicRoughness": {"baseColorFactor": [.55,.98,.81,1], "metallicFactor": .01, "roughnessFactor": .3}, "emissiveFactor": [.6,1,.72], "extensions": {"KHR_materials_emissive_strength": {"emissiveStrength": 2.5}}},
        {"name": "Wing vein", "pbrMetallicRoughness": {"baseColorFactor": [.72,.96,.85,1], "metallicFactor": 0, "roughnessFactor": .58}},
        {"name": "Scarf ember piping", "pbrMetallicRoughness": {"baseColorFactor": [.9,.36,.18,1], "metallicFactor": 0, "roughnessFactor": .72}},
    ]
    nodes = [
        {"name": "RigRoot", "children": [1]},
        {"name": "Torso", "children": [2, 4, 6, 9, 10]},
        {"name": "WingLeft", "translation": [-.28,.18,0], "children": [3]},
        {"name": "WingLeftTip", "translation": [-.52,0,0]},
        {"name": "WingRight", "translation": [.28,.18,0], "children": [5]},
        {"name": "WingRightTip", "translation": [.52,0,0]},
        {"name": "Head", "translation": [0,.45,0], "children": [7,8]},
        {"name": "AntennaLeft", "translation": [-.16,.2,0]},
        {"name": "AntennaRight", "translation": [.16,.2,0]},
        {"name": "LegLeft", "translation": [-.17,-.73,0]},
        {"name": "LegRight", "translation": [.17,-.73,0]},
    ]
    builder.nodes = nodes
    part_nodes = []

    def add_part(name, geometry, material, joint, weights=None, vertex_colors=None):
        """追加一个网格部件及其所属骨骼。"""
        node = builder.add_mesh(name, geometry, material, joint, weights, vertex_colors)
        part_nodes.append(node)

    add_part("Soft body", ellipsoid((0,-.06,0), (.40,.78,.26)), 1, "Torso")
    add_part("Head shell", ellipsoid((0,.47,.22), (.32,.29,.13)), 1, "Head")
    add_part("Back mantle", ellipsoid((0,-.05,-.30), (.37,.76,.07)), 2, "Torso")
    add_part("Face mask", ellipsoid((0,.47,.28), (.29,.25,.14)), 2, "Head")
    scarf = torus_y(major=.30, tube=.105, y=.27)
    scarf_colors = []
    for position in scarf[0]:
        ratio = max(0.0, min(1.0, (position[1] - .165) / .21))
        low, high = (.95, .55, .39), (1.0, .89, .54)
        scarf_colors.append([low[index] + (high[index] - low[index]) * ratio for index in range(3)])
    add_part("Scarf ring", scarf, 3, "Torso", vertex_colors=scarf_colors)
    add_part("Scarf piping", torus_y(major=.30, tube=.025, y=.17), 7, "Torso")
    add_part("Beacon", ellipsoid((0,-.04,.40), (.13,.13,.09), 10, 16), 4, "Torso")
    add_part("Back signal", ellipsoid((0,-.33,-.385), (.16,.17,.04), 4, 16), 4, "Torso")
    add_part("Left eye", ellipsoid((-.105,.48,.40), (.038,.075,.024), 10, 14), 5, "Head")
    add_part("Right eye", ellipsoid((.105,.48,.40), (.038,.075,.024), 10, 14), 5, "Head")
    add_part("Smile", tube((-.055,.31,.40),(.055,.31,.40),.012,8), 4, "Head")

    def wing_color(position):
        """按翼片高度在官方薄荷绿到深青色之间生成漫反射色。"""
        t = max(0.0, min(1.0, (position[1] + .83) / 2.25))
        if t < .55:
            ratio = t / .55
            low, high = (.20, .52, .60), (.31, .79, .69)
        else:
            ratio = (t - .55) / .45
            low, high = (.31, .79, .69), (.64, .96, .83)
        return [low[index] + (high[index] - low[index]) * ratio for index in range(3)]

    left_wing = wing(-1)
    right_wing = wing(1)
    add_part("Left wing", left_wing, 0, "WingLeft",
             lambda p: ("WingLeft", "WingLeftTip", max(0,min(1,(abs(p[0])-.42)/.8))),
             [wing_color(position) for position in left_wing[0]])
    add_part("Right wing", right_wing, 0, "WingRight",
             lambda p: ("WingRight", "WingRightTip", max(0,min(1,(abs(p[0])-.42)/.8))),
             [wing_color(position) for position in right_wing[0]])
    for side in (-1, 1):
        label = "Left" if side < 0 else "Right"
        wing_joint = "WingLeft" if side < 0 else "WingRight"
        spot_depth = wing_depth(.98) + .015
        add_part(f"{label} wing spot", ellipsoid((side*.98,.44,spot_depth),(.105,.105,.045),10,14), 4, wing_joint)
        upper = quadratic_curve((.30,.43),(.80,.96),(1.23,.80),7)
        lower = quadratic_curve((.32,.04),(.82,-.08),(1.00,-.52),7)
        veins = [curved_tube([(side*x,y,wing_depth(x)+.025) for x,y in upper],.012,7),
                 curved_tube([(side*x,y,wing_depth(x)+.025) for x,y in lower],.012,7)]
        add_part(f"{label} wing veins", combine(*veins), 6, wing_joint)
    left_antenna = combine(curved_tube([(-.16,.64,.03),(-.24,.91,-.13),(-.43,1.16,-.34),(-.62,1.35,-.57),(-.76,1.34,-.70)],.024),)
    right_antenna = combine(curved_tube([(.16,.64,.03),(.24,.91,.13),(.43,1.16,.34),(.62,1.35,.57),(.76,1.34,.70)],.024),)
    add_part("Left antenna", left_antenna, 4, "AntennaLeft")
    add_part("Right antenna", right_antenna, 4, "AntennaRight")
    add_part("Left signal tip", ellipsoid((-.77,1.34,-.70),(.095,.095,.095),11,16), 5, "AntennaLeft")
    add_part("Right signal tip", ellipsoid((.77,1.34,.70),(.095,.095,.095),11,16), 5, "AntennaRight")
    add_part("Left foot", combine(tube((-.17,-.73,.03),(-.18,-.91,.04),.04), tube((-.18,-.91,.04),(-.32,-.92,.06),.05)), 7, "LegLeft")
    add_part("Right foot", combine(tube((.17,-.73,.03),(.18,-.91,.04),.04), tube((.18,-.91,.04),(.32,-.92,.06),.05)), 7, "LegRight")

    # 写入一个 MAT4 访问器，静止时每根骨骼都会抵消自身绑定平移。
    joint_positions = [(0,0,0),(0,0,0),(-.28,.18,0),(-.80,.18,0),(.28,.18,0),(.80,.18,0),(0,.45,0),(-.16,.65,0),(.16,.65,0),(-.17,-.73,0),(.17,-.73,0)]
    inverse = builder.add_accessor([inverse_translation(point) for point in joint_positions],5126,"MAT4")
    times = builder.add_accessor([0,.25,.5,.75,1],5126,"SCALAR",minimum=[0],maximum=[1])
    angle = .34
    def qz(radians):
        """将绕局部 Z 轴的摆动角转换为单位四元数。"""
        return [0,0,math.sin(radians/2),math.cos(radians/2)]
    animations = {"name": "Courier wings · gentle flap", "samplers": [], "channels": []}
    for node, amplitude in ((2,angle),(4,-angle),(7,.10),(8,-.10)):
        output = builder.add_accessor([qz(0),qz(amplitude),qz(0),qz(-amplitude*.65),qz(0)],5126,"VEC4")
        sampler_index = len(animations["samplers"])
        animations["samplers"].append({"input": times, "output": output, "interpolation": "LINEAR"})
        animations["channels"].append({"sampler": sampler_index, "target": {"node": node, "path": "rotation"}})
    document = {
        "asset": {"version": "2.0", "generator": "Meme Museum Atelier · original procedural model", "copyright": "Signal Moth character study · CC BY 4.0", "extras": {"provenance": "Museum-made interpretive reconstruction from the official Signal Moth model sheet.", "source": "/memes/static/exhibits/signal-moth-model-sheet.svg", "license": "CC-BY-4.0"}},
        "scene": 0, "scenes": [{"name": "Signal Moth model room", "nodes": [0, *part_nodes]}], "nodes": nodes,
        "meshes": builder.meshes, "materials": materials,
        "skins": [{"name": "Signal Moth articulated rig", "skeleton": 0, "joints": list(range(0,11)), "inverseBindMatrices": inverse}],
        "animations": [animations], "accessors": builder.accessors, "bufferViews": builder.views,
        "buffers": [{"byteLength": len(builder.binary)}],
        "extensionsUsed": ["KHR_materials_emissive_strength"],
    }
    json_bytes = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    binary = bytes(builder.binary) + b"\0" * ((4 - len(builder.binary) % 4) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(binary)
    glb = struct.pack("<4sII", b"glTF", 2, total)
    glb += struct.pack("<I4s", len(json_bytes), b"JSON") + json_bytes
    glb += struct.pack("<I4s", len(binary), b"BIN\0") + binary
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_bytes(glb)
    print(f"Generated {OUTPUT.relative_to(ROOT)} · {len(glb):,} bytes · {len(part_nodes)} parts · 11 joints")


if __name__ == "__main__":
    make_glb()
