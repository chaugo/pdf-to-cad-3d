#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""hatch_filter.py — 剖视图/剖面线过滤（保留轮廓，去掉密集斜填充线）。

流程：Canny + 概率霍夫找线段 → 统计角度主峰 → 仅在主峰 ± 一个分箱内的线段擦白。
不修改源文件；输出 <基名>_clean.png + JSON。

用法:
    python scripts/hatch_filter.py section_hatched.png -o work/section_clean
    python scripts/hatch_filter.py section_hatched.png -o work/section_clean --preview

退出码: 0 成功（含未检出主峰的原样输出） / 1 失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import math
import os
import sys

import cv2
import numpy as np


def eprint(*a):
    print(*a, file=sys.stderr)


def load_gray(path):
    arr = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        raise IOError("无法读取图片: %s" % path)
    return arr


def ang_diff(a, b):
    d = abs(a - b) % 180.0
    return min(d, 180.0 - d)


def find_hatch(gray, min_len=20, max_gap=3, threshold=30, bin_deg=5):
    edges = cv2.Canny(gray, 60, 160)
    lines = cv2.HoughLinesP(edges, 1, np.pi / 180.0, threshold=threshold,
                            minLineLength=min_len, maxLineGap=max_gap)
    segs = []
    if lines is None:
        return segs, None
    for l in np.asarray(lines).reshape(-1, 4):
        x1, y1, x2, y2 = map(int, l)
        ang = math.degrees(math.atan2(y2 - y1, x2 - x1)) % 180.0
        ln = float(math.hypot(x2 - x1, y2 - y1))
        segs.append({"x1": x1, "y1": y1, "x2": x2, "y2": y2, "ang": ang, "len": ln})
    nb = int(round(180.0 / bin_deg))
    bins = [0] * nb
    for s in segs:
        bins[int(s["ang"] // bin_deg) % nb] += 1
    best = max(range(nb), key=lambda i: bins[i])
    center = (best + 0.5) * bin_deg
    peak = sum(bins[(best + k) % nb] for k in (-1, 0, 1))
    return segs, {"center_deg": center, "peak_count": peak, "total": len(segs),
                  "ratio": round(peak / max(1, len(segs)), 3), "bins": nb}


def main():
    ap = argparse.ArgumentParser(description="剖面线过滤（去密集斜线，保留轮廓）")
    ap.add_argument("image", help="输入图纸图片")
    ap.add_argument("-o", "--output", required=True, help="输出基名（不含扩展名）")
    ap.add_argument("--min-len", type=float, default=20.0, help="霍夫最小线段长")
    ap.add_argument("--max-gap", type=float, default=3.0, help="霍夫最大线段间隙")
    ap.add_argument("--threshold", type=int, default=30, help="霍夫投票阈值")
    ap.add_argument("--bin-deg", type=float, default=5.0, help="角度分箱（度）")
    ap.add_argument("--ratio", type=float, default=0.30, help="判定主峰所需的最小线段占比")
    ap.add_argument("--min-peak", type=int, default=15, help="判定主峰所需的最小线段数")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    gray = load_gray(args.image)
    segs, stat = find_hatch(gray, args.min_len, args.max_gap, args.threshold, args.bin_deg)
    base = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
    out_path = base + "_clean.png"

    report = {
        "status": "ok",
        "source": os.path.abspath(args.image),
        "image_size": [int(gray.shape[1]), int(gray.shape[0])],
        "hough": stat,
        "erased_segments": 0,
        "output": None,
        "warnings": [],
    }

    if not segs or stat is None:
        report["warnings"].append("未检测到线段，原样输出")
    elif stat["peak_count"] < args.min_peak or stat["ratio"] < args.ratio:
        report["warnings"].append(
            "主峰不显著（%d 条，占 %.0f%%），未擦除，原样输出" % (stat["peak_count"], stat["ratio"] * 100))
        cleaned = gray.copy()
        cv2.imencode(".png", cleaned)[1].tofile(out_path)
        report["output"] = out_path
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        sys.exit(0)
    else:
        center = stat["center_deg"]
        mask = np.zeros_like(gray)
        n = 0
        for s in segs:
            if ang_diff(s["ang"], center) <= args.bin_deg * 1.5:
                cv2.line(mask, (s["x1"], s["y1"]), (s["x2"], s["y2"]), 255, 3)
                n += 1
        cleaned = gray.copy()
        cleaned[mask > 0] = 255
        cv2.imencode(".png", cleaned)[1].tofile(out_path)
        report["erased_segments"] = n
        report["output"] = out_path

    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.stdout.write(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False) + "\n")
        sys.exit(1)
