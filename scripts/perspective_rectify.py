#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""perspective_rectify.py — 拍照/扫描图纸的半自动透视矫正。

先 --dry-run 检测外框四角并出带编号预览；人工核对/改坐标后，用 --points 正式变换。
不修改源文件；不确认就不变换。

用法:
    python scripts/perspective_rectify.py photo.png --dry-run -o work/photo
    python scripts/perspective_rectify.py photo.png \
        --points "40,30,1160,35,1165,865,35,870" -o work/photo

角点顺序固定：左上, 右上, 右下, 左下（预览图上的 1/2/3/4）。
退出码: 0 成功 / 1 失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import math
import os
import sys

import cv2
import numpy as np


def eprint(*args):
    print(*args, file=sys.stderr)


def imread_any(path):
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(path)
        pil = doc[0].render(scale=300 / 72).to_pil()
        arr = cv2.cvtColor(np.array(pil), cv2.COLOR_RGB2BGR)
        doc.close()
        return arr, "pdf"
    arr = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    if arr is None:
        raise IOError("无法读取图片: %s" % path)
    return arr, "image"


def order_points(pts):
    """按 x 分左右、再按 y 分上下 → TL, TR, BR, BL。"""
    p = np.asarray(pts, dtype=np.float32).reshape(4, 2)
    left = p[np.argsort(p[:, 0])][:2]
    right = p[np.argsort(p[:, 0])][2:]
    left = left[np.argsort(left[:, 1])]
    right = right[np.argsort(right[:, 1])]
    return np.array([left[0], right[0], right[1], left[1]], dtype=np.float32)


def parse_points(text):
    try:
        v = [float(x) for x in text.replace(";", ",").split(",")]
    except ValueError:
        raise ValueError("--points 必须是 8 个数字，以逗号分隔")
    if len(v) != 8:
        raise ValueError("--points 需要 8 个数字（左上,右上,右下,左下），实际 %d 个" % len(v))
    return order_points(np.array(v, dtype=np.float32).reshape(4, 2))


def detect_corners(img):
    """返回 (最佳四点, 候选列表)。检测不到返回 (None, [])。"""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    edges = cv2.Canny(blur, 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    h, w = img.shape[:2]
    candidates = []
    for c in contours:
        area = float(cv2.contourArea(c))
        if area < 0.20 * w * h:
            continue
        peri = cv2.arcLength(c, True)
        ap = cv2.approxPolyDP(c, 0.02 * peri, True)
        if len(ap) != 4 or not cv2.isContourConvex(ap):
            continue
        pts = order_points(ap.reshape(4, 2))
        candidates.append((area, pts))
    candidates.sort(key=lambda x: -x[0])
    return (candidates[0][1] if candidates else None), candidates


def quality(pts, img_shape):
    """四边形质量：面积占比 + 最大角度偏差。"""
    h, w = img_shape[:2]
    area = abs(float(cv2.contourArea(pts)))
    ratio = area / (w * h)
    devs = []
    for i in range(4):
        a = pts[(i - 1) % 4] - pts[i]
        b = pts[(i + 1) % 4] - pts[i]
        den = float(np.linalg.norm(a) * np.linalg.norm(b)) + 1e-9
        cos = max(-1.0, min(1.0, float(np.dot(a, b) / den)))
        devs.append(abs(math.degrees(math.acos(cos)) - 90.0))
    return round(ratio, 3), round(max(devs), 1)


def draw_preview(img, pts, path):
    out = img.copy()
    cv2.polylines(out, [pts.astype(np.int32)], True, (0, 200, 0), 2)
    for i, (x, y) in enumerate(pts, 1):
        cv2.circle(out, (int(x), int(y)), 9, (0, 0, 235), -1)
        cv2.putText(out, str(i), (int(x) + 12, int(y) - 10),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 0, 235), 2, cv2.LINE_AA)
    cv2.imencode(".png", out)[1].tofile(path)


