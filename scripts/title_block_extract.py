#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""title_block_extract.py — 标题栏字段候选提取（本地 OCR）。

两阶段，人工确认前不产出最终 metadata：
1) 出候选:
    python scripts/title_block_extract.py drawing.png -o work/tb_candidates.json
2) 人工核对候选（改错字、删不要的字段、给 kept 项设 "keep": true 或保留默认），另存 confirmed.json，再:
    python scripts/title_block_extract.py --confirm work/tb_confirmed.json -o work/metadata.json

候选字段来自 OCR 与标题栏常见键（图名/图号/材料/比例/版本/设计/审核/日期/工艺/标准化），
值优先取同键文本内的剩余部分，否则取同一行右侧最近文本块。
OCR 结果仅作候选，字段值必须人工确认。
退出码: 0 成功 / 1 失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

FIELDS = ["图名", "图号", "材料", "比例", "版本", "设计", "审核", "日期", "工艺", "标准化"]


def eprint(*a):
    print(*a, file=sys.stderr)


def norm(s):
    return str(s).replace(" ", "").replace("　", "").replace("：", ":").strip()


def read_blocks(path, engine):
    res, _ = engine(path)
    blocks = []
    for row in res or []:
        box = row[0]
        text = str(row[1]).strip()
        score = float(row[2])
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        blocks.append({
            "text": text,
            "box": [[round(float(p[0]), 2), round(float(p[1]), 2)] for p in box],
            "x0": min(xs), "x1": max(xs), "y0": min(ys), "y1": max(ys),
            "cx": (min(xs) + max(xs)) / 2.0, "cy": (min(ys) + max(ys)) / 2.0,
            "h": max(ys) - min(ys), "score": score,
        })
    return blocks


def extract_fields(blocks):
    found = {}
    for b in blocks:
        nt = norm(b["text"])
        for f in FIELDS:
            if not nt.startswith(f):
                continue
            rest = nt[len(f):].lstrip(":")
            val_b = None
            if rest:
                value, vscore = rest, b["score"]
            else:
                row = [o for o in blocks
                       if o is not b and o["x0"] >= b["x1"] - 4
                       and abs(o["cy"] - b["cy"]) <= max(12.0, 0.7 * min(b["h"], o["h"]))
                       and norm(o["text"]) and not any(norm(o["text"]).startswith(x) for x in FIELDS)]
                if not row:
                    value, vscore = "", b["score"]
                else:
                    val_b = min(row, key=lambda o: o["x0"])
                    value, vscore = val_b["text"].strip(), min(b["score"], val_b["score"])
            item = {
                "field": f,
                "value": value,
                "score": round(float(vscore), 3),
                "key_box": b["box"],
                "value_box": val_b["box"] if val_b else None,
                "confirmed": False,
            }
            if not value:
                item["needs_value"] = True
            old = found.get(f)
            better = (old is None
                      or (bool(item["value"]) > bool(old["value"]))
                      or (bool(item["value"]) == bool(old["value"]) and item["score"] > old["score"]))
            if better:
                found[f] = item
            break
    return [found[f] for f in FIELDS if f in found]


def supplement_value(img, item, engine):
    """缺值时裁 key 右侧同行区域放大 2.5x 再识别（单字符值常被整图 OCR 漏检）。"""
    kb = item["key_box"]
    x1 = max(float(p[0]) for p in kb)
    y0 = min(float(p[1]) for p in kb)
    y1 = max(float(p[1]) for p in kb)
    h = max(8.0, y1 - y0)
    H, W = img.shape[:2]
    crop = img[max(0, int(y0 - 2)):min(H, int(y1 + 2)),
               int(x1):min(W, int(x1 + h * 10))]
    if crop.size == 0:
        return None
    crop = cv2.resize(crop, None, fx=2.5, fy=2.5, interpolation=cv2.INTER_CUBIC)
    res, _ = engine(crop)
    rows = [r for r in (res or []) if str(r[1]).strip()]
    if not rows:
        return None
    best = max(rows, key=lambda r: float(r[2]))
    return str(best[1]).strip(), float(best[2])


def main():
    ap = argparse.ArgumentParser(description="标题栏字段候选（人工确认后才生成 metadata）")
    ap.add_argument("image", nargs="?", help="图纸图片（候选模式必填）")
    ap.add_argument("-o", "--output", required=True, help="输出 JSON 路径")
    ap.add_argument("--confirm", help="人工确认后的候选 JSON，生成 metadata.json")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    if args.confirm:
        raw = json.load(open(args.confirm, encoding="utf-8"))
        items = raw.get("fields", raw) if isinstance(raw, dict) else raw
        fields = {}
        dropped = []
        for it in items:
            f = str(it.get("field", "")).strip()
            v = str(it.get("value", "")).strip()
            if not f or not v:
                continue
            if it.get("keep", True) is False:
                dropped.append(f)
                continue
            fields[f] = v
        meta = {
            "source": os.path.abspath(args.confirm),
            "fields": fields,
            "confirmed_by": "human",
            "dropped": dropped,
            "n": len(fields),
        }
        os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as fh:
            json.dump(meta, fh, ensure_ascii=False, indent=2)
        report = {
            "status": "ok",
            "mode": "confirm",
            "output": os.path.abspath(args.output),
            "fields": fields,
            "n": len(fields),
        }
        sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
        sys.exit(0)

    if not args.image:
        raise ValueError("候选模式需要输入图纸图片")
    if not os.path.isfile(args.image):
        raise IOError("找不到图片: %s" % args.image)
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR()
    blocks = read_blocks(args.image, engine)
    fields = extract_fields(blocks)
    img = cv2.imdecode(np.fromfile(args.image, dtype=np.uint8), cv2.IMREAD_COLOR)
    for it in fields:
        if it.get("needs_value") and img is not None:
            got = supplement_value(img, it, engine)
            if got:
                it["value"], sc = got
                it["score"] = round(min(it["score"], sc), 3)
                it["value_source"] = "zoom_ocr"
                it.pop("needs_value", None)
    for it in fields:
        it["confirmed"] = False
    cand = {
        "status": "candidates",
        "source": os.path.abspath(args.image),
        "fields": fields,
        "n": len(fields),
        "found": [it["field"] for it in fields],
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as fh:
        json.dump(cand, fh, ensure_ascii=False, indent=2)
    report = {
        "status": "ok",
        "mode": "candidates",
        "source": cand["source"],
        "output": os.path.abspath(args.output),
        "fields": [{"field": it["field"], "value": it["value"], "score": it["score"]} for it in fields],
        "n": len(fields),
        "warning": "OCR 字段为候选；人工核对后走 --confirm 生成 metadata.json，不自动写任何文件",
    }
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.exit(1)
