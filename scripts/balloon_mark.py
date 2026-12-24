#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""balloon_mark.py — 在可编辑 DXF 上给检验项画气泡编号，并输出映射表。

输入：items.json（dxf_items.py 产出）+ 可编辑 DXF
输出：
  - <out>_balloon.dxf  在原 DXF 上新增「气泡」层：圆 + 引线 + 编号文字
  - <out>_map.json     气泡号 ↔ 项目ID ↔ 原文 ↔ 坐标 ↔ pending

规则：
- 只给 kind=dimension 且 pending=false 的项目画气泡（待确认项不进检验表，也不画）。
- 不修改原文件；不改动已有实体。
- 气泡圆直径按文字高自适应（默认 1.6×字高，最小 18）；引线从气泡指向原文字位置。
- 编号用两位：01, 02 … 便于与检验表对齐。

用法：
  python scripts/balloon_mark.py --dxf <editable.dxf> --items items.json -o balloon_base
"""
import argparse
import json
import math
import os
import sys

import ezdxf


def next_balloon_center(x, y, placed, r, step):
    """在文字附近找一个不与已放气泡重叠的圆心位置。"""
    cands = [(x + 3.0 * r, y + 3.0 * r), (x + 3.0 * r, y - 3.0 * r),
             (x - 3.0 * r, y + 3.0 * r), (x - 3.0 * r, y - 3.0 * r),
             (x, y + 4.0 * r), (x, y - 4.0 * r)]
    for cx, cy in cands:
        ok = True
        for (px, py) in placed:
            if math.hypot(cx - px, cy - py) < 2.2 * r:
                ok = False
                break
        if ok:
            return cx, cy
    return cands[0]


def main():
    ap = argparse.ArgumentParser(description="在 DXF 上画气泡编号并输出映射表")
    ap.add_argument("--dxf", required=True, help="可编辑 DXF")
    ap.add_argument("--items", required=True, help="items.json")
    ap.add_argument("-o", "--out", required=True, help="输出前缀（生成 *_balloon.dxf 与 *_map.json）")
    ap.add_argument("--layer", default="气泡", help="气泡图层名")
    ap.add_argument("--export", default="", help="导出气泡图预览：png 或 pdf（可逗号分隔，如 png,pdf）")
    ap.add_argument("--dpi", type=int, default=150, help="导出 PNG 的 DPI（默认 150）")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    for p in (args.dxf, args.items):
        if not os.path.isfile(p):
            print(json.dumps({"status": "error", "error": "文件不存在: " + p}, ensure_ascii=False))
            sys.exit(1)

    with open(args.items, encoding="utf-8") as f:
        data = json.load(f)
    items = data.get("items", [])
    doc = ezdxf.readfile(args.dxf)
    msp = doc.modelspace()
    if args.layer not in doc.layers:
        doc.layers.add(args.layer, color=1)

    todo = [i for i in items if i["kind"] == "dimension" and not i.get("pending")]
    mapping = []
    placed = []
    base_dxf = os.path.abspath(args.dxf)
    for idx, it in enumerate(todo, 1):
        x = float(it["coords"]["x"])
        y = float(it["coords"]["y"])
        h = float(it.get("height") or 12.0)
        # 气泡半径按字高自适应但封顶 60，避免大字号标注把气泡画成巨圆
        r = max(18.0, min(60.0, 1.6 * h))
        cx, cy = next_balloon_center(x, y, placed, r, 0)
        placed.append((cx, cy))
        # 圆
        msp.add_circle((cx, cy), r, dxfattribs={"layer": args.layer, "color": 1})
        # 编号文字（居中）
        num = "%02d" % idx
        t = msp.add_text(num, dxfattribs={"height": max(8.0, 0.9 * h), "layer": args.layer, "color": 1})
        try:
            from ezdxf.enums import TextEntityAlignment
            t.set_placement((cx, cy), align=TextEntityAlignment.MIDDLE_CENTER)
        except Exception:
            t.set_placement((cx - 0.3 * h, cy - 0.35 * h))
        # 引线：从气泡圆边指向原文字点
        dx, dy = x - cx, y - cy
        L = math.hypot(dx, dy) or 1.0
        sx, sy = cx + dx / L * r, cy + dy / L * r
        msp.add_line((sx, sy), (x, y), dxfattribs={"layer": args.layer, "color": 1})
        mapping.append({
            "balloon": num,
            "item_id": it["id"],
            "raw": it["raw"],
            "nominal": it.get("nominal"),
            "upper": it.get("upper"),
            "lower": it.get("lower"),
            "coords": it["coords"],
            "balloon_center": {"x": round(cx, 1), "y": round(cy, 1)},
            "radius": round(r, 1),
        })

    out_dxf = args.out + "_balloon.dxf"
    out_map = args.out + "_map.json"
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    doc.saveas(out_dxf)
    result = {
        "status": "ok",
        "dxf_in": base_dxf,
        "dxf_out": os.path.abspath(out_dxf),
        "map": os.path.abspath(out_map),
        "balloons": len(mapping),
        "skipped_pending": sum(1 for i in items if i["kind"] == "dimension" and i.get("pending")),
        "mapping": mapping,
    }
    # 可选：把气泡图渲染成 PNG / PDF 供现场核对
    exports = {}
    if (args.export or "").strip():
        fmts = [x.strip().lower() for x in args.export.split(",") if x.strip()]
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from ezdxf.addons.drawing import RenderContext, Frontend, config
            from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
            d3 = ezdxf.readfile(out_dxf)
            # 按图幅估算画布尺寸（避免过大/过小）
            xs, ys = [], []
            for e in d3.modelspace():
                try:
                    if e.dxftype() in ("LINE",):
                        xs += [e.dxf.start.x, e.dxf.end.x]; ys += [e.dxf.start.y, e.dxf.end.y]
                    elif e.dxftype() == "CIRCLE":
                        c = e.dxf.center; r = e.dxf.radius
                        xs += [c.x - r, c.x + r]; ys += [c.y - r, c.y + r]
                    elif e.dxftype() in ("LWPOLYLINE",):
                        for p2 in e.get_points("xy"):
                            xs.append(p2[0]); ys.append(p2[1])
                except Exception:
                    pass
            if xs and ys:
                w_mm = max(50.0, (max(xs) - min(xs)) / 3.5)
                h_mm = max(50.0, (max(ys) - min(ys)) / 3.5)
            else:
                w_mm, h_mm = 420.0, 297.0
            for fmt in fmts:
                fig, ax = plt.subplots(figsize=(w_mm / 25.4, h_mm / 25.4), dpi=args.dpi)
                Frontend(RenderContext(d3), MatplotlibBackend(ax),
                         config=config.Configuration(background_policy=config.BackgroundPolicy.WHITE)
                         ).draw_layout(d3.modelspace(), finalize=True)
                fig.set_size_inches(w_mm / 25.4, h_mm / 25.4)
                outp = args.out + "_balloon." + fmt
                if fmt == "pdf":
                    fig.savefig(outp, format="pdf", facecolor="white")
                else:
                    fig.savefig(outp, format="png", dpi=args.dpi, facecolor="white")
                plt.close(fig)
                exports[fmt] = os.path.abspath(outp)
        except Exception as exc:
            exports["error"] = "render failed: %s" % exc
    if exports:
        result["exports"] = exports

    with open(out_map, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    if args.quiet:
        keys = ("status", "balloons", "skipped_pending", "dxf_out", "map", "exports")
        print(json.dumps({k: result[k] for k in keys if k in result}, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
