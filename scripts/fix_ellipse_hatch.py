#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""fix_ellipse_hatch.py — 把被拟合成 ELLIPSE 的剖面线改回真正的剖面线（斜直线）。

背景：trace_to_cad 把细斜线（剖面线）的像素轮廓当成闭合环，拟合成了极扁的 ELLIPSE。
判定：ELLIPSE 的短/长轴比 ratio <= 0.50 且长轴 a 在合理范围 → 判为剖面线拟合（假椭圆）；
      ratio > 0.55 的视为真曲线（圆弧/椭圆轮廓），保留不动。

修复（每个假椭圆 → 一条穿过中心、沿长轴方向、长度为 2a 的 LINE，放进 hatch 层）：
  - 方向对齐：机械制图剖面线要求 45°（或 30°/60°）；把长轴角度 snap 到最近的 45°/135°（若差 <=8°），
    否则保留原角度（说明它不是标准 45° 剖面线，只换实体不改方向，并计入 unsnapped 计数）。
  - 颜色/线宽：沿用原 ELLIPSE 的 layer/color；默认放 `剖面线` 层、color=8、lineweight=13（0.13mm 细实线）。
  - 保留原有真椭圆；不动轮廓、文字、底衬。

用法：
  python scripts/fix_ellipse_hatch.py --dxf a_editable.dxf -o a_editable_fixed.dxf
  python scripts/fix_ellipse_hatch.py --dxf a_editable.dxf -o out.dxf --ratio 0.50 --snap 45 --report r.json

退出码 0 成功 / 1 失败。结果 JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import math
import os
import sys

import ezdxf


def eprint(*a):
    print(*a, file=sys.stderr)


def classify(e, ratio_max):
    """返回 (is_hatch, a, b, ang_deg)。ang 取长轴方向（度，0~180）。"""
    mv = e.dxf.major_axis
    a = math.hypot(mv.x, mv.y)
    r = float(e.dxf.ratio)
    ang = math.degrees(math.atan2(mv.y, mv.x)) % 180.0
    is_h = (r <= ratio_max) and a >= 6.0
    return is_h, a, a * r, ang


def snap_angle(ang, targets, tol):
    for t in targets:
        d = abs(ang - t)
        if d <= tol:
            return t, True
        if abs(d - 180.0) <= tol and t == 0:
            return t, True
    return ang, False


def main():
    ap = argparse.ArgumentParser(description='把拟合的剖面线 ELLIPSE 改为斜直线')
    ap.add_argument('--dxf', required=True, help='输入 DXF（可编辑版）')
    ap.add_argument('-o', '--output', required=True, help='输出 DXF（*_fixed.dxf）')
    ap.add_argument('--ratio', type=float, default=0.50, help='判假椭圆的 ratio 上限，默认 0.50')
    ap.add_argument('--snap', type=float, default=45.0, help='剖面线目标角度（45/135），默认 45；0=不 snap')
    ap.add_argument('--snap-tol', type=float, default=8.0, help='角度 snap 容差（度），默认 8')
    ap.add_argument('--layer', default='剖面线', help='剖面线图层名，默认 剖面线')
    ap.add_argument('--report', help='把修复报告另存 JSON')
    ap.add_argument('-q', '--quiet', action='store_true')
    args = ap.parse_args()

    if not os.path.isfile(args.dxf):
        raise IOError('找不到文件: ' + args.dxf)
    doc = ezdxf.readfile(args.dxf)
    msp = doc.modelspace()

    if args.layer not in doc.layers:
        doc.layers.add(args.layer, color=8)

    targets = []
    if args.snap and args.snap > 0:
        targets = [args.snap % 180.0, (args.snap + 90.0) % 180.0]

    removed = 0
    added = 0
    kept = 0
    unsnapped = 0
    items = []
    for e in list(msp.query('ELLIPSE')):
        is_h, a, b, ang = classify(e, args.ratio)
        if not is_h:
            kept += 1
            continue
        c = e.dxf.center
        ang2, snapped = snap_angle(ang, targets, args.snap_tol)
        if not snapped:
            unsnapped += 1
        rad = math.radians(ang2)
        dx, dy = math.cos(rad) * a, math.sin(rad) * a
        x1, y1 = c.x - dx, c.y - dy
        x2, y2 = c.x + dx, c.y + dy
        try:
            color = e.dxf.get('color', 256)
        except Exception:
            color = 256
        att = {'layer': args.layer}
        try:
            lw0 = e.dxf.get('lineweight', None)
        except Exception:
            lw0 = None
        if lw0 is not None:
            att['lineweight'] = lw0
        att['color'] = color if color not in (256, None) else 8
        msp.add_line((x1, y1), (x2, y2), dxfattribs=att)
        msp.delete_entity(e)
        removed += 1
        added += 1
        items.append({'center': [round(c.x, 1), round(c.y, 1)], 'a': round(a, 1), 'ratio': round(b / max(a, 1e-9), 2),
                      'ang': round(ang, 1), 'ang_fixed': round(ang2, 1), 'snapped': snapped})

    out = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(out) or '.', exist_ok=True)
    doc.saveas(out)

    d2 = ezdxf.readfile(out)
    from collections import Counter
    types = Counter(e.dxftype() for e in d2.modelspace())
    rep = {
        'status': 'ok', 'input': os.path.abspath(args.dxf), 'output': out,
        'ratio_max': args.ratio, 'snap_targets': targets,
        'ellipse_removed': removed, 'line_added': added, 'true_ellipse_kept': kept,
        'unsnapped': unsnapped,
        'qc': {'types': dict(types), 'ellipse_left': types.get('ELLIPSE', 0),
               'hatch_lines': sum(1 for x in d2.modelspace()
                                  if x.dxftype() == 'LINE' and x.dxf.get('layer') == args.layer)},
        'items': items,
    }
    if args.report:
        json.dump(rep, open(args.report, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)
    if not args.quiet:
        eprint('removed=%d added=%d kept=%d unsnapped=%d ellipse_left=%d' %
               (removed, added, kept, unsnapped, rep['qc']['ellipse_left']))
    sys.stdout.write(json.dumps(rep, ensure_ascii=False, indent=1) + '\n')
    sys.exit(0)


if __name__ == '__main__':
    try:
        main()
    except Exception as exc:
        sys.stderr.write('FATAL %s\n' % exc)
        sys.exit(1)
