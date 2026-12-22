#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""score.py — 图纸识别/重建质量的量化打分（配合 assets/bench/*.truth.json）。

四个指标（0~100），加权成总分：
  1) 文字准确率 text      —— 真值文字清单 vs DXF 中 TEXT（归一化 + 别名 + 部分匹配）
  2) 图元完整率 entity    —— 关键图元计数（CIRCLE / ELLIPSE / 指定图层实体数）与禁止项
  3) 结构正确率 structure —— 剖面线层角度分布、必需图层是否齐全
  4) 渲染回对   render    —— CAD 渲染图与原图墨迹的双向覆盖率（容差 2px 的 F1）

用法:
    python scripts/score.py --truth assets/bench/fig2.truth.json
    python scripts/score.py --truth assets/bench/fig2.truth.json --dxf path/to/part.dxf
    python scripts/score.py --truth assets/bench/fig2.truth.json --json results.json

真值文件字段（全部可选，缺省跳过对应项）:
    source_image      原图路径（相对 truth 文件目录或绝对）
    expected_texts    期望出现的文字清单
    text_aliases      {标准写法: [可接受写法, ...]}
    expected_counts   {"CIRCLE": 4, "ELLIPSE": 0}
    forbidden_counts  {"ELLIPSE": 0}
    layers_required   ["标注文字", "剖面线"]
    hatch_layer       剖面线所在图层名
    hatch_angle_deg   期望剖面线角度（默认 45）
    hatch_angle_tol   角度容差（默认 5）
    hatch_min_lines   剖面线最少条数
    render_iou_min    渲染回对最低要求（仅用于判定 pass，不参与加权）

