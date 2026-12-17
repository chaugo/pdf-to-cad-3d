#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""texts_from_ocr.py — 把描线数字变成可编辑 TEXT 候选（本地离线 OCR）。

两阶段，人工确认前绝不写入 DXF：

1) 出候选:
    python scripts/texts_from_ocr.py drawing.png -o work/texts_candidates.json
2) 人工核对候选 JSON（删掉误认、改错字、必要时改 text），另存为 confirmed.json，再:
    python scripts/texts_from_ocr.py --confirm work/texts_confirmed.json \
        --scale 0.24 -o work/texts.json
3) 交给现有链路:
    python scripts/calibrate.py part.dxf --pairs "..." --texts work/texts.json -o out/part

候选 JSON 中每项含 id/text/box/center_px/score/kind/confirmed=false。
确认文件用同一结构；只处理没有 "keep": false 的项。
退出码: 0 成功 / 1 失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import os
import re
import sys

DIM_RE = re.compile(r"[0-9Ø∅ΦφRrMm±×xX°.,\-+/\s]+")
CJK_RE = re.compile(r"[\u4e00-\u9fff]")


def eprint(*args):
    print(*args, file=sys.stderr)


def is_dimension(text):
    t = text.strip()
    if not t:
        return False
    if CJK_RE.search(t):
        return False
    return bool(re.search(r"[0-9]", t)) and bool(DIM_RE.fullmatch(t))


def box_center(box):
    pts = [[float(p[0]), float(p[1])] for p in box]
    n = len(pts)
    return [round(sum(p[0] for p in pts) / n, 2), round(sum(p[1] for p in pts) / n, 2)]


def box_height(box):
    ys = [float(p[1]) for p in box]
    return max(ys) - min(ys)


def ocr_candidates(path, min_score):
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:
        raise RuntimeError("缺少 rapidocr-onnxruntime，请先 pip install rapidocr-onnxruntime") from exc
    engine = RapidOCR()
    result, _ = engine(path)
    items = []
    for i, row in enumerate(result or [], 1):
        box, text, score = row[0], str(row[1]), float(row[2])
        if score < min_score:
            continue
        items.append({
            "id": i,
            "text": text.strip(),
            "box": [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in box],
            "center_px": box_center(box),
            "height_px": round(box_height(box), 2),
            "score": round(score, 4),
            "kind": "dimension" if is_dimension(text) else "label",
            "confirmed": False,
        })
    return items


def write_json(path, obj):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def main():
    ap = argparse.ArgumentParser(description="图纸文字 OCR 候选（人工确认后才可写入 TEXT）")
    ap.add_argument("image", nargs="?", help="图纸图片（候选模式必填）")
    ap.add_argument("-o", "--output", required=True, help="输出 JSON 路径")
    ap.add_argument("--min-score", type=float, default=0.5, help="候选最低置信度，默认 0.5")
    ap.add_argument("--confirm", help="人工核对后的候选 JSON：据此生成 calibrate 兼容 texts.json")
    ap.add_argument("--scale", type=float, help="mm/px；确认模式必填，与 calibrate --pairs 同源")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    if args.confirm:
        if args.scale is None or args.scale <= 0:
            raise ValueError("确认模式必须提供正数 --scale（mm/px）")
        raw = json.load(open(args.confirm, encoding="utf-8"))
        cands = raw.get("candidates", raw) if isinstance(raw, dict) else raw
        kept = [c for c in cands if c.get("keep", True) and c.get("text")]
        texts = []
        for c in kept:
            cx, cy = c.get("center_px") or box_center(c.get("box", [[0, 0]] * 4))
            h = max(2.5, round(float(c.get("height_px", 20)) * args.scale * 0.75, 2))
            texts.append({
                "text": c["text"],
                "px": round(float(cx), 2),
                "py": round(float(cy), 2),
                "h": h,
                "align": "C",
            })
        write_json(args.output, texts)
        report = {
            "status": "ok",
            "mode": "confirm",
            "source": os.path.abspath(args.confirm),
            "scale_mm_per_px": args.scale,
            "texts": len(texts),
            "output": os.path.abspath(args.output),
            "warning": "py 方向未翻转；如 TEXT 上下颠倒，请按 DXF 来源核对 Y 方向后再跑 calibrate",
        }
    else:
        if not args.image:
            raise ValueError("候选模式需要输入图纸图片")
        if not os.path.isfile(args.image):
            raise IOError("找不到图片: %s" % args.image)
        items = ocr_candidates(args.image, args.min_score)
        report = {
            "status": "ok",
            "mode": "candidates",
            "source": os.path.abspath(args.image),
            "engine": "rapidocr-onnxruntime",
            "min_score": args.min_score,
            "count": len(items),
            "dimensions": sum(1 for c in items if c["kind"] == "dimension"),
            "labels": sum(1 for c in items if c["kind"] == "label"),
            "output": os.path.abspath(args.output),
            "warning": "OCR 结果为候选，必须人工核对删改后才可进入确认模式；本脚本不写 DXF",
        }
        write_json(args.output, {"status": "candidates", "source": report["source"],
                                 "candidates": items})

    print(json.dumps(report, ensure_ascii=False, indent=2))
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.exit(1)
