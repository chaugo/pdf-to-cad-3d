#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""traced_to_editable.py — 把“描线版”DXF 批处理升级为“可编辑版”DXF。

做什么（顺序固定）：
  1) 读原图 OCR 候选文字（本地离线 RapidOCR，带坐标框）；
  2) 按项目启用“白底掩码”清掉文字区的描线笔画（4 面 SOLID，layer 文字底衬）；
  3) 把候选写成可编辑 TEXT（layer 标注文字，样式 _TEXT_FONT 默认 msyh.ttc）；
  4) 写回 *_editable.dxf，并输出 result.json（含文字清单、删除统计、QC）。

不做什么：不修轮廓、不重画剖面线、不改原 DXF；不改 OCR 文本内容（需人工核对的用 --review 导出列表）。

用法：
  python scripts/traced_to_editable.py --dxf work/a.dxf --image work/a.png -o work/a_editable.dxf
  python scripts/traced_to_editable.py --dxf a.dxf --image a.png -o out/a_editable.dxf \
      --min-score 0.55 --cover-pad 6 --no-cover

退出码：0 成功 / 1 失败。结果 JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import math
import os
import sys

import ezdxf
from ezdxf.enums import TextEntityAlignment

DEFAULT_FONT = 'msyh.ttc'


def eprint(*a):
    print(*a, file=sys.stderr)


def normalize_ocr_text(t):
    """只做“看得见的等价归一”，不改语义：Ø/@→Ø、^→±、全角括号→半角。"""
    t = str(t).strip()
    t = t.replace('@', 'Ø').replace('Φ', 'Ø').replace('φ', 'Ø').replace('∅', 'Ø')
    t = t.replace('（', '(').replace('）', ')')
    t = t.replace('^', '±')
    return t


def ocr_items(image_path, min_score):
    from rapidocr_onnxruntime import RapidOCR
    eng = RapidOCR()
    res, _ = eng(image_path)
    out = []
    for row in res or []:
        box, text, sc = row[0], str(row[1]).strip(), float(row[2])
        if sc < min_score or not text:
            continue
        xs = [float(p[0]) for p in box]
        ys = [float(p[1]) for p in box]
        out.append({
            'text': normalize_ocr_text(text),
            'raw': text,
            'score': round(sc, 4),
            'box': [[round(float(p[0]), 1), round(float(p[1]), 1)] for p in box],
            'x0': round(min(xs), 1), 'y0': round(min(ys), 1),
            'x1': round(max(xs), 1), 'y1': round(max(ys), 1),
            'h': round(max(ys) - min(ys), 1),
        })
    return out


def to_dxf_xy(px, py, H, scale=1.0):
    return (px * scale, (H - py) * scale)


def add_text(doc, msp, text, cx, cy, h, rot, layer, font):
    style = '_TEXT_FONT'
    try:
        if style not in doc.styles:
            doc.styles.add(style, font=font)
    except Exception:
        style = 'Standard'
    t = msp.add_text(text, dxfattribs={'layer': layer, 'height': round(h, 1),
                                       'style': style, 'rotation': rot})
    t.set_placement((cx, cy), align=TextEntityAlignment.MIDDLE_CENTER)
    return t


def cover_area(msp, x0, y0, x1, y1, layer):
    """用 4 面 SOLID 填白（比单块 SOLID 更稳的遮盖写法）。"""
    s = msp.add_solid([(x0, y0), (x1, y0), (x0, y1), (x1, y1)], dxfattribs={'layer': layer})
    try:
        s.rgb = (255, 255, 255)
    except Exception:
        pass
    return s


