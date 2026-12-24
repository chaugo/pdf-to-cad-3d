#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dxf_items.py — 从可编辑 DXF 抽取检验项清单（结构化、可回查）。

输入：DXF（可编辑版，TEXT/MTEXT）
输出：items.json —— 每条含 id / raw / kind / nominal / upper / lower / prefix /
      coords / layer / pending / bbox

原则：
- 只读 DXF，不改原文件；不猜、不补。
- 解析不出来的（配合代号、可疑小数点、非尺寸文字）保留 raw 并标 pending=true。
- 尺寸类才进检验表；技术要求、标题栏字段单独归类。

用法：
  python scripts/dxf_items.py <editable.dxf> -o items.json [--only-dimensions]
"""
import argparse
import json
import os
import re
import sys

import ezdxf

# 尺寸标注形态：可选 Ø/R，数值，可选 ±a，可选 (+a/-b) 或 +a/b 或 单边 +a，可选配合代号
NUM = r"\d+(?:\.\d+)?"
DIM_RE = re.compile(
    r"^(?P<prefix>[Ø⌀ΦφRr])?\s*(?P<nom>" + NUM + r")\s*"
    r"(?:"
    r"(?:±|\+/-)\s*(?P<pm>" + NUM + r")"
    r"|"
    r"\(?\s*(?P<up>[+-]?\d+(?:\.\d+)?)\s*/\s*(?P<lo>[+-]?\d+(?:\.\d+)?)\s*\)?"
    r"|"
    r"(?P<uponly>[+-]\s*\d+(?:\.\d+)?)"
    r")?"
    r"(?P<tail>[A-Za-z]{1,2}\d{0,2})?$"
)
# 孔数/件数记法：4-Ø10 / 4×Ø10 / 4xØ10 / 2-M8（数量-直径/螺纹）
# 孔数/件数记法：4-Ø10 / 4×Ø10 / 2-M8（数量与分隔符紧邻，分隔符后必须跟 Ø 或 M，
# 避免把 33-0.5、5 -0.030 这类“基本尺寸+偏差”误判为孔数）
HOLE_RE = re.compile(
    r"^(?P<qty>\d{1,3})(?P<sep>[-×xX])(?P<prefix>[Ø⌀ΦφM])\s*(?P<nom>\d+(?:\.\d+)?)(?P<tail>.*)$"
)
# 形位公差框：符号 + 公差值 + 基准（A/B/C…），分隔符可为空格或竖线
GDT_SYMBOLS = "⌖◎⊥∥○⌭⌒⌓⌔⌯⌰⏥⏤△□▱⬠⬡↗⇗⇄"
GDT_RE = re.compile(
    r"^(?P<sym>[" + GDT_SYMBOLS + r"])\s*(?P<val>[Ø⌀ΦφRr]?\d+(?:\.\d+)?)?\s*(?P<rest>[A-Za-z|/\s\-]*)$"
)
# 常见非尺寸文字前缀
TECH_HINTS = ("技术要求", "未注", "倒角", "圆角", "硬度", "HRC", "HBW", "热处理",
              "发蓝", "喷丸", "GB", "GB／", "GB/T", "旋向", "展开长度", "制造技术")
TITLE_HINTS = ("设计", "制图", "审核", "批准", "工艺", "标准化", "阶段标记", "质量",
               "比例", "共张", "标记处数", "签名", "日期", "图号", "材料", "合肥工业大学")
ROUGH_RE = re.compile(r"^Ra\s*\d", re.I)

# 置信度阈值：低于此值自动 pending（来源文章实测 99% 仍把 4-Ø10 读成 4-010）
CONF_THRESHOLD = 0.9


def classify(raw):
    t = raw.strip()
    if not t:
        return "empty", None
    if ROUGH_RE.match(t):
        return "roughness", None
    # 形位公差框：符号开头 + 数值
    if GDT_RE.match(t) and re.search(r"\d", t):
        return "gdt", {"gdt": parse_gdt(t)}
    # 编号条款（1. xxx）：仅当“数字. + 中文开头”才算条款，避免把 15.7 / 35.7±0.1 当条款
    if re.match(r"^\d+[.、]\s*[\u4e00-\u9fff]", t):
        return "technical", None
    # 孔数记法 4-Ø10 / 4×Ø10 / 2-M8，但排除 45~50HRC / F2=427N 这类
    hm = HOLE_RE.match(t)
    if hm and not re.search(r"HRC|HRB|HBW|N$|kg|mm$", t):
        return "dimension", {"hole": True, "qty": int(hm.group("qty"))}
    if any(h in t for h in TECH_HINTS):
        return "technical", None
    if any(h in t for h in TITLE_HINTS):
        return "title", None
    # 图号（LJT02.01 / ZPT01）与材料牌号
    if re.match(r"^[A-Za-z]{2,6}\d{1,3}(?:[.\-]\d{1,3})?$", t) and not re.match(r"^[Rr]\d", t):
        return "title", None
    if re.match(r"^(HT\d+|QT\d+|Q\d{3}[A-Z]?|45|40Cr|50CrVA|20CrMnTi|65Mn|GCr15)$", t):
        return "title", None
    # 尺寸：先处理尾点缺位（Ø4. / 10.）——按 pending 尺寸保留
    if t.endswith(".") or t.endswith("。") or t.endswith("，"):
        head = t[:-1]
        if re.match(r"^[Ø⌀ΦφRr]?\s*\d+(?:\.\d+)?$", head):
            return "dimension", {"pending": True, "pending_reason": "数字末尾缺位或带标点，需人工核对"}
    # 参考尺寸（34）：括号内纯数字，按 GB 为参考尺寸，不进检验表但保留
    ref = re.match(r"^\(\s*([Ø⌀ΦφRr]?\s*\d+(?:\.\d+)?)\s*\)$", t)
    if ref:
        inner = ref.group(1).replace(" ", "")
        return "dimension_ref", {"prefix": "", "nominal": float(re.sub(r"[^\d.]", "", inner))}
    m = DIM_RE.match(t)
    if m:
        prefix = (m.group("prefix") or "").upper()
        nom = float(m.group("nom"))
        return "dimension", {"prefix": prefix, "nominal": nom}
    # 含数字但形态不完整（如 45~50HRC、697N、F2=427N）
    if re.search(r"\d", t):
        return "other", {"pending": True, "pending_reason": "含数字但非标准尺寸形态"}
    return "other", None


def parse_gdt(raw):
    """解析形位公差框：symbol / value / datums（保持原顺序，不换算、不判定）。"""
    t = raw.strip()
    out = {"gdt_type": "", "gdt_value": None, "gdt_datums": [], "pending": False,
           "pending_reason": ""}
    m = GDT_RE.match(t)
    if not m:
        out["pending"] = True
        out["pending_reason"] = "形位公差形态解析失败"
        return out
    out["gdt_type"] = m.group("sym")
    val = m.group("val")
    if val:
        try:
            out["gdt_value"] = float(re.sub(r"[^\d.]", "", val))
        except Exception:
            out["gdt_value"] = None
    rest = (m.group("rest") or "").replace("|", " ").replace("/", " ")
    datums = [x.upper() for x in re.findall(r"[A-Za-z]+", rest)]
    out["gdt_datums"] = datums
    if out["gdt_value"] is None:
        out["pending"] = True
        out["pending_reason"] = "形位公差缺公差值"
    return out


def parse_dim(raw):
    t = raw.strip()
    out = {"prefix": "", "nominal": None, "upper": None, "lower": None,
           "tolerance_class": None, "qty": None, "pending": False, "pending_reason": ""}
    # 孔数记法：4-Ø10 / 4×Ø10 / 2-M8 → qty + prefix + nominal
    hm = HOLE_RE.match(t)
    if hm and not re.search(r"HRC|HRB|HBW|N$|kg|mm$", t):
        out["qty"] = int(hm.group("qty"))
        out["prefix"] = (hm.group("prefix") or "").upper()
        out["nominal"] = float(hm.group("nom"))
        tail = (hm.group("tail") or "").strip()
        if tail:
            # 孔后带深度/公差（如 4-Ø10H7、4-M8-6H）→ 保留待确认
            out["pending"] = True
            out["pending_reason"] = "孔/螺纹后带后缀（%s），需人工确认" % tail
        return out
    # 尾点缺位：Ø4. / 10. 取前半数值，标 pending
    if t.endswith(".") or t.endswith("。") or t.endswith("，"):
        head = t[:-1].strip()
        m2 = re.match(r"^([Ø⌀ΦφRr])?\s*(\d+(?:\.\d+)?)$", head)
        if m2:
            out["prefix"] = (m2.group(1) or "").upper()
            out["nominal"] = float(m2.group(2))
            out["pending"] = True
            out["pending_reason"] = "数字末尾缺位或带标点，需人工核对"
            return out
    m = DIM_RE.match(t)
    if not m:
        out["pending"] = True
        out["pending_reason"] = "尺寸形态解析失败"
        return out
    out["prefix"] = (m.group("prefix") or "").upper()
    out["nominal"] = float(m.group("nom"))
    if m.group("pm"):
        v = float(m.group("pm"))
        out["upper"] = v
        out["lower"] = -v
    elif m.group("up") is not None:
        out["upper"] = float(m.group("up"))
        out["lower"] = float(m.group("lo"))
    elif m.group("uponly") is not None:
        # 单边公差：+0.1 → +0.1/0；-0.5 → 0/-0.5（另一侧为 0）
        v = float(m.group("uponly"))
        if v >= 0:
            out["upper"] = v
            out["lower"] = 0.0
        else:
            out["upper"] = 0.0
            out["lower"] = v
    elif m.group("tail"):
        out["tolerance_class"] = m.group("tail")
        out["pending"] = True
        out["pending_reason"] = "配合代号（%s）未查表，需人工确认上下偏差" % m.group("tail")
    return out


def collect(dxf_path, scores=None):
    doc = ezdxf.readfile(dxf_path)
    msp = doc.modelspace()
    items = []
    for e in msp.query("TEXT MTEXT"):
        try:
            raw = e.dxf.text if e.dxftype() == "TEXT" else e.text
        except Exception:
            continue
        raw = str(raw).replace("\n", " ").strip()
        if not raw:
            continue
        kind, info = classify(raw)
        if kind == "empty":
            continue
        try:
            p = e.dxf.insert
            x, y = float(p.x), float(p.y)
            h = float(e.dxf.get("height", 0) or 0)
            rot = float(e.dxf.get("rotation", 0) or 0)
        except Exception:
            x = y = h = rot = 0.0
        item = {
            "id": "T%03d" % (len(items) + 1),
            "raw": raw,
            "kind": kind,
            "layer": e.dxf.get("layer", "0"),
            "coords": {"x": round(x, 2), "y": round(y, 2)},
            "height": round(h, 2),
            "rotation": round(rot, 1),
            "score": None,
            "pending": False,
            "pending_reason": "",
        }
        if scores and raw in scores:
            item["score"] = round(float(scores[raw]), 4)
        if kind == "dimension":
            d = parse_dim(raw)
            item.update(d)
            if info and info.get("pending"):
                item["pending"] = True
                item["pending_reason"] = info.get("pending_reason", "")
            if info and info.get("qty"):
                item["qty"] = info.get("qty")
        elif kind == "gdt":
            g = parse_gdt(raw)
            item.update({"prefix": "", "nominal": None, "upper": None, "lower": None,
                         "tolerance_class": None, "qty": None})
            item["gdt_type"] = g["gdt_type"]
            item["gdt_value"] = g["gdt_value"]
            item["gdt_datums"] = g["gdt_datums"]
            if g.get("pending"):
                item["pending"] = True
                item["pending_reason"] = g.get("pending_reason", "")
        elif kind == "dimension_ref":
            item["prefix"] = ""
            item["nominal"] = info.get("nominal") if info else None
            item["upper"] = None
            item["lower"] = None
            item["tolerance_class"] = None
        else:
            item["prefix"] = ""
            item["nominal"] = None
            item["upper"] = None
            item["lower"] = None
            item["tolerance_class"] = None
            item["qty"] = None
            if info and info.get("pending"):
                item["pending"] = True
                item["pending_reason"] = info.get("pending_reason", "")
        if item.get("score") is not None and item["score"] < CONF_THRESHOLD and not item["pending"]:
            item["pending"] = True
            item["pending_reason"] = "OCR 置信度 %.2f < %.2f，需人工核对" % (item["score"], CONF_THRESHOLD)
        items.append(item)
    return doc, items


def main():
    ap = argparse.ArgumentParser(description="从 DXF 抽取检验项清单")
    ap.add_argument("dxf", help="可编辑 DXF 路径")
    ap.add_argument("-o", "--output", help="输出 items.json（缺省打印 stdout）")
    ap.add_argument("--only-dimensions", action="store_true", help="只输出尺寸类检验项")
    ap.add_argument("--scores", help="traced_to_editable result.json（取 text_scores 写置信度）")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(args.dxf):
        print(json.dumps({"status": "error", "error": "DXF 不存在: " + args.dxf}, ensure_ascii=False))
        sys.exit(1)
    scores = None
    if args.scores and os.path.isfile(args.scores):
        scores = json.load(open(args.scores, encoding="utf-8")).get("text_scores")
    doc, items = collect(args.dxf, scores=scores)
    dims = [i for i in items if i["kind"] == "dimension"]
    gdts = [i for i in items if i["kind"] == "gdt"]
    pending = [i for i in items if i["pending"]]
    result = {
        "status": "ok",
        "dxf": os.path.abspath(args.dxf),
        "count": len(items),
        "dimensions": len(dims),
        "gdt": len(gdts),
        "pending": len(pending),
        "items": dims if args.only_dimensions else items,
    }
    if args.output:
        os.makedirs(os.path.dirname(os.path.abspath(args.output)), exist_ok=True)
        with open(args.output, "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        if not args.quiet:
            print(json.dumps({k: result[k] for k in ("status", "count", "dimensions", "pending", "dxf")},
                             ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
