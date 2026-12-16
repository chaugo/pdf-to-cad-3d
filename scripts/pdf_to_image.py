#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""pdf_to_image.py — PDF 渲染为图片，并可自动裁出真正的图纸区。

用途：机械图纸常以 PPT/报告页形式交付，页面里混着底色、标题栏、页边框。
先裁到图纸白底区，后续矢量化才不会把装饰底纹一起描进去。

用法:
    python scripts/pdf_to_image.py <x.pdf> -o work/                 # 全部页
    python scripts/pdf_to_image.py <x.pdf> -o work/ --auto-crop     # 顺带裁图纸区
    python scripts/pdf_to_image.py <x.pdf> -o work/ --dpi 600 --page 1

输出: JSON 到 stdout，列出每页 PNG 与裁切框
"""
import argparse
import json
import os
import sys

import numpy as np


def find_paper_region(gray, min_ratio=0.05):
    """找最大近白连通域 = 图纸区。返回 (x0,y0,x1,y1) 或 None。"""
    import cv2
    mask = (gray > 235).astype(np.uint8) * 255
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return None
    h, w = gray.shape
    best = None
    for i in range(1, n):
        x, y, ww, hh, area = stats[i]
        # 排除贴边的整体背景（几乎等于整图）
        if ww >= w * 0.98 and hh >= h * 0.98:
            continue
        if area < w * h * min_ratio:
            continue
        if best is None or area > best[4]:
            best = (x, y, x + ww, y + hh, area)
    if best is None:
        return None
    return best[:4]


def main():
    ap = argparse.ArgumentParser(description="PDF → PNG（可裁图纸区）")
    ap.add_argument("input", help="PDF 路径")
    ap.add_argument("-o", "--outdir", default=".", help="输出目录")
    ap.add_argument("--dpi", type=int, default=300, help="渲染 DPI，默认 300")
    ap.add_argument("--page", type=int, default=0, help="只处理指定页（1 起），0=全部")
    ap.add_argument("--auto-crop", action="store_true", help="自动裁出图纸白底区")
    ap.add_argument("--pad", type=int, default=8, help="裁切时外扩像素，默认 8")
    ap.add_argument("--quiet", "-q", action="store_true")
    args = ap.parse_args()

    import pypdfium2 as pdfium
    from PIL import Image

    os.makedirs(args.outdir, exist_ok=True)
    doc = pdfium.PdfDocument(args.input)
    total = len(doc)
    pages = [args.page - 1] if args.page else list(range(total))
    pages = [p for p in pages if 0 <= p < total]
    if not pages:
        sys.stdout.write(json.dumps({"status": "error", "error": "页号越界，共 %d 页" % total},
                                    ensure_ascii=False) + "\n")
        sys.exit(1)

    stem = os.path.splitext(os.path.basename(args.input))[0]
    scale = args.dpi / 72.0
    outputs = []
    for p in pages:
        page = doc[p]
        img = page.render(scale=scale).to_pil().convert("RGB")
        arr = np.array(img.convert("L"))

        base = os.path.join(args.outdir, "%s_p%d.png" % (stem, p + 1))
        img.save(base)
        item = {"page": p + 1, "png": os.path.abspath(base), "size": list(img.size)}

        if args.auto_crop:
            box = find_paper_region(arr)
            if box:
                x0, y0, x1, y1 = box
                pad = args.pad
                x0 = max(0, x0 - pad); y0 = max(0, y0 - pad)
                x1 = min(img.size[0], x1 + pad); y1 = min(img.size[1], y1 + pad)
                crop = img.crop((x0, y0, x1, y1))
                cpath = os.path.join(args.outdir, "%s_p%d_drawing.png" % (stem, p + 1))
                crop.save(cpath)
                item.update({"drawing_png": os.path.abspath(cpath),
                             "crop_box": [int(x0), int(y0), int(x1), int(y1)],
                             "drawing_size": list(crop.size)})
            else:
                item["crop_note"] = "未找到独立白底区，保留整页"
        outputs.append(item)

    doc.close()
    result = {"status": "ok", "page_count": total, "dpi": args.dpi, "outputs": outputs}
    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    if not args.quiet:
        for o in outputs:
            sys.stderr.write("[pdf] p%d → %s%s\n"
                             % (o["page"], o["png"], "  +裁切" if "drawing_png" in o else ""))
    sys.exit(0)


if __name__ == "__main__":
    main()
