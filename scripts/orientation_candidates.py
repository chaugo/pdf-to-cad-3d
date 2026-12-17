#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""orientation_candidates.py — 朝向四图确认（0/90/180/270）。

gate_check 的朝向判据有 180° 死区。本脚本不替你决定：把四个候选朝向都转出来，
拼成一张带分数标注的对照图，人工选定后用 --choose 应用。

用法:
    python scripts/orientation_candidates.py drawing.png -o work/orient
    python scripts/orientation_candidates.py drawing.png -o work/orient --ocr   # 附加 OCR 文本证据
    python scripts/orientation_candidates.py drawing.png -o work/orient --choose 0

角度为顺时针；对齐后建议重跑 gate_check。不修改源文件。
退出码: 0 成功 / 1 失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np

ANGLES = [0, 90, 180, 270]


def eprint(*a):
    print(*a, file=sys.stderr)


def load_any(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(path)
        pil = doc[0].render(scale=300 / 72).to_pil()
        arr = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
        doc.close()
        return arr
    arr = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        raise IOError("无法读取图片: %s" % path)
    return arr


def rotate(img, angle):
    if angle == 0:
        return img
    if angle == 90:
        return cv2.rotate(img, cv2.ROTATE_90_CLOCKWISE)
    if angle == 180:
        return cv2.rotate(img, cv2.ROTATE_180)
    if angle == 270:
        return cv2.rotate(img, cv2.ROTATE_90_COUNTERCLOCKWISE)
    raise ValueError("角度只能是 0/90/180/270")


def sharpness(img):
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def make_thumb(img, max_w=460, max_h=360):
    h, w = img.shape[:2]
    s = min(max_w / float(w), max_h / float(h), 1.0)
    return cv2.resize(img, (max(1, int(w * s)), max(1, int(h * s))), interpolation=cv2.INTER_AREA)


def ocr_stats(img):
    from rapidocr_onnxruntime import RapidOCR
    engine = RapidOCR()
    res, _ = engine(img)
    rows = res or []
    if not rows:
        return 0, 0.0
    return len(rows), round(sum(float(r[2]) for r in rows) / len(rows), 3)


def imwrite(path, img):
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".", exist_ok=True)
    cv2.imencode(".png", img)[1].tofile(path)


def main():
    ap = argparse.ArgumentParser(description="朝向四图确认（人工点选后 --choose 应用）")
    ap.add_argument("image", help="图纸图片或 PDF")
    ap.add_argument("-o", "--output", help="输出基名，默认 <源名>_orient")
    ap.add_argument("--choose", type=int, choices=ANGLES, help="人工选定角度（顺时针），输出 *_chosen.png")
    ap.add_argument("--ocr", action="store_true", help="附加 OCR 文本数与均值作为证据（较慢）")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    src = load_any(args.image)
    base = os.path.abspath(args.output or (os.path.splitext(args.image)[0] + "_orient"))
    os.makedirs(os.path.dirname(base) or ".", exist_ok=True)

    variants = []
    thumbs = []
    for a in ANGLES:
        img = rotate(src, a)
        th = make_thumb(img)
        thumbs.append((a, th))
        v = {
            "angle_clockwise": a,
            "size": [int(img.shape[1]), int(img.shape[0])],
            "sharpness": round(sharpness(img), 1),
            "file": base + "_rot%d.png" % a,
        }
        if args.ocr:
            n, mean = ocr_stats(img)
            v["ocr_texts"] = n
            v["ocr_mean_score"] = mean
        imwrite(v["file"], img)
        variants.append(v)

    cell_w, cell_h = 480, 396
    sheet = np.full((cell_h * 2 + 10, cell_w * 2 + 10, 3), 243, dtype=np.uint8)
    for i, (a, th) in enumerate(thumbs):
        r, c = divmod(i, 2)
        x, y = 10 + c * cell_w, 10 + r * cell_h
        cv2.rectangle(sheet, (x, y), (x + cell_w - 10, y + cell_h - 10), (255, 255, 255), -1)
        cv2.rectangle(sheet, (x, y), (x + cell_w - 10, y + cell_h - 10), (170, 170, 170), 1)
        hh, ww = th.shape[:2]
        sheet[y + 5:y + 5 + hh, x + 5:x + 5 + ww] = th
        label = "ANGLE %d  sharp=%.0f" % (a, variants[i]["sharpness"])
        if args.ocr:
            label += "  ocr=%d/%.2f" % (variants[i]["ocr_texts"], variants[i]["ocr_mean_score"])
        cv2.putText(sheet, label, (x + 10, y + cell_h - 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, (35, 35, 35), 1, cv2.LINE_AA)
    sheet_path = base + "_sheet.png"
    imwrite(sheet_path, sheet)

    report = {
        "status": "ok",
        "source": os.path.abspath(args.image),
        "image_size": [int(src.shape[1]), int(src.shape[0])],
        "clockwise_degrees": True,
        "variants": variants,
        "sheet": sheet_path,
        "note": "角度=顺时针；人工看拼图选角度后 --choose <angle> 应用；sharpness 仅作清晰度参考，不作为朝向判定",
    }

    if args.choose is not None:
        chosen = rotate(src, args.choose)
        out_path = base + "_chosen.png"
        imwrite(out_path, chosen)
        report["chosen"] = {"angle_clockwise": args.choose, "file": out_path,
                            "size": [int(chosen.shape[1]), int(chosen.shape[0])]}

    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.stdout.write(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False) + "\n")
        sys.exit(1)
