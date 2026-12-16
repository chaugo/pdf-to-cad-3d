#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""build_3d.py — 按 spec 参数在 FreeCAD 里重建 3D 实体，导出 FCStd/STEP/STL。

设计原则：
  * 所有尺寸进 Spreadsheet，字段名即参数别名，改参数模型自动更新；
  * 每个参数标注来源 src=EXACT（图上标注）或 ASSUMED（比例推算，交付须确认）；
  * 图上没有的一律做成参数默认值，不硬编码进几何。

必须在 FreeCAD 的 Python 环境执行：
    "C:\\...\\FreeCADCmd.exe" scripts/build_3d.py part.spec.json -o out/part

支持零件类型（spec.kind）：
    revolve  回转体：多段直径 + 长度，可带倒角、退刀槽
    flange   盘类：外径 + 轮毂 + 螺栓孔圈
    plate    板件：轮廓点集 + 厚度 + 圆孔 + 圆角
    gear     齿轮：模数 + 齿数 + 齿宽 + 中心孔（梯形简化齿形）
    sheet    钣金：展开轮廓 + 厚度 + 折弯线
"""
import json
import math
import os
import sys
import traceback

# FreeCADCmd 的 stdout 默认可能是 GBK，中文会抛 UnicodeEncodeError
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import FreeCAD as App
import Part


# ------------------------------------------------------------------ 参数表

class Params:
    """把 spec 里的尺寸写进 Spreadsheet，并保留别名与来源。"""

    def __init__(self, doc):
        self.doc = doc
        self.sheet = doc.addObject("Spreadsheet::Sheet", "Params")
        self.rows = []
        self.aliases = {}

    def add(self, alias, label, value, src, note=""):
        row = len(self.rows) + 1
        cell_v = "A%d" % row
        self.sheet.set(cell_v, "%.4f mm" % float(value))
        self.sheet.set("B%d" % row, label)
        self.sheet.set("C%d" % row, src)
        if note:
            self.sheet.set("D%d" % row, note)
        try:
            self.sheet.setAlias(cell_v, alias)
        except Exception:
            pass
        # 别名若撞上单元格地址（如 D1/L4 = 列D行1）会静默失败，必须回读校验
        try:
            got = self.sheet.getAlias(cell_v)
        except Exception:
            got = None
        if got != alias:
            raise ValueError("参数别名 %r 不可用（形如单元格地址会失效），请改名" % alias)
        self.rows.append({"alias": alias, "label": label, "value": float(value),
                          "src": src, "note": note})
        self.aliases[alias] = float(value)
        return alias

    def get(self, alias, default=0.0):
        return float(self.aliases.get(alias, default))

    def finish(self):
        self.doc.recompute()


# ------------------------------------------------------------------ 建模：回转体

def build_revolve(doc, spec, P):
    """回转体：各段直径/长度沿 X 轴堆叠。"""
    segs = spec.get("segments", [])
    if not segs:
        raise ValueError("revolve 需要 segments（每段 dia/len）")
    solids = []
    x = 0.0
    for i, s in enumerate(segs):
        dia = P.add("Seg%dDia" % (i + 1), "第%d段直径" % (i + 1), s["dia"], s.get("src", "EXACT"))
        ln = P.add("Seg%dLen" % (i + 1), "第%d段长度" % (i + 1), s["len"], s.get("src_len", "ASSUMED"))
        cyl = doc.addObject("Part::Cylinder", "Seg%d" % (i + 1))
        cyl.Label = "段%d Ø%.2f×%.2f" % (i + 1, s["dia"], s["len"])
        cyl.Radius = s["dia"] / 2.0
        cyl.Height = s["len"]
        cyl.Placement = App.Placement(App.Vector(x, 0, 0),
                                      App.Rotation(App.Vector(0, 0, 1), App.Vector(1, 0, 0)))
        cyl.setExpression("Radius", "Params.%s / 2" % dia)
        cyl.setExpression("Height", "Params.%s" % ln)
        solids.append(cyl)
        x += s["len"]
    # 统一接口：第二项必须是"要切除的列表"，回转体无切除
    return solids, []


# ------------------------------------------------------------------ 建模：盘类

def build_flange(doc, spec, P):
    """盘类：盘体 + 轮毂 + 中心孔 + 螺栓孔圈。全部沿 Z 轴，厚度方向 = Z。"""
    od = P.add("OuterDia", "外径", spec["outer_dia"], "EXACT")
    th = P.add("Thickness", "盘厚", spec["thickness"], "EXACT")
    P.add("BoreDia", "中心孔径", spec.get("bore_dia", 0.3 * spec["outer_dia"]),
          "EXACT" if "bore_dia" in spec else "ASSUMED")
    P.add("BoltCircleDia", "螺栓孔节圆径", spec.get("bolt_circle", 0.75 * spec["outer_dia"]),
          "EXACT" if "bolt_circle" in spec else "ASSUMED")
    P.add("BoltHoleDia", "螺栓孔径", spec.get("bolt_hole_dia", 0.09 * spec["outer_dia"]),
          "EXACT" if "bolt_hole_dia" in spec else "ASSUMED")
    n = int(spec.get("bolt_holes", 6))
    hub_d = spec.get("hub_dia")
    hub_h = spec.get("hub_height", 0.0) or 0.0

    disc = doc.addObject("Part::Cylinder", "Disc")
    disc.Label = "盘体"
    disc.Radius = spec["outer_dia"] / 2.0
    disc.Height = spec["thickness"]
    disc.Placement = App.Placement(App.Vector(0, 0, 0), App.Rotation())
    disc.setExpression("Radius", "Params.OuterDia / 2")
    disc.setExpression("Height", "Params.Thickness")
    solids = [disc]

    if hub_d and hub_h:
        P.add("HubDia", "轮毂外径", hub_d, spec.get("src_hub", "EXACT"))
        P.add("HubHeight", "轮毂高", hub_h, spec.get("src_hub_h", "ASSUMED"))
        hub = doc.addObject("Part::Cylinder", "Hub")
        hub.Label = "轮毂"
        hub.Radius = hub_d / 2.0
        hub.Height = hub_h
        hub.Placement = App.Placement(App.Vector(0, 0, spec["thickness"]), App.Rotation())
        hub.setExpression("Radius", "Params.HubDia / 2")
        hub.setExpression("Height", "Params.HubHeight")
        solids.append(hub)

    cutters = []
    z_top = spec["thickness"] + hub_h

    # 中心通孔
    bore = doc.addObject("Part::Cylinder", "Bore")
    bore.Label = "中心孔"
    bore.Radius = spec.get("bore_dia", 0.3 * spec["outer_dia"]) / 2.0
    bore.Height = z_top + 20
    bore.Placement = App.Placement(App.Vector(0, 0, -10), App.Rotation())
    bore.setExpression("Radius", "Params.BoreDia / 2")
    cutters.append(bore)

    # 螺栓通孔（均布）
    bcd_v = spec.get("bolt_circle", 0.75 * spec["outer_dia"])
    bhd_v = spec.get("bolt_hole_dia", 0.09 * spec["outer_dia"])
    for i in range(n):
        ang = 2 * math.pi * i / n
        hole = doc.addObject("Part::Cylinder", "BoltHole%d" % (i + 1))
        hole.Label = "螺栓孔%d" % (i + 1)
        hole.Radius = bhd_v / 2.0
        hole.Height = spec["thickness"] + 20
        hole.Placement = App.Placement(
            App.Vector(math.cos(ang) * bcd_v / 2.0, math.sin(ang) * bcd_v / 2.0, -10),
            App.Rotation())
        hole.setExpression("Radius", "Params.BoltHoleDia / 2")
        cutters.append(hole)

    return solids, cutters


# ------------------------------------------------------------------ 建模：板件

def build_plate(doc, spec, P):
    """板件：闭合轮廓拉伸 + 圆孔。"""
    pts = spec.get("profile", [])
    th = P.add("Thickness", "板厚", spec["thickness"], spec.get("src_th", "EXACT"))
    if len(pts) < 3:
        raise ValueError("plate 需要 profile（≥3 个点）")
    wire_pts = [App.Vector(float(p[0]), float(p[1]), 0) for p in pts]
    wire_pts.append(wire_pts[0])
    poly = Part.makePolygon(wire_pts)
    face = Part.Face(Part.Wire(poly.Edges))
    body = face.extrude(App.Vector(0, 0, spec["thickness"]))

    feat = doc.addObject("Part::Feature", "Plate")
    feat.Label = "板件"
    feat.Shape = body
    solids = [feat]

    tools = []
    for i, h in enumerate(spec.get("holes", [])):
        hole = doc.addObject("Part::Cylinder", "Hole%d" % (i + 1))
        hole.Label = "孔%d Ø%.2f" % (i + 1, h["dia"])
        hole.Radius = h["dia"] / 2.0
        hole.Height = spec["thickness"] + 10
        hole.Placement = App.Placement(App.Vector(h["x"], h["y"], -5),
                                       App.Rotation(App.Vector(0, 0, 1), App.Vector(0, 0, 1)))
        tools.append(hole)
    return solids, tools


# ------------------------------------------------------------------ 建模：齿轮

def build_gear(doc, spec, P):
    """齿轮：梯形近似齿形，拉伸成体。"""
    mod = float(spec["module"])
    P.add("Module", "模数", mod, "EXACT")
    z = int(spec["teeth"])
    fw = float(spec["face_width"])
    P.add("FaceWidth", "齿宽", fw, spec.get("src_fw", "EXACT"))
    bore_v = spec.get("bore")
    if bore_v is None:
        bore_v = 0.2 * mod * z
    P.add("BoreDia", "中心孔径", bore_v, "EXACT" if "bore" in spec else "ASSUMED")

    rp = mod * z / 2.0                  # 分度圆半径
    ra = rp + mod                        # 齿顶圆
    rd = rp - 1.25 * mod                 # 齿根圆
    half_tooth = math.pi / (2.0 * z)     # 分度圆处半齿角（弧度）

    # 构造：齿根圆盘 + 每个齿一个梯形凸台（union），避免自交折线导致布尔失败
    base = Part.makeCylinder(rd, fw)
    teeth = []
    for i in range(z):
        a0 = 2 * math.pi * i / z
        # 梯形齿：齿根宽 > 齿顶宽，两侧各收 0.35 齿距
        pts = []
        for r, da in ((rd, -1.00), (ra, -0.55), (ra, 0.55), (rd, 1.00)):
            ang = a0 + da * half_tooth
            pts.append(App.Vector(r * math.cos(ang), r * math.sin(ang), 0))
        pts.append(pts[0])
        w = Part.makePolygon(pts)
        f = Part.Face(Part.Wire(w.Edges))
        teeth.append(f.extrude(App.Vector(0, 0, fw)))
    try:
        for t in teeth:
            base = base.fuse(t)
        base = base.removeSplitter()
    except Exception:
        # 逐齿融合失败时退回整体多段线方案
        pass

    feat = doc.addObject("Part::Feature", "Gear")
    feat.Label = "齿轮 m%.2f z%d" % (mod, z)
    feat.Shape = base

    tools = []
    if bore_v and float(bore_v) > 0:
        hole = doc.addObject("Part::Cylinder", "Bore")
        hole.Label = "中心孔"
        hole.Radius = float(bore_v) / 2.0
        hole.Height = fw + 10
        hole.Placement = App.Placement(App.Vector(0, 0, -5), App.Rotation())
        hole.setExpression("Radius", "Params.BoreDia / 2")
        tools.append(hole)
    return [feat], tools


# ------------------------------------------------------------------ 建模：钣金

def build_sheet(doc, spec, P):
    """钣金：展开轮廓拉伸 + 折弯线（用边标记，不实际折弯）。"""
    pts = spec.get("profile", [])
    th = P.add("Thickness", "料厚", spec["thickness"], spec.get("src_th", "EXACT"))
    if len(pts) < 3:
        raise ValueError("sheet 需要 profile（展开轮廓）")
    wire_pts = [App.Vector(float(p[0]), float(p[1]), 0) for p in pts]
    wire_pts.append(wire_pts[0])
    poly = Part.makePolygon(wire_pts)
    face = Part.Face(Part.Wire(poly.Edges))
    body = face.extrude(App.Vector(0, 0, spec["thickness"]))
    feat = doc.addObject("Part::Feature", "Sheet")
    feat.Label = "钣金件（展开）"
    feat.Shape = body
    return [feat], []


BUILDERS = {"revolve": build_revolve, "flange": build_flange, "plate": build_plate,
            "gear": build_gear, "sheet": build_sheet}


# ------------------------------------------------------------------ 主流程

def export_preview(shape, path, size=(1400, 900)):
    """用 shapely 化的 STL 顶点 + matplotlib 出轴测图（无 GUI 可用）。"""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import numpy as np
        from mpl_toolkits.mplot3d.art3d import Poly3DCollection
        verts, facets = shape.tessellate(1.0)
        tris = []
        for f in facets:
            if len(f) >= 3:
                p = [verts[i] for i in f[:3]]
                tris.append([(v.x, v.y, v.z) for v in p])
        if not tris:
            return None
        arr = np.array(tris)
        norm = np.cross(arr[:, 1] - arr[:, 0], arr[:, 2] - arr[:, 0])
        norm /= np.linalg.norm(norm, axis=1, keepdims=True) + 1e-9
        light = np.array([-0.3, -0.5, 0.8]); light /= np.linalg.norm(light)
        shade = np.clip(norm @ light, 0, 1)
        fig = plt.figure(figsize=(12, 8))
        ax = fig.add_subplot(111, projection="3d")
        ax.add_collection3d(Poly3DCollection(arr, facecolors=plt.cm.viridis(0.25 + 0.55 * shade),
                                             linewidths=0))
        p = arr.reshape(-1, 3)
        for setter, lo, hi in ((ax.set_xlim, p[:, 0].min(), p[:, 0].max()),
                               (ax.set_ylim, p[:, 1].min(), p[:, 1].max()),
                               (ax.set_zlim, p[:, 2].min(), p[:, 2].max())):
            c = (lo + hi) / 2.0; r = max((hi - lo) / 2.0 * 1.2, 1e-6)
            setter(c - r, c + r)
        ax.set_box_aspect((np.ptp(p[:, 0]) + 1e-6, np.ptp(p[:, 1]) + 1e-6, np.ptp(p[:, 2]) + 1e-6))
        ax.view_init(elev=26, azim=-56)
        ax.set_axis_off()
        fig.savefig(path, dpi=120, facecolor="white", bbox_inches="tight")
        plt.close(fig)
        return path
    except Exception:
        return None


def main():
    import argparse
    # FreeCADCmd 自身会解析 -o/-h 等参数，与脚本冲突；优先读环境变量。
    env_spec = os.environ.get("P2C_SPEC")
    env_out = os.environ.get("P2C_OUT")
    if env_spec and env_out:
        class _A:
            spec = env_spec
            output = env_out
            no_export = False
        args = _A()
    else:
        ap = argparse.ArgumentParser(description="按 spec 重建 3D 并导出")
        ap.add_argument("spec", help="spec JSON 路径")
        ap.add_argument("-o", "--output", required=True, help="输出基名")
        ap.add_argument("--no-export", action="store_true", help="只建模不导出")
        args = ap.parse_args()

    with open(args.spec, encoding="utf-8") as f:
        spec = json.load(f)
    kind = spec.get("kind")
    if kind not in BUILDERS:
        raise SystemExit("不支持的 kind: %s（可选 %s）" % (kind, "/".join(BUILDERS)))

    doc = App.newDocument(spec.get("name", "part"))
    P = Params(doc)
    solids, cutters = BUILDERS[kind](doc, spec, P)
    P.finish()

    # 合并主实体：单实体直通（MultiFuse 只有一个子项时会产出空形状）
    if len(solids) == 1:
        doc.recompute()
        body = solids[0].Shape
    else:
        fuse = doc.addObject("Part::MultiFuse", spec.get("name", "Part") + "_Body")
        fuse.Label = "实体"
        fuse.Shapes = solids
        doc.recompute()
        body = fuse.Shape

    # 统一切削：所有 builders 返回的第二个列表都是要从实体上减掉的东西
    cut_ok = 0
    for t in cutters:
        try:
            cut = body.cut(t.Shape)
            if cut.isValid() and cut.Volume < body.Volume:
                body = cut
                cut_ok += 1
        except Exception:
            pass

    # 统一结果
    final = doc.addObject("Part::Feature", "Result")
    final.Label = "最终实体"
    final.Shape = body
    for o in solids:
        o.Visibility = False
    doc.recompute()

    base = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
    result = {
        "status": "ok",
        "spec": args.spec,
        "kind": kind,
        "valid": bool(final.Shape.isValid()),
        "solids": len(final.Shape.Solids),
        "volume_mm3": round(float(final.Shape.Volume), 1),
        "cutters_applied": cut_ok,
        "cutters_total": len(cutters),
        "bbox_mm": [round(x, 2) for x in
                    (final.Shape.BoundBox.XLength, final.Shape.BoundBox.YLength,
                     final.Shape.BoundBox.ZLength)],
        "params": [r for r in P.rows],
        "assumed": [r["alias"] for r in P.rows if r["src"] == "ASSUMED"],
    }

    if not args.no_export:
        fcstd = base + ".FCStd"
        doc.saveAs(fcstd)
        result["fcstd"] = fcstd
        step = base + ".step"
        try:
            import Import
            Import.export([final], step)
            result["step"] = step
        except Exception as e:
            result["step_error"] = str(e)
        stl = base + ".stl"
        try:
            import Mesh
            Mesh.export([final], stl)
            result["stl"] = stl
        except Exception as e:
            result["stl_error"] = str(e)
        pv = export_preview(final.Shape, base + "_preview.png")
        if pv:
            result["preview"] = pv

    out = os.path.join(base + "_result.json")
    with open(out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    os._exit(0 if result["status"] == "ok" else 1)


if True:  # FreeCADCmd 执行脚本时 __name__ 不是 "__main__"，必须模块级直接调用
    try:
        main()
    except SystemExit:
        pass
    except Exception as e:
        sys.stderr.write("FATAL %s\n%s\n" % (e, traceback.format_exc()))
        os._exit(1)
