#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""make_inspection_sheet.py — 由 items.json 生成检验表（Excel）。

输入：items.json（dxf_items.py 产出）+ 可选 balloon_map.json（balloon_mark.py 产出）
输出：<out>.xlsx

列：序号 / 气泡号 / 项目ID / 图纸标注 / 名义尺寸 / 上偏差 / 下偏差 /
    公差带 / 类别 / 检验方法 / 量具 / 实测值 / 判定 / 备注

边界（必须保留）：
- 只收 kind=dimension 且 pending=false 的项；pending 项单列「待确认项」页，不进检验表。
- 「检验方法 / 量具」只给规则候选或留空，需工艺确认；「实测值 / 判定」永远留空——
  不自动判定、不代签审。
- 复杂形位公差、粗糙度、螺纹、基准体系只记录不换算，列入「其他记录」页。

用法：
  python scripts/make_inspection_sheet.py --items items.json --map map.json -o 检验表.xlsx
"""
import argparse
import json
import os
import sys

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

THIN = Side(style="thin", color="999999")
BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
WARN_FILL = PatternFill("solid", fgColor="FFF2CC")


def fmt_num(v):
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        return int(v)
    return v


def tol_band(up, lo):
    if up is None and lo is None:
        return "未注公差（按 GB/T 1804）"
    u = up if up is not None else 0.0
    l = lo if lo is not None else 0.0
    return "%+.3g / %+.3g" % (u, l)


def suggest_method(kind, prefix):
    """只给规则候选，不替代工艺判断。"""
    if prefix == "Ø" or prefix == "R":
        return "卡尺/千分尺（候选）"
    return "卡尺（候选）"


def main():
    ap = argparse.ArgumentParser(description="由 items.json 生成检验表 xlsx")
    ap.add_argument("--items", required=True, help="items.json")
    ap.add_argument("--map", dest="mapfile", help="balloon_map.json（可选）")
    ap.add_argument("-o", "--output", required=True, help="输出 xlsx 路径")
    ap.add_argument("--title", default="", help="表头标题（可选，如 LJT02.01 圆柱螺旋压缩弹簧）")
    ap.add_argument("--rows-per-sheet", type=int, default=0,
                    help="每张检验表最多行数，超出自动分页（如 19）；0=不分页")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(args.items):
        print(json.dumps({"status": "error", "error": "items 不存在: " + args.items}, ensure_ascii=False))
        sys.exit(1)
    data = json.load(open(args.items, encoding="utf-8"))
    items = data.get("items", [])
    bmap = {}
    if args.mapfile and os.path.isfile(args.mapfile):
        md = json.load(open(args.mapfile, encoding="utf-8"))
        for m in md.get("mapping", []):
            bmap[m["item_id"]] = m["balloon"]

    dims = [i for i in items if i["kind"] == "dimension"]
    gdts = [i for i in items if i["kind"] == "gdt"]
    valid = [i for i in dims if not i.get("pending")]
    pending = [i for i in dims if i.get("pending")]
    others = [i for i in items if i["kind"] not in ("dimension", "dimension_ref", "gdt")]

    wb = Workbook()
    headers = ["序号", "气泡号", "项目ID", "图纸标注", "名义尺寸", "上偏差", "下偏差",
               "公差带", "类别", "检验方法", "量具", "实测值", "判定", "备注"]
    widths = [6, 8, 8, 20, 10, 8, 8, 18, 12, 18, 10, 10, 8, 14]

    def fill_sheet(ws, rows, sheet_idx, total_sheets):
        title_txt = args.title or os.path.basename(args.items)
        if total_sheets > 1:
            ws.append([title_txt + " — 检验表（第 %d/%d 张）" % (sheet_idx, total_sheets)])
            ws.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
            ws.cell(row=1, column=1).font = Font(bold=True, size=12)
            ws.cell(row=1, column=1).alignment = Alignment(horizontal="left", vertical="center")
        ws.append(headers)
        hdr = ws.max_row
        for c in range(1, len(headers) + 1):
            cell = ws.cell(row=hdr, column=c)
            cell.font = Font(bold=True)
            cell.fill = HEAD_FILL
            cell.border = BORDER
            cell.alignment = Alignment(horizontal="center", vertical="center")
        for idx, it in rows:
            row = [
                idx,
                bmap.get(it["id"], ""),
                it["id"],
                it["raw"],
                fmt_num(it.get("nominal")),
                it.get("upper") if it.get("upper") is not None else "",
                it.get("lower") if it.get("lower") is not None else "",
                tol_band(it.get("upper"), it.get("lower")),
                ("尺寸" + ("（" + (it.get("prefix") or "") + "）" if it.get("prefix") else ""))
                + (" ×%d" % it["qty"] if it.get("qty") else ""),
                suggest_method(it["kind"], it.get("prefix") or ""),
                "",
                "",   # 实测值：留空
                "",   # 判定：永远留空
                ("配合代号 " + it["tolerance_class"]) if it.get("tolerance_class") else
                ("数量 %d" % it["qty"] if it.get("qty") else ""),
            ]
            ws.append(row)
            for c in range(1, len(headers) + 1):
                cell = ws.cell(row=ws.max_row, column=c)
                cell.border = BORDER
                cell.alignment = Alignment(horizontal="center" if c in (1, 2, 3, 6, 7, 12, 13) else "left",
                                           vertical="center", wrap_text=True)
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[chr(64 + i)].width = w
        ws.freeze_panes = "A%d" % (hdr + 1)

    n_per = args.rows_per_sheet if args.rows_per_sheet and args.rows_per_sheet > 0 else max(1, len(valid))
    pages = [list(enumerate(valid[i:i + n_per], i + 1)) for i in range(0, len(valid), n_per)] or [[]]
    total_pages = len(pages)
    for pi, chunk in enumerate(pages, 1):
        ws = wb.active if pi == 1 else wb.create_sheet()
        ws.title = ("检验表" if total_pages == 1 else "检验表%d" % pi)
        fill_sheet(ws, chunk, pi, total_pages)

    # 待确认项页
    ws2 = wb.create_sheet("待确认项")
    ws2.append(["项目ID", "图纸标注", "原因", "处理建议"])
    for c in range(1, 5):
        cell = ws2.cell(row=1, column=c)
        cell.font = Font(bold=True)
        cell.fill = WARN_FILL
        cell.border = BORDER
    for it in pending:
        ws2.append([it["id"], it["raw"], it.get("pending_reason", ""),
                    "人工核对后重跑 dxf_items.py 再生成检验表"])
    for row in ws2.iter_rows(min_row=2, max_row=ws2.max_row, max_col=4):
        for cell in row:
            cell.border = BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws2.column_dimensions["A"].width = 10
    ws2.column_dimensions["B"].width = 22
    ws2.column_dimensions["C"].width = 34
    ws2.column_dimensions["D"].width = 30

    # 形位公差页（只记录不换算、不判定）
    if gdts:
        wsg = wb.create_sheet("形位公差")
        wsg.append(["项目ID", "原文", "公差类型", "公差值", "基准（按原顺序）", "是否待确认", "说明"])
        for c in range(1, 8):
            cell = wsg.cell(row=1, column=c)
            cell.font = Font(bold=True)
            cell.fill = HEAD_FILL
            cell.border = BORDER
        for it in gdts:
            wsg.append([
                it["id"], it["raw"], it.get("gdt_type", ""), it.get("gdt_value", ""),
                " ".join(it.get("gdt_datums") or []),
                "是" if it.get("pending") else "", it.get("pending_reason", ""),
            ])
        for row in wsg.iter_rows(min_row=2, max_row=wsg.max_row, max_col=7):
            for cell in row:
                cell.border = BORDER
                cell.alignment = Alignment(vertical="center", wrap_text=True)
        for col, w in zip("ABCDEFG", [10, 26, 10, 10, 16, 10, 26]):
            wsg.column_dimensions[col].width = w

    # 其他记录页（技术要求/标题/粗糙度/其他）
    ws3 = wb.create_sheet("其他记录")
    ws3.append(["项目ID", "类别", "原文", "是否待确认", "说明"])
    for c in range(1, 6):
        cell = ws3.cell(row=1, column=c)
        cell.font = Font(bold=True)
        cell.fill = HEAD_FILL
        cell.border = BORDER
    for it in others:
        ws3.append([it["id"], it["kind"], it["raw"],
                    "是" if it.get("pending") else "",
                    it.get("pending_reason", "")])
    for row in ws3.iter_rows(min_row=2, max_row=ws3.max_row, max_col=5):
        for cell in row:
            cell.border = BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=True)
    ws3.column_dimensions["A"].width = 10
    ws3.column_dimensions["B"].width = 12
    ws3.column_dimensions["C"].width = 56
    ws3.column_dimensions["D"].width = 10
    ws3.column_dimensions["E"].width = 30

    # 说明页
    ws4 = wb.create_sheet("说明")
    notes = [
        ["项", "内容"],
        ["来源 DXF", data.get("dxf", "")],
        ["检验项数", len(valid)],
        ["形位公差数", len(gdts)],
        ["待确认项数", len(pending)],
        ["其他记录数", len(others)],
        ["检验表张数", total_pages],
        ["每张行数上限", args.rows_per_sheet if args.rows_per_sheet and args.rows_per_sheet > 0 else "不分页"],
        ["表头标题", args.title or os.path.basename(args.items)],
        ["边界 1", "只收 pending=false 的尺寸项；待确认项在「待确认项」页，不进检验表"],
        ["边界 2", "检验方法/量具为规则候选，需工艺确认；实测值/判定永远留空"],
        ["边界 3", "不自动判定、不代签审；复杂形位公差/粗糙度/螺纹/基准只记录不换算"],
        ["边界 4", "形位公差单列一页，只记录类型/公差值/基准顺序，不换算不判定"],
        ["边界 5", "分页表按 --rows-per-sheet 自动换张，每张带「第 N/M 张」表头"],
        ["生成工具", "pdf-to-cad-3d / make_inspection_sheet.py"],
    ]
    for r in notes:
        ws4.append(r)
    for c in range(1, 3):
        ws4.cell(row=1, column=c).font = Font(bold=True)
        ws4.cell(row=1, column=c).fill = HEAD_FILL
    ws4.column_dimensions["A"].width = 16
    ws4.column_dimensions["B"].width = 78
    for row in ws4.iter_rows(min_row=1, max_row=ws4.max_row, max_col=2):
        for cell in row:
            cell.border = BORDER
            cell.alignment = Alignment(vertical="center", wrap_text=True)

    os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)
    wb.save(args.output)
    result = {
        "status": "ok",
        "output": os.path.abspath(args.output),
        "inspection_rows": len(valid),
        "gdt_rows": len(gdts),
        "pending_rows": len(pending),
        "other_rows": len(others),
        "inspection_sheets": total_pages,
        "rows_per_sheet": args.rows_per_sheet if args.rows_per_sheet and args.rows_per_sheet > 0 else None,
        "balloons_mapped": sum(1 for i in valid if i["id"] in bmap),
        "judgement_column": "empty (by design)",
    }
    if args.quiet:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
