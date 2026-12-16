#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""gate_check.py — 开工校验：清晰度 + 朝向。

清晰度：图上最小字符高度（像素）+ 归一化锐度。
朝向：0/90/180/270；判据落在死区时给 warning，不猜。

用法:
    python scripts/gate_check.py <图纸>                # 只判
    python scripts/gate_check.py <图纸> --apply        # 判并存转正图
    python scripts/gate_check.py <图纸> --dry-run      # 只读试连：回报来源/尺寸/可判性，不改源文件
    python scripts/gate_check.py <图纸> --min-char 6

--dry-run 借鉴自 CAD 连接纪律：先只读回报"我读到什么、能判什么"，
确认对象正确再往下走。此模式不写任何文件、不给定论性的通过判定。

退出码: 0 通过 / 2 警告 / 1 不通过 / --dry-run 恒为 0（仅回报）
输出: JSON 到 stdout
"""
import argparse
import json
import os
import sys

import cv2
import numpy as np


def load_gray(path):
    """读取图片为灰度；PDF 走 pypdfium2 渲染首页。"""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".pdf":
        import pypdfium2 as pdfium
        doc = pdfium.PdfDocument(path)
        page = doc[0]
        pil = page.render(scale=300 / 72).to_pil().convert("L")
        arr = np.array(pil)
        doc.close()
        return arr, "pdf"
    arr = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
    if arr is None:
        raise IOError("无法读取图片: %s" % path)
    return arr, "image"


def char_heights(gray):
    """估计字符高度：取二值化后小连通域的高度分位数（近似字形块）。"""
    # 暗字白底：先反转让字为前景
    if np.mean(gray) > 127:
        fg = (gray < 128).astype(np.uint8)
    else:
        fg = (gray > 128).astype(np.uint8)
    n, lab, stats, _ = cv2.connectedComponentsWithStats(fg, connectivity=8)
    hs = []
    h_img, w_img = gray.shape
    for i in range(1, n):
        x, y, w, h, area = stats[i]
        if h < 3 or h > h_img * 0.2:
            continue
        if area < 6:
            continue
        # 字符块宽高比大致在 0.15~3.0
        if w <= 0 or not (0.12 <= w / float(h) <= 3.2):
            continue
        hs.append(h)
    if not hs:
        return None, 0
    hs = np.array(hs)
    # 小字取 25 分位，避免被标题大字拉高
    return float(np.percentile(hs, 25)), len(hs)


def sharpness(gray):
    """归一化锐度：拉普拉斯方差 / 图像对比度，量纲无关。"""
    lap = cv2.Laplacian(gray, cv2.CV_64F)
    var = float(lap.var())
    contrast = float(gray.std()) + 1e-6
    return var / (contrast ** 2) * 100.0


def orientation(gray):
    """判定朝向：基于形态学线条方向 + 文字行方向。

    返回 (angle, signal) ；angle ∈ {0,90,180,270}，signal 描述判据强度。
    """
    h, w = gray.shape
    fg = (gray < 128).astype(np.uint8) if np.mean(gray) > 127 else (gray > 128).astype(np.uint8)
    if fg.sum() < 500:
        return 0, {"status": "warning", "reason": "前景像素过少，无法判定"}

    # 用长核做形态学开运算，分别测横线与竖线长度
    hk = cv2.morphologyEx(fg, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (25, 1)))
    vk = cv2.morphologyEx(fg, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (1, 25)))
    h_len = int(hk.sum())
    v_len = int(vk.sum())
    total = h_len + v_len + 1e-6
    ratio = h_len / total  # >0.5 横线为主

    # 文字行方向：投影法找行
    row_proj = fg.sum(axis=1).astype(np.float64)
    col_proj = fg.sum(axis=0).astype(np.float64)
    row_var = float(np.var(np.convolve(row_proj, np.ones(5) / 5, mode="same")))
    col_var = float(np.var(np.convolve(col_proj, np.ones(5) / 5, mode="same")))

    signal = {"h_ratio": round(ratio, 3), "row_var": round(row_var, 1), "col_var": round(col_var, 1)}
    # 判据死区：横竖比例接近且行列方差接近
    if 0.42 <= ratio <= 0.58 and abs(row_var - col_var) / (max(row_var, col_var) + 1e-6) < 0.25:
        signal.update({"status": "warning", "reason": "横竖特征接近，判据落在死区"})
        return 0, signal

    if ratio >= 0.58:
        # 横线为主 → 图是正的或倒的（180 歧义）
        signal.update({"status": "warning", "reason": "横线为主：0/180 二选一，需人工确认正倒"})
        return 0, signal
    # 竖线为主 → 横版竖放，需转 90 或 270
    signal.update({"status": "warning", "reason": "竖线为主：90/270 二选一，需人工确认翻转"})
    return 90, signal


def main():
    ap = argparse.ArgumentParser(description="开工校验：清晰度 + 朝向")
    ap.add_argument("input", help="图纸路径（pdf/png/jpg）")
    ap.add_argument("--min-char", type=float, default=8.0, help="最小字符高度（像素），默认 8")
    ap.add_argument("--min-sharp", type=float, default=3.0, help="归一化锐度下限，默认 3.0")
    ap.add_argument("--apply", action="store_true", help="按判定结果把转正的图存盘")
    ap.add_argument("--dry-run", action="store_true",
                    help="只读试连：回报来源/尺寸/可判性，不写文件、不给定论")
    ap.add_argument("--quiet", "-q", action="store_true")
    args = ap.parse_args()

    if args.dry_run and args.apply:
        sys.stderr.write("[gate] --dry-run 与 --apply 互斥；已按只读执行\n")

    source = os.path.abspath(args.input)
    gray, kind = load_gray(args.input)
    ch, nblocks = char_heights(gray)
    sh = sharpness(gray)
    angle, osig = orientation(gray)

    # ---- 只读试连：先回报"读到什么、能判什么"，不给通过/不通过结论 ----
    if args.dry_run:
        probe = {
            "mode": "dry_run",
            "status": "ok",
            "source": source,
            "source_kind": kind,
            "image_size": [int(gray.shape[1]), int(gray.shape[0])],
            "exists": os.path.isfile(args.input),
            "size_bytes": os.path.getsize(args.input) if os.path.isfile(args.input) else None,
            "observed": {
                "char_height_px": round(ch, 1) if ch else None,
                "char_blocks": int(nblocks),
                "sharpness": round(sh, 2),
                "orientation": angle,
                "orientation_status": osig.get("status", "ok"),
            },
            "writes_performed": False,
            "note": "只读回报；未修改源文件。确认对象无误后再去掉 --dry-run 正式过闸。",
        }
        sys.stdout.write(json.dumps(probe, ensure_ascii=False, indent=1) + "\n")
        if not args.quiet:
            sys.stderr.write("[gate] dry-run 只读回报 | %s | %s | %dx%d\n"
                             % (kind, os.path.basename(source), probe["image_size"][0],
                                probe["image_size"][1]))
        sys.exit(0)

    checks = []
    if ch is None:
        checks.append({"name": "char_height", "ok": False,
                       "detail": "未检出字形块（可能整图无文字或对比度不足）"})
    else:
        checks.append({"name": "char_height", "ok": ch >= args.min_char,
                       "detail": "最小字符高 %.1fpx（阈值 %.1f，%d 个字形块）" % (ch, args.min_char, nblocks)})
    checks.append({"name": "sharpness", "ok": sh >= args.min_sharp,
                   "detail": "归一化锐度 %.2f（阈值 %.1f）" % (sh, args.min_sharp)})

    passed = all(c["ok"] for c in checks)
    status = "ok" if passed else "error"

    result = {
        "status": status,
        "input": os.path.abspath(args.input),
        "kind": kind,
        "image_size": [int(gray.shape[1]), int(gray.shape[0])],
        "char_height_px": ch,
        "sharpness": round(sh, 2),
        "orientation": {"angle": angle, **osig},
        "checks": checks,
        "advice": [] if passed else [
            "提高分辨率：CAD 里放大视图后重新导出，或直接把 PDF 按 600dpi 渲染",
            "翻拍：正对压平、点屏幕对焦后再拍，别用缩略图",
            "目标：图上最小数字高度 ≥ %dpx" % int(args.min_char),
        ],
    }

    if args.apply and angle:
        rot = cv2.rotate(gray, cv2.ROTATE_90_CLOCKWISE if angle == 90 else cv2.ROTATE_90_COUNTERCLOCKWISE)
        out = os.path.splitext(args.input)[0] + "_rot%d.png" % angle
        cv2.imencode(".png", rot)[1].tofile(out)
        result["rotated_to"] = out

    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    if not args.quiet:
        sys.stderr.write("[gate] %s | 字高 %s | 锐度 %.2f | 朝向 %s\n"
                         % (status, ("%.1fpx" % ch) if ch else "n/a", sh, angle))
    sys.exit(0 if passed else 1)


if __name__ == "__main__":
    main()
