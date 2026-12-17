#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""cv_diagnose.py — 比例校准 CV 超限时的离群组定位。

calibrate.py 只报 CV 超限、要你重测；本脚本告诉你"哪一组最可疑"。
输出每组 mm/px、偏离中位百分比、离群标记，并可出诊断图。

用法:
    python scripts/cv_diagnose.py --pairs "45.0:198,52.38:226,67.8:280,30.2:92"
    python scripts/cv_diagnose.py --file assets/examples/outlier/pairs.json -o work/cv
    python scripts/cv_diagnose.py --pairs "..." --limit 5 -o work/cv

--limit 为偏离中位数的百分比阈值，默认 5%。
退出码: 0 成功 / 1 失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import os
import statistics
import sys


def eprint(*a):
    print(*a, file=sys.stderr)


def parse_pairs_str(s):
    out = []
    for part in s.split(","):
        part = part.strip()
        if not part:
            continue
        if ":" not in part:
            raise ValueError("pairs 格式应为 标注值:像素距离，如 45.0:198")
        a, b = part.split(":", 1)
        v, px = float(a), float(b)
        if px <= 0:
            raise ValueError("像素距离必须大于 0: %s" % part)
        out.append((v, px))
    if not out:
        raise ValueError("--pairs 未提供有效样本")
    return out


def load_pairs_file(path):
    raw = json.load(open(path, encoding="utf-8"))
    items = raw.get("pairs", raw) if isinstance(raw, dict) else raw
    out = []
    for it in items:
        if isinstance(it, dict):
            v, px = float(it.get("value", it.get("标注", 0))), float(it.get("px", it.get("像素", 0)))
        else:
            v, px = float(it[0]), float(it[1])
        if px <= 0:
            raise ValueError("像素距离必须大于 0: %r" % (it,))
        out.append((v, px))
    if not out:
        raise ValueError("文件内没有有效 pairs")
    return out


def plot(pairs, ratios, median, outliers, path):
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
    except Exception:
        return None
    fig, ax = plt.subplots(figsize=(8, 4.5))
    xs = list(range(1, len(pairs) + 1))
    for i, (x, r) in enumerate(zip(xs, ratios)):
        color = "#c0392b" if i in outliers else "#2c3e50"
        ax.bar(x, r, color=color, width=0.55)
        ax.text(x, r, "%s\n%.1f%%" % (("%.4f" % r), (r - median) / median * 100),
                ha="center", va="bottom", fontsize=8)
    ax.axhline(median, color="#27ae60", linestyle="--", linewidth=1.2,
               label="median %.4f" % median)
    ax.set_xticks(xs)
    ax.set_xticklabels(["G%d" % i for i in xs])
    ax.set_ylabel("mm / px")
    ax.set_title("mm/px per group (red = outlier)")
    ax.legend(loc="best", fontsize=8)
    fig.tight_layout()
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    try:
        with open(path, "wb") as f:
            fig.savefig(f, format="png", dpi=110)
    finally:
        plt.close(fig)
    return path


def main():
    ap = argparse.ArgumentParser(description="比例校准离群组定位（不改 calibrate 行为）")
    ap.add_argument("--pairs", help='标注值:像素距离，逗号分隔，如 "45.0:198,52.38:226"')
    ap.add_argument("--file", help="pairs JSON 文件（含 pairs 数组）")
    ap.add_argument("-o", "--output", help="诊断图基名，如 work/cv，产出 <基名>_cv.png")
    ap.add_argument("--limit", type=float, default=5.0, help="偏离中位百分比阈值，默认 5")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    if not args.pairs and not args.file:
        raise ValueError("必须给 --pairs 或 --file")
    pairs = parse_pairs_str(args.pairs) if args.pairs else load_pairs_file(args.file)

    ratios = [v / px for v, px in pairs]
    median = statistics.median(ratios)
    cv_all = round(statistics.stdev(ratios) / statistics.mean(ratios) * 100, 2) if len(ratios) > 1 else 0.0

    samples = []
    outliers = []
    for i, ((v, px), r) in enumerate(zip(pairs, ratios), 1):
        dev = round((r - median) / median * 100, 2)
        is_out = abs(dev) > args.limit
        if is_out:
            outliers.append(i)
        samples.append({"group": i, "value": v, "px": px,
                        "mm_per_px": round(r, 5), "deviation_percent": dev,
                        "outlier": is_out})

    clean = [r for i, r in enumerate(ratios, 1) if i not in outliers]
    cv_clean = round(statistics.stdev(clean) / statistics.mean(clean) * 100, 2) if len(clean) > 1 else 0.0

    plot_path = None
    if args.output:
        plot_path = plot(pairs, ratios, median, set(outliers), os.path.abspath(args.output) + "_cv.png")

    report = {
        "status": "ok",
        "samples": samples,
        "median_mm_per_px": round(median, 5),
        "limit_percent": args.limit,
        "outliers": outliers,
        "cv_percent_all": cv_all,
        "cv_percent_excluding_outliers": cv_clean,
        "plot": plot_path,
        "advice": ("第 %s 组偏离中位 %.1f%% 以上，优先复测其标注界线" % (", ".join(map(str, outliers)), args.limit)
                   if outliers else "未发现超阈值离群组；CV 超限时请检查是否漏读/多读样本"),
    }
    if not args.quiet:
        eprint("outliers=%s  cv_all=%.2f%%  cv_clean=%.2f%%" % (outliers, cv_all, cv_clean))
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.stdout.write(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False) + "\n")
        sys.exit(1)