def main():
    ap = argparse.ArgumentParser(description='描线版 DXF -> 可编辑版 DXF（文字改 TEXT）')
    ap.add_argument('--dxf', required=True, help='输入的描线版 DXF')
    ap.add_argument('--image', required=True, help='对应原图（像素坐标与 DXF 同源）')
    ap.add_argument('-o', '--output', required=True, help='输出 DXF 路径（*_editable.dxf）')
    ap.add_argument('--min-score', type=float, default=0.55, help='OCR 候选最低置信度，默认 0.55')
    ap.add_argument('--cover-pad', type=float, default=6.0, help='文字底衬外扩像素，默认 6')
    ap.add_argument('--no-cover', action='store_true', help='不加白色底衬（仅写 TEXT）')
    ap.add_argument('--layer-text', default='标注文字')
    ap.add_argument('--layer-cover', default='文字底衬')
    ap.add_argument('--font', default=DEFAULT_FONT, help='TEXT 样式字体，默认 msyh.ttc')
    ap.add_argument('--rot-h', type=float, default=0.0, help='竖向 OCR 框判定阈值（高/宽 > 此值 → 90°）')
    ap.add_argument('--review', help='把 OCR 候选导出为待人工核对 JSON')
    ap.add_argument('-q', '--quiet', action='store_true')
    args = ap.parse_args()

    for p in (args.dxf, args.image):
        if not os.path.isfile(p):
            raise IOError('找不到文件: ' + p)

    from PIL import Image
    W, H = Image.open(args.image).size
    doc = ezdxf.readfile(args.dxf)
    msp = doc.modelspace()

    items = ocr_items(args.image, args.min_score)
    if args.review:
        json.dump({'source': os.path.abspath(args.image), 'H': H,
                   'candidates': items}, open(args.review, 'w', encoding='utf-8'),
                  ensure_ascii=False, indent=1)

    if args.layer_text not in doc.layers:
        doc.layers.add(args.layer_text, color=7)
    if args.layer_cover not in doc.layers:
        doc.layers.add(args.layer_cover, color=7)

    n_text = 0
    for it in items:
        cx, cy = (it['x0'] + it['x1']) / 2.0, (it['y0'] + it['y1']) / 2.0
        dx, dy = to_dxf_xy(cx, cy, H)
        h = max(6.0, round(0.72 * it['h'], 1))
        rot = 90.0 if (args.rot_h and (it['y1'] - it['y0']) / max(1.0, it['x1'] - it['x0']) > args.rot_h) else 0.0
        add_text(doc, msp, it['text'], dx, dy, h, rot, args.layer_text, args.font)
        n_text += 1

    n_cover = 0
    if not args.no_cover:
        pad = args.cover_pad
        for it in items:
            bx0, by0 = to_dxf_xy(it['x0'] - pad, it['y1'] + pad, H)
            bx1, by1 = to_dxf_xy(it['x1'] + pad, it['y0'] - pad, H)
            x0, x1 = sorted((bx0, bx1))
            y0, y1 = sorted((by0, by1))
            cover_area(msp, x0, y0, x1, y1, args.layer_cover)
            n_cover += 1

    out_abs = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out_abs) or '.', exist_ok=True)
    doc.saveas(out_abs)

    # 回读 QC
    d2 = ezdxf.readfile(out_abs)
    m2 = d2.modelspace()
    from collections import Counter
    types = Counter(e.dxftype() for e in m2)
    report = {
        'status': 'ok',
        'input_dxf': os.path.abspath(args.dxf),
        'image': os.path.abspath(args.image),
        'output': out_abs,
        'image_size': [W, H],
        'min_score': args.min_score,
        'text_added': n_text,
        'cover_added': n_cover,
        'qc': {'entities': len(m2), 'types': dict(types),
               'texts': len(m2.query('TEXT')),
               'layers': [l.dxf.name for l in d2.layers][:12]},
        'texts': [it['text'] for it in items],
        'text_scores': {it['text']: it['score'] for it in items},
    }
    if not args.quiet:
        eprint('text=%d cover=%d out=%s' % (n_text, n_cover, out_abs))
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=1) + '\n')
    sys.exit(0)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.stderr.write('FATAL %s\n' % exc)
        sys.exit(1)