退出码: 0 成功（不论分数高低） / 1 运行失败。JSON 到 stdout，提示到 stderr。
"""
import argparse
import json
import math
import os
import re
import sys

import ezdxf


def eprint(*a):
    print(*a, file=sys.stderr)


def norm(s):
    s = str(s).strip()
    s = s.replace(" ", "").replace("　", "").replace("\t", "")
    for ch in ("ø", "⌀", "φ", "Φ", "∅", "O"):
        s = s.replace(ch, "Ø") if ch != "O" else s
    s = s.replace("（", "(").replace("）", ")")
    s = s.replace("±", "±").replace("＋", "+").replace("－", "-")
    s = s.replace("×", "x").replace("x", "x")
    return s


def read_texts(msp):
    out = []
    for e in msp.query("TEXT MTEXT"):
        try:
            if e.dxftype() == "MTEXT":
                t = e.plain_text()
            else:
                t = e.dxf.text
            out.append(str(t))
        except Exception:
            pass
    return out


def score_text(expected, aliases, cad_texts):
    """返回 (score0_100, details)。命中=1，部分=0.5，未命中=0。"""
    if not expected:
        return None, {"skipped": True}
    norm_aliases = {}
    for k, vs in (aliases or {}).items():
        norm_aliases[norm(k)] = [norm(v) for v in vs]
    cad_norm = [norm(t) for t in cad_texts if str(t).strip()]
    cad_set = set(cad_norm)

    matched = []
    missing = []
    partial = []
    used_cad = set()
    total = 0.0
    for item in expected:
        n = norm(item)
        cands = set([n] + norm_aliases.get(n, []))
        hit = None
        for c in cands:
            if c in cad_set:
                hit = c
                break
        if hit:
            total += 1.0
            matched.append(item)
            for i, ct in enumerate(cad_norm):
                if ct == hit:
                    used_cad.add(i)
            continue
        # 部分匹配：CAD 文本包含期望串（或反之）
        for i, ct in enumerate(cad_norm):
            if i in used_cad:
                continue
            if any(c in ct or ct in c for c in cands):
                hit = ct
                break
        if hit:
            total += 0.5
            partial.append({"expected": item, "got": hit})
            for i, ct in enumerate(cad_norm):
                if ct == hit:
                    used_cad.add(i)
        else:
            missing.append(item)

    recall = total / len(expected) if expected else 0.0
    extras = [cad_texts[i] for i in range(len(cad_texts)) if i not in used_cad and str(cad_texts[i]).strip()]
    precision = len(used_cad) / max(1, len([t for t in cad_texts if str(t).strip()]))
    score = round(100.0 * (0.8 * recall + 0.2 * precision), 1)
    return score, {
        "expected": len(expected), "matched": len(matched), "partial": partial,
        "missing": missing, "extras": extras[:20],
        "recall": round(recall, 3), "precision": round(precision, 3),
        "cad_text_count": len([t for t in cad_texts if str(t).strip()]),
    }


def angle_of(line):
    p1, p2 = line.dxf.start, line.dxf.end
    a = math.degrees(math.atan2(p2.y - p1.y, p2.x - p1.x)) % 180.0
    return a


def score_entity(msp, truth):
    from collections import Counter
    cnt = Counter(e.dxftype() for e in msp)
    exp = truth.get("expected_counts") or {}
    forb = truth.get("forbidden_counts") or {}
    checks = []
    for k, v in exp.items():
        got = cnt.get(k, 0)
        ok = (got == v) if v > 0 else (got == 0)
        checks.append({"item": k, "expect": v, "got": got, "ok": bool(ok)})
    for k, v in forb.items():
        got = cnt.get(k, 0)
        checks.append({"item": "forbid:" + k, "expect": v, "got": got, "ok": got <= v})
    hatch_layer = truth.get("hatch_layer")
    if hatch_layer:
        n = sum(1 for e in msp if e.dxf.hasattr("layer") and e.dxf.layer == hatch_layer)
        mn = int(truth.get("hatch_min_lines", 1))
        checks.append({"item": "layer:" + hatch_layer, "expect": mn, "got": n, "ok": n >= mn})
    if not checks:
        return None, {"skipped": True}
    ok = sum(1 for c in checks if c["ok"])
    return round(100.0 * ok / len(checks), 1), {"checks": checks, "types": dict(cnt)}


def score_structure(msp, doc, truth):
    checks = []
    for lay in (truth.get("layers_required") or []):
        checks.append({"item": "layer:" + lay, "ok": lay in doc.layers})
    hlayer = truth.get("hatch_layer")
    if hlayer:
        want = float(truth.get("hatch_angle_deg", 45.0))
        tol = float(truth.get("hatch_angle_tol", 5.0))
        angles = []
        for e in msp:
            if e.dxf.hasattr("layer") and e.dxf.layer == hlayer and e.dxftype() in ("LINE", "LWPOLYLINE"):
                if e.dxftype() == "LINE":
                    angles.append(angle_of(e))
                else:
                    pts = [(p[0], p[1]) for p in e.get_points("xy")]
                    for i in range(len(pts) - 1):
                        angles.append(math.degrees(math.atan2(pts[i + 1][1] - pts[i][1],
                                                              pts[i + 1][0] - pts[i][0])) % 180.0)
        if angles:
            good = sum(1 for a in angles if min(abs(a - want), 180 - abs(a - want)) <= tol)
            ratio = good / len(angles)
            checks.append({"item": "hatch_angle≈%.0f±%.0f°" % (want, tol), "ratio": round(ratio, 3),
                           "n": len(angles), "ok": ratio >= 0.95})
        else:
            checks.append({"item": "hatch_angle", "ratio": 0.0, "n": 0, "ok": False})
    if not checks:
        return None, {"skipped": True}
    ok = sum(1 for c in checks if c["ok"])
    return round(100.0 * ok / len(checks), 1), {"checks": checks}


def render_dxf_to_mask(dxf_path, w, h):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from ezdxf.addons.drawing import RenderContext, Frontend, config
    from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
    import numpy as np
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    fig = plt.figure(figsize=(w / 100.0, h / 100.0), dpi=100)
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, w)
    ax.set_ylim(0, h)
    ax.axis("off")
    try:
        Frontend(RenderContext(doc), MatplotlibBackend(ax),
                 config=config.Configuration(background_policy=config.BackgroundPolicy.WHITE,
                                             lineweight_scaling=0.6)
                 ).draw_layout(msp, finalize=False)
    except Exception:
        pass
    tmp = dxf_path + ".__render.png"
    fig.savefig(tmp, dpi=100, facecolor="white")
    plt.close(fig)
    from PIL import Image
    arr = np.array(Image.open(tmp).convert("L"))
    try:
        os.remove(tmp)
    except Exception:
        pass
    if arr.shape[0] != h or arr.shape[1] != w:
        arr = np.array(Image.fromarray(arr).resize((w, h)))
    return arr < 160


def ink_mask_source(img_path, w, h):
    import numpy as np
    from PIL import Image
    im = Image.open(img_path).convert("L")
    if im.size != (w, h):
        im = im.resize((w, h))
    a = np.array(im)
    if a.mean() < 128:          # 黑底反相
        a = 255 - a
    return a < 160


def dilate(mask, r):
    import numpy as np
    out = mask.copy()
    for _ in range(r):
        p = np.pad(out, 1, mode="constant")
        out = p[1:-1, 1:-1] | p[:-2, 1:-1] | p[2:, 1:-1] | p[1:-1, :-2] | p[1:-1, 2:]
    return out


def shift_mask(mask, dx, dy):
    import numpy as np
    out = np.zeros_like(mask)
    h, w = mask.shape
    ys0, ys1 = max(0, dy), min(h, h + dy)
    xs0, xs1 = max(0, dx), min(w, w + dx)
    out[ys0:ys1, xs0:xs1] = mask[ys0 - dy:ys1 - dy, xs0 - dx:xs1 - dx]
    return out


def score_render(dxf_path, truth, truth_dir):
    src = truth.get("source_image")
    if not src:
        return None, {"skipped": True}
    src = src if os.path.isabs(src) else os.path.join(truth_dir, src)
    if not os.path.isfile(src):
        return None, {"skipped": True, "reason": "source_image 不存在: " + src}
    from PIL import Image
    im = Image.open(src)
    w, h = im.size
    src_mask = ink_mask_source(src, w, h)
    cad_mask = render_dxf_to_mask(dxf_path, w, h)
    tol = int(truth.get("render_tol_px", 2))
    # 自动平移对齐：消除导出/渲染的 1~2px 偏移，避免把对齐误差算成画图错误
    dx = dy = 0
    if truth.get("render_auto_align", True):
        dx, dy, _ = align_by_search(src_mask, cad_mask, int(truth.get("render_align_px", 6)), tol)
        if dx or dy:
            cad_mask = shift_mask(cad_mask, dx, dy)
    src_cov = float((src_mask & dilate(cad_mask, tol)).sum()) / max(1, src_mask.sum())
    cad_cov = float((cad_mask & dilate(src_mask, tol)).sum()) / max(1, cad_mask.sum())
    f1 = 2 * src_cov * cad_cov / max(1e-9, src_cov + cad_cov)
    return round(100.0 * f1, 1), {
        "source_coverage": round(src_cov, 3), "cad_coverage": round(cad_cov, 3),
        "f1": round(f1, 3), "tol_px": tol, "align_shift_px": [dx, dy],
        "source_ink_px": int(src_mask.sum()), "cad_ink_px": int(cad_mask.sum()),
    }


def align_by_search(src_mask, cad_mask, max_shift=12, tol=2):
    """在 ±max_shift 内互相关搜索最优平移，返回 (dx,dy,best_cov)。"""
    import numpy as np
    best = (-1.0, 0, 0)
    src_d = dilate(src_mask, tol)
    for dy in range(-max_shift, max_shift + 1):
        for dx in range(-max_shift, max_shift + 1):
            sm = shift_mask(src_d, dx, dy)
            cov = float((cad_mask & sm).sum()) / max(1, cad_mask.sum())
            if cov > best[0]:
                best = (cov, dx, dy)
    return best[1], best[2], round(best[0], 3)


def main():
    ap = argparse.ArgumentParser(description="图纸识别/重建质量打分")
    ap.add_argument("--truth", required=True, help="truth JSON 路径")
    ap.add_argument("--dxf", help="待评 CAD（默认取 truth 中的 cad_dxf）")
    ap.add_argument("--json", help="结果另存 JSON")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    truth_path = os.path.abspath(args.truth)
    truth_dir = os.path.dirname(truth_path)
    truth = json.load(open(truth_path, encoding="utf-8"))
    dxf = args.dxf or truth.get("cad_dxf")
    if not dxf:
        raise ValueError("未指定 CAD：请给 --dxf 或在 truth 里写 cad_dxf")
    dxf = dxf if os.path.isabs(dxf) else os.path.join(truth_dir, dxf)
    if not os.path.isfile(dxf):
        raise IOError("找不到 CAD: %s" % dxf)

    doc = ezdxf.readfile(dxf)
    msp = doc.modelspace()
    texts = read_texts(msp)

    s_text, d_text = score_text(truth.get("expected_texts"), truth.get("text_aliases"), texts)
    s_ent, d_ent = score_entity(msp, truth)
    s_str, d_str = score_structure(msp, doc, truth)
    s_ren, d_ren = score_render(dxf, truth, truth_dir)

    parts = [(s_text, 0.35), (s_ent, 0.20), (s_str, 0.15), (s_ren, 0.30)]
    total = 0.0
    wsum = 0.0
    for s, w in parts:
        if s is not None:
            total += s * w
            wsum += w
    overall = round(total / wsum, 1) if wsum else 0.0

    report = {
        "status": "ok",
        "truth": truth.get("name", os.path.basename(truth_path)),
        "dxf": dxf,
        "scores": {"text": s_text, "entity": s_ent, "structure": s_str, "render": s_ren,
                   "overall": overall},
        "details": {"text": d_text, "entity": d_ent, "structure": d_str, "render": d_ren},
    }
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
    if not args.quiet:
        eprint("overall=%.1f  text=%s entity=%s structure=%s render=%s" %
               (overall, s_text, s_ent, s_str, s_ren))
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=1) + "\n")
    sys.exit(0)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.stdout.write(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False) + "\n")
        sys.exit(1)
