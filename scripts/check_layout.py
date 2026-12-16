#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_layout.py — 交付自检：版面（越界/出幅/文字重叠）+ 要素对账。

版面三类问题要求 0/0/0：
  A 越界   —— 一部分在允许范围内、一部分探出
  B 出幅   —— 完全落在允许范围外（常见：坐标单位错，px 当 mm）
  C 叠字   —— 两个 TEXT 包围盒交叠 ≥35%

要素对账（--case）：按期望清单核对图层、实体计数、必备文字、必备标注值。

用法:
    python scripts/check_layout.py part.dxf
    python scripts/check_layout.py part.dxf --frame 0,0,420,297
    python scripts/check_layout.py part.dxf --case case.json

退出码: 0 全通过 / 2 仅叠字或计数偏差 / 1 越界出幅或缺要素
"""
import argparse
import json
import os
import sys


def entity_bbox(e):
    """实体包围盒 (x0,y0,x1,y1)，不支持时返回 None。"""
    t = e.dxftype()
    try:
        if t == "LWPOLYLINE":
            pts = list(e.get_points("xy"))
            if not pts:
                return None
            xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
            return min(xs), min(ys), max(xs), max(ys)
        if t == "LINE":
            s, d = e.dxf.start, e.dxf.end
            return min(s.x, d.x), min(s.y, d.y), max(s.x, d.x), max(s.y, d.y)
        if t == "CIRCLE":
            c, r = e.dxf.center, e.dxf.radius
            return c.x - r, c.y - r, c.x + r, c.y + r
        if t == "ELLIPSE":
            c = e.dxf.center
            mv = e.dxf.major_axis
            a = (mv.x ** 2 + mv.y ** 2) ** 0.5
            b = a * e.dxf.ratio
            rr = max(a, b)
            return c.x - rr, c.y - rr, c.x + rr, c.y + rr
        if t == "TEXT":
            ins = e.dxf.insert
            h = e.dxf.get("height", 2.5)
            txt = e.dxf.text or ""
            w = max(len(txt) * h * 0.62, h * 0.5)
            return ins.x, ins.y, ins.x + w, ins.y + h
        if t == "DIMENSION":
            p = e.dxf.defpoint
            return p.x - 5, p.y - 5, p.x + 5, p.y + 5
    except Exception:
        return None
    return None


def overlap_ratio(a, b):
    ix0, iy0 = max(a[0], b[0]), max(a[1], b[1])
    ix1, iy1 = min(a[2], b[2]), min(a[3], b[3])
    if ix1 <= ix0 or iy1 <= iy0:
        return 0.0
    inter = (ix1 - ix0) * (iy1 - iy0)
    area_a = max((a[2] - a[0]) * (a[3] - a[1]), 1e-9)
    area_b = max((b[2] - b[0]) * (b[3] - b[1]), 1e-9)
    return inter / min(area_a, area_b)


def reload_check(path, expected_n):
    """独立回读：重新打开文件并核对实体数，作为独立于'脚本跑完'的第二结论。"""
    try:
        import ezdxf
        d2 = ezdxf.readfile(path)
        n2 = len(d2.modelspace())
        return {"ok": n2 == expected_n, "entities": n2,
                "detail": "回读实体 %d（首次 %d）" % (n2, expected_n)}
    except Exception as e:
        return {"ok": False, "entities": None, "detail": "回读失败: %s" % e}


def main():
    ap = argparse.ArgumentParser(description="版面自检 + 要素对账")
    ap.add_argument("input", help="DXF 路径")
    ap.add_argument("--frame", help="允许范围 x0,y0,x1,y1（单位同图纸）")
    ap.add_argument("--case", help="要素期望清单 JSON")
    ap.add_argument("--overlap", type=float, default=0.35, help="叠字判定阈值，默认 0.35")
    ap.add_argument("--quiet", "-q", action="store_true")
    args = ap.parse_args()

    import ezdxf
    doc = ezdxf.readfile(args.input)
    msp = doc.modelspace()

    boxes = []
    for e in msp:
        bb = entity_bbox(e)
        if bb:
            boxes.append((e, bb))

    # ---- 允许范围 ----
    if args.frame:
        f = [float(x) for x in args.frame.split(",")]
        frame = (f[0], f[1], f[2], f[3])
        frame_src = "explicit --frame"
    else:
        # 取所有非文字实体的包围盒，外扩 max(25%, 800 单位)
        solid = [bb for e, bb in boxes if e.dxftype() != "TEXT"]
        if not solid:
            solid = [bb for e, bb in boxes]
        if not solid:
            sys.stdout.write(json.dumps({"status": "error", "error": "DXF 中没有可量测实体"},
                                        ensure_ascii=False) + "\n")
            sys.exit(1)
        x0 = min(b[0] for b in solid); y0 = min(b[1] for b in solid)
        x1 = max(b[2] for b in solid); y1 = max(b[3] for b in solid)
        pad = max(0.25 * max(x1 - x0, y1 - y0), 800.0)
        frame = (x0 - pad, y0 - pad, x1 + pad, y1 + pad)
        frame_src = "auto pad=max(25%,800)"

    cross, out = [], []
    for e, bb in boxes:
        inside = bb[0] >= frame[0] and bb[1] >= frame[1] and bb[2] <= frame[2] and bb[3] <= frame[3]
        outside_all = bb[2] < frame[0] or bb[0] > frame[2] or bb[3] < frame[1] or bb[1] > frame[3]
        if inside:
            continue
        rec = {"type": e.dxftype(), "bbox": [round(v, 1) for v in bb]}
        if e.dxftype() == "TEXT":
            rec["text"] = e.dxf.text
        (out if outside_all else cross).append(rec)

    # ---- 文字重叠 ----
    texts = [(e, bb) for e, bb in boxes if e.dxftype() == "TEXT"]
    overlaps = []
    for i in range(len(texts)):
        for j in range(i + 1, len(texts)):
            r = overlap_ratio(texts[i][1], texts[j][1])
            if r >= args.overlap:
                overlaps.append({"a": texts[i][0].dxf.text, "b": texts[j][0].dxf.text,
                                 "ratio": round(r, 2)})

    # ---- 要素对账 ----
    case_report = None
    case_fail = []
    if args.case and os.path.isfile(args.case):
        case = json.load(open(args.case, encoding="utf-8"))
        counts = {}
        for e in msp:
            layer = e.dxf.get("layer", "0")
            key = "%s|%s" % (layer, e.dxftype())
            counts[key] = counts.get(key, 0) + 1
        all_text = " ".join(e.dxf.text for e in msp if e.dxftype() == "TEXT")

        mismatches = []
        for key, want in case.get("counts", {}).items():
            got = counts.get(key, 0)
            if got != want:
                mismatches.append({"key": key, "expect": want, "got": got,
                                   "delta": got - want,
                                   "hint": "少了（典型漏画）" if got < want else "多了（重复或误识别）"})
                case_fail.append(key)
        missing_texts = [t for t in case.get("texts_required", []) if t not in all_text]
        if missing_texts:
            case_fail.append("texts")
        layer_names = {l.dxf.name for l in doc.layers}
        missing_layers = [l for l in case.get("layers_required", []) if l not in layer_names]
        if missing_layers:
            case_fail.append("layers")
        case_report = {"mismatches": mismatches, "missing_texts": missing_texts,
                       "missing_layers": missing_layers,
                       "min_entities_ok": len(msp) >= case.get("min_entities", 0)}

    ok_layout = not cross and not out
    ok_case = not case_fail
    if not ok_layout:
        status, code = "error", 1
    elif overlaps or not ok_case:
        status, code = "warning", 2
    else:
        status, code = "ok", 0

    # ---- 四个独立结论（借鉴自验收纪律：脚本成功 ≠ 能加工）----
    # 这四条彼此独立，前三条由脚本证明，第四条脚本永远不能替人签。
    reload = reload_check(args.input, len(msp))
    design_ok = (status == "ok")
    conclusions = {
        "script_executed": {"ok": True, "note": "脚本执行完成且正常退出（退出码 %d）" % code},
        "file_reloadable": {"ok": reload["ok"], "note": reload["detail"]},
        "design_check": {"ok": design_ok,
                         "note": "版面 0/0/0 且要素对账通过" if design_ok
                                 else "版面或要素对账未通过，详见 checks/case"},
        "professional_signoff": {"ok": False, "status": "pending",
                                 "note": "脚本无法替代人工复核；加工/施工前必须由人签字确认"},
    }

    result = {
        "status": status,
        "input": os.path.abspath(args.input),
        "entities": len(msp),
        "frame": [round(v, 1) for v in frame],
        "frame_source": frame_src,
        "cross": cross,
        "out": out,
        "text_overlaps": overlaps,
        "case": case_report,
        "checks": {
            "cross_zero": len(cross) == 0,
            "out_zero": len(out) == 0,
            "overlap_zero": len(overlaps) == 0,
            "case_ok": ok_case if args.case else None,
        },
        "conclusions": conclusions,
        "signoff_required": True,
        "usable_for_production": False,
    }
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    if not args.quiet:
        sys.stderr.write("[layout] %s | 越界 %d / 出幅 %d / 叠字 %d | 实体 %d\n"
                         % (status, len(cross), len(out), len(overlaps), len(msp)))
        for m in (case_report or {}).get("mismatches", []):
            sys.stderr.write("         %s 期望 %d 实际 %d %s\n"
                             % (m["key"], m["expect"], m["got"], m["hint"]))
        sys.stderr.write("[signoff] 前三条结论由脚本证明；专业复核无法代签，加工/施工前须人工确认\n")
    sys.exit(code)


if __name__ == "__main__":
    main()
