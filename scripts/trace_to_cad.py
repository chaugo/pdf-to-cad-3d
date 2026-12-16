#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""trace_to_cad.py — 位图 → DXF/DWG 矢量化。

策略：
  1. 灰度二值化 → 轮廓提取（RETR_CCOMP 保留层级）；
  2. 轮廓圆度判定：近圆输出真 CIRCLE，近椭圆输出 ELLIPSE，其余 LWPOLYLINE；
  3. 彩色图按 KMeans 聚类分层，每层独立矢量化；
  4. 虚线：轮廓包围盒细长且断成多段时标 DASHED；
  5. DXF R2010，坐标 mm（Y 向上翻转），可自动转 DWG。

用法:
    python scripts/trace_to_cad.py <图.png> -o out/part --dwg
    python scripts/trace_to_cad.py <图.png> -o out/part --layers single --scale 0.24

输出: JSON 到 stdout
"""
import argparse
import json
import math
import os
import sys

import cv2
import numpy as np


# ---------------------------------------------------------------- 几何判定

def contour_metrics(cnt):
    """返回 (area, perimeter, circularity, rect, ellipse_fit_err)。"""
    area = cv2.contourArea(cnt)
    peri = cv2.arcLength(cnt, True)
    circ = 0.0 if peri <= 0 else 4.0 * math.pi * area / (peri * peri)
    rect = cv2.minAreaRect(cnt)
    ell_err = None
    if len(cnt) >= 5 and area > 0:
        try:
            e = cv2.fitEllipse(cnt)
            (cx, cy), (MA, ma), ang = e
            if MA > 1 and ma > 1:
                ea = math.pi * MA * ma / 4.0
                ell_err = abs(ea - area) / area
        except Exception:
            ell_err = None
    return area, peri, circ, rect, ell_err


def polygon_of(cnt, simplify):
    """轮廓点集，按容差简化。"""
    eps = max(0.5, float(simplify))
    ap = cv2.approxPolyDP(cnt, eps, True)
    return ap.reshape(-1, 2)


def is_dashed(rect, n_points):
    """细长 + 点少 → 疑似虚线段。"""
    (cx, cy), (w, h), ang = rect
    if w <= 0 or h <= 0:
        return False
    long_side, short_side = max(w, h), min(w, h)
    if long_side <= 0:
        return False
    return (short_side / long_side) < 0.18 and long_side > 20 and n_points <= 4


# ---------------------------------------------------------------- 主流程

def trace_layer(mask, msp, cfg, yflip_h):
    """对单层二值掩膜矢量化，返回统计。"""
    import ezdxf
    stats = {"lwpolyline": 0, "circle": 0, "ellipse": 0, "arc": 0}
    simplify = cfg["simplify"]
    min_area = cfg["min_area"]

    # 线宽会带来「同一条线描两遍」（内外各一条边界），先细化成单像素骨架，
    # 每个图形只剩一条中心线，从根上消除重复实体。
    if cfg.get("thin", True):
        try:
            mask = cv2.ximgproc.thinning(mask)
        except Exception:
            # 没有 contrib 时退化为腐蚀到接近单像素
            k = cv2.getStructuringElement(cv2.MORPH_CROSS, (3, 3))
            for _ in range(3):
                er = cv2.erode(mask, k)
                if er.sum() < mask.sum() * 0.55:
                    break
                mask = er
    contours, hierarchy = cv2.findContours(mask, cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    contours = list(contours)
    for i, cnt in enumerate(contours):
        area, peri, circ, rect, ell_err = contour_metrics(cnt)
        if area < min_area:
            continue
        (cx, cy), (w, h), ang = rect
        fill = area / max(w * h, 1e-9)
        squareness = min(w, h) / max(w, h) if max(w, h) > 0 else 0
        # 周长吻合度：真实圆/椭圆的轮廓周长应接近理论周长。
        # 十字中心线穿过的形状会被 minAreaRect 撑大，周长明显超出 → 判为幻影。
        a_ax, b_ax = w / 2.0, h / 2.0
        # Ramanujan 近似椭圆周长
        hh = ((a_ax - b_ax) / (a_ax + b_ax + 1e-9)) ** 2
        perim_theory = math.pi * (a_ax + b_ax) * (1 + 3 * hh / (10 + math.sqrt(4 - 3 * hh)))
        perim_ratio = peri / max(perim_theory, 1e-9)

        # 圆判据：包围盒接近正方 + 填充率接近 π/4 + 周长吻合
        if (squareness >= 0.86 and 0.58 <= fill <= 0.92 and len(cnt) >= 12
                and max(w, h) >= 10 and 0.75 <= perim_ratio <= 1.35):
            r = (w + h) / 4.0
            msp.add_circle(center=(cx * cfg["scale"], (yflip_h - cy) * cfg["scale"]),
                           radius=r * cfg["scale"],
                           dxfattribs={"layer": cfg["layer"]})
            stats["circle"] += 1
            continue
        # 椭圆：包围盒明显非正方 + 拟合误差小 + 填充率接近椭圆 + 周长吻合
        if (ell_err is not None and ell_err < 0.10 and squareness < 0.86
                and 0.55 <= fill <= 0.92 and len(cnt) >= 20
                and 0.75 <= perim_ratio <= 1.35):
            try:
                (ecx, ecy), (MA, ma), eang = cv2.fitEllipse(cnt)
                if MA > 1 and ma > 1 and abs(MA - ma) / max(MA, ma) > 0.10:
                    major, minor = max(MA, ma) / 2.0, min(MA, ma) / 2.0
                    rot = -eang if MA >= ma else -(eang + 90)
                    msp.add_ellipse(
                        center=(ecx * cfg["scale"], (yflip_h - ecy) * cfg["scale"]),
                        major_axis=(major * cfg["scale"] * math.cos(math.radians(rot)),
                                    major * cfg["scale"] * math.sin(math.radians(rot))),
                        ratio=minor / major,
                        dxfattribs={"layer": cfg["layer"]})
                    stats["ellipse"] += 1
                    continue
            except Exception:
                pass

        pts = polygon_of(cnt, simplify)
        if len(pts) < 2:
            continue
        attribs = {"layer": cfg["layer"]}
        if is_dashed(rect, len(pts)):
            attribs["linetype"] = "DASHED"
        xy = [(float(p[0]) * cfg["scale"], (yflip_h - float(p[1])) * cfg["scale"]) for p in pts]
        msp.add_lwpolyline(xy, close=True, dxfattribs=attribs)
        stats["lwpolyline"] += 1
    # 线宽会带来「同一条线描两遍」（内外两条边界，半径差约 10~20%）。
    # 同心且半径相近的圆只保留最外一个：保留外边界更贴合零件真实轮廓。
    if cfg.get("dedupe", True):
        circles = [(e, e.dxf.center, e.dxf.radius) for e in list(msp) if e.dxftype() == "CIRCLE"]
        removed = 0
        circles.sort(key=lambda t: -t[2])
        kept = []
        for e, c, r in circles:
            dup = False
            for _e2, c2, r2 in kept:
                d = ((c.x - c2.x) ** 2 + (c.y - c2.y) ** 2) ** 0.5
                if d < 0.06 * max(r2, 1e-9) and abs(r - r2) < 0.22 * max(r2, 1e-9):
                    dup = True
                    break
            if dup:
                msp.delete_entity(e)
                removed += 1
            else:
                kept.append((e, c, r))
        stats["dedup_circle"] = removed

    # 小尺寸椭圆多为数字字形（0/6/8/9），不是真椭圆零件特征，降级为多段线更实在
    if cfg.get("drop_tiny_ellipse", True):
        small = 0
        for e in list(msp):
            if e.dxftype() != "ELLIPSE":
                continue
            mv = e.dxf.major_axis
            a = (mv.x ** 2 + mv.y ** 2) ** 0.5
            if a * cfg["scale"] < cfg.get("tiny_ellipse_mm", 15.0):
                msp.delete_entity(e)
                small += 1
        stats["dropped_tiny_ellipse"] = small
    return stats


def color_layers(img_bgr, n_colors):
    """KMeans 颜色聚类，返回 [(layer_name, mask, color_aci)]。"""
    h, w = img_bgr.shape[:2]
    small = cv2.resize(img_bgr, (min(w, 400), int(min(w, 400) * h / max(w, 1))))
    flat = small.reshape(-1, 3).astype(np.float32)
    uniq = np.unique(flat, axis=0)
    k = int(min(n_colors, max(1, len(uniq))))
    if k <= 1:
        return []
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 1.0)
    _, labels, centers = cv2.kmeans(flat, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    counts = np.bincount(labels.flatten(), minlength=k)
    order = np.argsort(-counts)

    big = img_bgr.reshape(-1, 3).astype(np.float32)
    out = []
    aci_cycle = [1, 2, 3, 4, 5, 6, 30, 40, 50]
    idx = 0
    for ci in order:
        c = centers[ci]
        # 跳过接近纯白（背景）
        if float(np.mean(c)) > 240:
            continue
        dist = np.linalg.norm(big - c, axis=1)
        m = (dist < 60).reshape(h, w).astype(np.uint8) * 255
        if m.sum() < 500:
            continue
        name = "L%02d" % idx
        out.append((name, m, aci_cycle[idx % len(aci_cycle)]))
        idx += 1
    return out


def to_dwg(dxf_path, dwg_path, timeout=180):
    """DXF → DWG：优先 ODA，其次 LibreDWG。返回 (state, detail)。"""
    import shutil
    import subprocess
    import tempfile

    oda = shutil.which("ODAFileConverter.exe") or shutil.which("ODAFileConverter")
    if not oda:
        # 注册表兜底（D 盘自定义安装常见）
        try:
            import winreg
            for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
                for sub in (r"SOFTWARE\ODA\ODAFileConverter",
                            r"SOFTWARE\WOW6432Node\ODA\ODAFileConverter"):
                    try:
                        with winreg.OpenKey(hive, sub) as k:
                            val, _ = winreg.QueryValueEx(k, "InstallPath")
                            p = os.path.join(val, "ODAFileConverter.exe")
                            if os.path.isfile(p):
                                oda = p
                                raise StopIteration
                    except OSError:
                        continue
        except StopIteration:
            pass
        except Exception:
            pass

    if oda:
        wd = tempfile.mkdtemp(prefix="p2c_dwg_")
        try:
            ind = os.path.join(wd, "in"); outd = os.path.join(wd, "out")
            os.makedirs(ind); os.makedirs(outd)
            shutil.copyfile(dxf_path, os.path.join(ind, "src.dxf"))
            subprocess.run([oda, ind, outd, "ACAD2010", "DWG", "0", "1", "*.dxf"],
                           timeout=timeout, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            got = os.path.join(outd, "src.dwg")
            if os.path.isfile(got):
                shutil.move(got, dwg_path)
                return "ok", dwg_path
            return "no_output", "转换器未产出 DWG"
        except Exception as e:
            return "failed", str(e)
        finally:
            shutil.rmtree(wd, ignore_errors=True)

    lw = shutil.which("dwgwrite.exe") or shutil.which("dwgwrite")
    if lw:
        try:
            subprocess.run([lw, "-o", dwg_path, dxf_path], timeout=timeout, check=True,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            if os.path.isfile(dwg_path):
                return "ok", dwg_path
        except Exception as e:
            return "failed", str(e)

    return "no_converter", "未安装 DWG 转换器（ODA File Converter 或 LibreDWG）"


def main():
    ap = argparse.ArgumentParser(description="位图 → DXF/DWG")
    ap.add_argument("input", help="图片路径")
    ap.add_argument("-o", "--output", required=True, help="输出基名（不含扩展名）")
    ap.add_argument("--scale", type=float, default=1.0, help="1 像素对应毫米数，默认 1.0")
    ap.add_argument("--simplify", type=float, default=1.2, help="轮廓简化容差（像素）")
    ap.add_argument("--min-area", type=float, default=12.0, help="忽略小于该面积的轮廓")
    ap.add_argument("--layers", choices=["color", "single"], default="color")
    ap.add_argument("--colors", type=int, default=6, help="颜色聚类数")
    ap.add_argument("--dwg", action="store_true", help="尝试输出 DWG")
    ap.add_argument("--preview", action="store_true", help="输出白底预览 PNG")
    ap.add_argument("--quiet", "-q", action="store_true")
    args = ap.parse_args()

    import ezdxf

    img = cv2.imdecode(np.fromfile(args.input, dtype=np.uint8), cv2.IMREAD_COLOR)
    if img is None:
        sys.stdout.write(json.dumps({"status": "error", "error": "无法读取图片"},
                                    ensure_ascii=False) + "\n")
        sys.exit(1)
    h, w = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)

    doc = ezdxf.new("R2010", setup=True)
    msp = doc.modelspace()
    if "DASHED" not in doc.linetypes:
        try:
            doc.linetypes.add("DASHED", pattern=[0.6, 6.0, -4.0])
        except Exception:
            pass

    cfg = {"simplify": args.simplify, "min_area": args.min_area,
           "scale": args.scale, "layer": "0"}
    total = {"lwpolyline": 0, "circle": 0, "ellipse": 0, "arc": 0}
    layers_out = []

    if args.layers == "color":
        groups = color_layers(img, args.colors)
    else:
        groups = []

    if groups:
        # 先剔除没有有效前景的层（KMeans 在纯黑白图上会分出空簇）
        groups = [(n, m, a) for n, m, a in groups if int((m > 0).sum()) >= 200]
        # 只剩一层时不必分色，统一放 0 层，避免出现无意义的 L00
        if len(groups) == 1:
            groups = [("0", groups[0][1], 7)]
        elif not groups:
            groups = []

    if groups:
        for name, mask, aci in groups:
            if name != "0":
                doc.layers.add(name, color=aci)
            cfg["layer"] = name
            st = trace_layer(mask, msp, cfg, h)
            for k in total:
                total[k] += st[k]
            layers_out.append({"layer": name, "color": aci,
                               "entities": st["lwpolyline"] + st["circle"] + st["ellipse"]})
    else:
        # 单层：暗像素即前景
        mask = ((gray < 160).astype(np.uint8)) * 255
        if np.mean(gray) < 127:
            mask = ((gray > 160).astype(np.uint8)) * 255
        st = trace_layer(mask, msp, cfg, h)
        for k in total:
            total[k] += st[k]
        layers_out.append({"layer": "0", "color": 7, "entities": sum(st.values())})

    base = os.path.abspath(args.output)
    os.makedirs(os.path.dirname(base) or ".", exist_ok=True)
    dxf_path = base + ".dxf"
    doc.saveas(dxf_path)

    result = {
        "status": "ok" if len(msp) else "warning",
        "input": os.path.abspath(args.input),
        "dxf": dxf_path,
        "entities": len(msp),
        "by_type": total,
        "layers": layers_out,
        "scale_mm_per_px": args.scale,
        "image_size": [int(w), int(h)],
    }

    if args.dwg:
        dwg_path = base + ".dwg"
        state, detail = to_dwg(dxf_path, dwg_path)
        result.update({"dwg": dwg_path if state == "ok" else None,
                       "dwg_state": state, "dwg_detail": detail})
    if args.preview:
        try:
            import matplotlib
            matplotlib.use("Agg")
            import matplotlib.pyplot as plt
            from ezdxf.addons.drawing import RenderContext, Frontend, config
            from ezdxf.addons.drawing.matplotlib import MatplotlibBackend
            fig, ax = plt.subplots(figsize=(14, 9))
            Frontend(RenderContext(doc), MatplotlibBackend(ax),
                     config=config.Configuration(background_policy=config.BackgroundPolicy.WHITE)
                     ).draw_layout(msp, finalize=True)
            pp = base + "_preview.png"
            fig.savefig(pp, dpi=110, facecolor="white", bbox_inches="tight")
            plt.close(fig)
            result["preview"] = pp
        except Exception as e:
            result["preview_error"] = str(e)

    sys.stdout.write(json.dumps(result, ensure_ascii=False, indent=1) + "\n")
    if not args.quiet:
        sys.stderr.write("[trace] %s | 实体 %d（圆 %d / 椭圆 %d / 多段线 %d）| 层 %d\n"
                         % (result["status"], len(msp), total["circle"], total["ellipse"],
                            total["lwpolyline"], len(layers_out)))
    sys.exit(0 if len(msp) else 2)


if __name__ == "__main__":
    main()
