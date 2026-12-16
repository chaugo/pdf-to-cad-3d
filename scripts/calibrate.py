#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""calibrate.py — 标注优先的比例校准。

把按像素矢量化出的 DXF 校准到真实毫米：
  1. 按标注值/像素距离反算比例（可多组，取中位）；
  2. 变异系数 > 8% 视为测量有误，报错而不是硬用；
  3. 缩放全部几何、把描线数字替换为可编辑 TEXT；
  4. 输出校准报告，列出每条标注的偏差。

用法:
    python scripts/calibrate.py in.dxf --scale 0.24 --texts texts.json -o out/part
    python scripts/calibrate.py in.dxf --pairs "45.0:198,52.38:226,67.80:280" -o out/part

texts.json 格式:
    [{"text": "Ø45.0", "x": 120.0, "y": 88.0, "h": 3.5, "align": "C"}]
    x/y 为【校准后】坐标（mm），或给 px 字段由脚本按比例换算。
"""
import argparse
import json
import os
import statistics
import sys


def parse_pairs(s):
    """解析 "值:像素,值:像素" → [(value, px), ...]"""
    out = []
    for item in s.split(","):
        item = item.strip()
        if not item:
            continue
        v, p = item.split(":")
        out.append((float(v), float(p)))
    return out


def main():
    ap = argparse.ArgumentParser(description="标注优先的比例校准")
    ap.add_argument("input", help="输入 DXF")
    ap.add_argument("-o", "--output", required=True, help="输出基名")
    ap.add_argument("--scale", type=float, help="直接指定 mm/px，跳过反算")
    ap.add_argument("--pairs", help="标注值:像素距离，逗号分隔，如 45.0:198,52.38:226")
    ap.add_argument("--texts", help="待插入的文字 JSON")
    ap.add_argument("--cv-limit", type=float, default=8.0, help="比例变异系数上限（%%）")
    ap.add_argument("--quiet", "-q", action="store_true")
    args = ap.parse_args()

    import ezdxf

    doc = ezdxf.readfile(args.input)
    msp = doc.modelspace()

    # ---- 1. 确定比例 ----
    report = {"scale_source": None, "samples": [], "cv_percent": None}
    scale = args.scale
    if scale is None and args.pairs:
        pairs = parse_pairs(args.pairs)
        samples = []
        for v, px in pairs:
            if px <= 0:
                continue
            samples.append({"value": v, "px": px, "mm_per_px": v / px})
        if not samples:
            raise SystemExit("--pairs 未提供有效样本")
        vals = [s["mm_per_px"] for s in samples]
        cv = statistics.stdev(vals) / statistics.mean(vals) * 100 if len(vals) > 1 else 0.0
        report.update({"samples": samples, "cv_percent": round(cv, 2)})
        if cv > args.cv_limit:
            sys.stdout.write(json.dumps({
                "status": "error",
                "error": "比例变异系数 %.1f%% 超过上限 %.1f%%，说明标注界线测量有误" % (cv, args.cv_limit),
                "samples": samples,
                "advice": "回原图复核每组标注对应的界线；不要用这个比例硬转",
            }, ensure_ascii=False, indent=1) + "\n")
            sys.exit(1)
        scale = statistics.median(vals)
        report["scale_source"] = "median of %d samples" % len(vals)
    elif scale is None:
        scale = 1.0
        report["scale_source"] = "default 1.0（未给 --scale/--pairs）"

    report["scale_mm_per_px"] = scale

    # ---- 2. 缩放几何 ----
    n_scaled = 0
    for e in msp:
        t = e.dxftype()
        if t == "LWPOLYLINE":
            pts = list(e.get_points("xy"))
            e.set_points([(x * scale, y * scale) for x, y in pts])
            n_scaled += 1
        elif t == "LINE":
            e.dxf.start = tuple(c * scale for c in e.dxf.start)
            e.dxf.end = tuple(c * scale for c in e.dxf.end)
            n_scaled += 1
        elif t == "CIRCLE":
            c = e.dxf.center
            e.dxf.center = (c.x * scale, c.y * scale, 0)
            e.dxf.radius = e.dxf.radius * scale
            n_scaled += 1
        elif t == "ELLIPSE":
            c = e.dxf.center
            e.dxf.center = (c.x * scale, c.y * scale, 0)
            mv = e.dxf.major_axis
            e.dxf.major_axis = (mv.x * scale, mv.y * scale, 0)
            n_scaled += 1
        elif t in ("TEXT", "MTEXT"):
            e.dxf.insert = tuple(c * scale for c in e.dxf.insert)
            if t == "TEXT" and e.dxf.hasattr("height"):
                e.dxf.height = e.dxf.height * scale
            n_scaled += 1
    report["entities_scaled"] = n_scaled

    # ---- 3. 插入可编辑标注 ----
    n_text = 0
    if args.texts and os.path.isfile(args.texts):
        from ezdxf.enums import TextEntityAlignment
        items = json.load(open(args.texts, encoding="utf-8"))
        if "尺寸文字" not in doc.layers:
            doc.layers.add("尺寸文字", color=1)
        al = {"L": TextEntityAlignment.LEFT, "C": TextEntityAlignment.CENTER,
              "R": TextEntityAlignment.RIGHT}
        for it in items:
            if "px" in it:
                x = it["px"] * scale
            else:
                x = float(it.get("x", 0))
            if "py" in it:
                y = it["py"] * scale
            else:
                y = float(it.get("y", 0))
            h = float(it.get("h", 3.5))
            tt = msp.add_text(it["text"], dxfattribs={
                "height": h, "layer": "尺寸文字", "style": "Standard"})
            tt.set_placement((x, y), align=al.get(it.get("align", "L"), TextEntityAlignment.LEFT))
            n_text += 1
        report["texts_inserted"] = n_text

    base = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
    out = base + ".dxf"
    doc.saveas(out)

    # ---- 4. 偏差表 ----
    dev = []
    for s in report["samples"]:
        realized = s["px"] * scale
        dev.append({"label": s["value"], "expected": s["value"],
                    "realized": round(realized, 2),
                    "err_mm": round(realized - s["value"], 2),
                    "err_pct": round((realized - s["value"]) / s["value"] * 100, 2)})
    report["deviations"] = dev

    result = {"status": "ok", "dxf": out, **report}
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    if not args.quiet:
        sys.stderr.write("[calib] scale=%.4f mm/px（%s）| 缩放 %d 实体 | 文字 %d\n"
                         % (scale, report["scale_source"], n_scaled, n_text))
        for d in dev:
            sys.stderr.write("         %-10s 期望 %.2f 实测 %.2f 偏差 %+.2fmm (%+.1f%%)\n"
                             % (d["label"], d["expected"], d["realized"], d["err_mm"], d["err_pct"]))
    sys.exit(0)


if __name__ == "__main__":
    main()