def main():
    ap = argparse.ArgumentParser(description="图纸透视矫正（半自动，需人工核对角点）")
    ap.add_argument("image", help="图纸图片或 PDF")
    ap.add_argument("-o", "--output", help="输出基名，默认 <源名>_rectify")
    ap.add_argument("--points", help='人工确认的四点 "x,y,x,y,x,y,x,y"（TL,TR,BR,BL）')
    ap.add_argument("--use-detected", action="store_true", help="直接用自动检测的四点（等同人工确认）")
    ap.add_argument("--dry-run", action="store_true", help="只检测并出预览，不做变换")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    img, kind = imread_any(args.image)
    detected, candidates = detect_corners(img)
    base = os.path.abspath(args.output or (os.path.splitext(args.image)[0] + "_rectify"))
    os.makedirs(os.path.dirname(base) or ".", exist_ok=True)

    report = {
        "status": "ok",
        "source": os.path.abspath(args.image),
        "kind": kind,
        "image_size": [int(img.shape[1]), int(img.shape[0])],
        "candidates_found": len(candidates),
        "detected_points": [[round(float(x), 1), round(float(y), 1)] for x, y in detected] if detected is not None else None,
        "used_points": None,
        "warnings": [],
    }

    if args.points:
        pts = parse_points(args.points)
        report["used_points"] = [[round(float(x), 1), round(float(y), 1)] for x, y in pts]
        report["point_source"] = "manual"
    elif args.use_detected:
        if detected is None:
            raise ValueError("自动未检测到外框四角，请改用 --points 手工给点")
        pts = detected
        report["used_points"] = report["detected_points"]
        report["point_source"] = "detected_confirmed"
    else:
        pts = None
        report["point_source"] = "none"

    show = pts if pts is not None else detected
    preview = None
    if show is not None:
        preview = base + "_corners.png"
        draw_preview(img, show, preview)
        report["preview"] = preview
    else:
        report["warnings"].append("未检测到可用外框，请人工取四点后用 --points")

    ratio, dev = quality(show, img.shape) if show is not None else (0.0, 999.0)
    report["area_ratio"] = ratio
    report["max_angle_dev_deg"] = dev
    if show is not None and ratio < 0.30:
        report["warnings"].append("外框仅占画面 %.0f%%，可能不是图纸边框" % (ratio * 100))
    if show is not None and dev > 20:
        report["warnings"].append("角点偏离矩形 %.0f°，请核对外框" % dev)
    if len(candidates) > 1:
        report["warnings"].append("检测到 %d 个四边形候选，已取面积最大者" % len(candidates))

    if not args.dry_run and pts is not None:
        tw = max(float(np.linalg.norm(pts[1] - pts[0])), float(np.linalg.norm(pts[2] - pts[3])))
        th = max(float(np.linalg.norm(pts[3] - pts[0])), float(np.linalg.norm(pts[2] - pts[1])))
        if tw < 50 or th < 50:
            raise ValueError("角点过于集中（输出宽高 <50px），请重新取点")
        if tw > 8000 or th > 8000:
            raise ValueError("输出尺寸 %dx%d 过大，请检查坐标单位" % (round(tw), round(th)))
        dst = np.array([[0, 0], [tw - 1, 0], [tw - 1, th - 1], [0, th - 1]], dtype=np.float32)
        m = cv2.getPerspectiveTransform(pts, dst)
        rect = cv2.warpPerspective(img, m, (int(round(tw)), int(round(th))))
        out_png = base + "_rectified.png"
        cv2.imencode(".png", rect)[1].tofile(out_png)
        report["rectified"] = out_png
        report["output_size"] = [int(round(tw)), int(round(th))]
    else:
        report["rectified"] = None
        report["note"] = "dry-run 或未提供角点，未生成矫正图"

    text = json.dumps(report, ensure_ascii=False, indent=1)
    if not args.quiet:
        eprint("预览图: %s" % preview if preview else "预览图: 无")
    sys.stdout.write(text + "\n")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.stdout.write(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False) + "\n")
        sys.exit(1)
