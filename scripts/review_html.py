#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""review_html.py — 生成“原图 + 气泡编号 + 清单”的静态自包含 HTML 对照页。

输入：原图（png/jpg）、items.json、balloon_map.json（可选）
输出：单文件 HTML（内嵌 base64 图片，无外部依赖，双击即可看）

用途：替代桌面软件里的“双击定位”。点右侧清单任一行 → 左侧把对应气泡高亮；
未确认项用黄底标出，不进气泡。
"""
import argparse
import base64
import json
import os
import sys

HTML_TMPL = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<title>__TITLE__ - 检验项对照页</title>
<style>
  :root { --line:#d9d9d9; --bg:#fafafa; --head:#1f4e79; --warn:#fff3cd; --ok:#e8f5e9; }
  * { box-sizing: border-box; }
  body { margin:0; font-family:"Microsoft YaHei","PingFang SC",Arial,sans-serif; color:#222; background:var(--bg); }
  header { padding:10px 16px; background:#fff; border-bottom:1px solid var(--line); font-size:14px; }
  header b { color:var(--head); }
  .wrap { display:flex; gap:0; height:calc(100vh - 44px); }
  .left { position:relative; flex:1 1 auto; overflow:auto; background:#fff; padding:12px; }
  .left img { max-width:100%; display:block; }
  .right { width:430px; flex:0 0 430px; overflow:auto; border-left:1px solid var(--line); background:#fff; }
  table { border-collapse:collapse; width:100%; font-size:12px; }
  th, td { border-bottom:1px solid #eee; padding:5px 6px; text-align:left; vertical-align:top; }
  th { position:sticky; top:0; background:var(--head); color:#fff; font-weight:600; }
  tr.item { cursor:pointer; }
  tr.item:hover { background:#eef4fb; }
  tr.itemPend { background:var(--warn); cursor:default; }
  tr.itemPend:hover { background:var(--warn); }
  tr.itemSel { outline:2px solid #1f4e79; outline-offset:-2px; }
  .tag { display:inline-block; padding:0 4px; border-radius:2px; font-size:11px; margin-left:4px; }
  .tagP { background:#8a6d3b; color:#fff; }
  .hl { stroke:#e53935; stroke-width:3; fill:none; }
  .tips { font-size:12px; color:#555; padding:8px 16px; border-top:1px solid var(--line); background:#fff; }
</style>
</head>
<body>
<header><b>__TITLE__</b> · 检验项对照页 · 尺寸项 <b id="nDim"></b> 条（气泡） / 待确认 <b id="nPend"></b> 条 · 来源：__SRC__</header>
<div class="wrap">
  <div class="left">
    <div id="canvas" style="position:relative; display:inline-block;">
      <img id="src" src="__IMG__" alt="原图">
      <svg id="ov" style="position:absolute; left:0; top:0; width:100%; height:100%; pointer-events:none;"></svg>
    </div>
  </div>
  <div class="right">
    <table>
      <thead><tr><th style="width:44px">气泡</th><th style="width:46px">ID</th><th>标注</th><th style="width:88px">上下偏差</th><th style="width:40px">状态</th></tr></thead>
      <tbody id="list"></tbody>
    </table>
  </div>
</div>
<div class="tips">点击右侧任一行 → 左侧高亮对应气泡位置（红圈）。黄底行为待确认项，未进检验表。坐标来自 DXF，与气泡图同源。</div>
<script>
const ITEMS = __ITEMS__;
const MAP = __MAP__;
const IMG_W = __IMGW__, IMG_H = __IMGH__;
const SCALE = __SCALE__;   // px per DXF unit (若已知), 缺省 1
const H = __DXFH__;         // 用 DXF 的 Y 翻转: py = H - y

function esc(s){ return String(s==null?'':s).replace(/[&<>]/g, c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
const mapByItem = {}; (MAP||[]).forEach(m => mapByItem[m.item_id] = m);

function buildList(){
  const tb = document.getElementById('list');
  let nDim=0, nPend=0;
  ITEMS.forEach(it => {
    const isDim = it.kind === 'dimension';
    const pend = !!it.pending;
    if (isDim && !pend) nDim++;
    if (isDim && pend) nPend++;
    const tr = document.createElement('tr');
    tr.className = 'item' + ((isDim && pend) ? ' itemPend' : '');
    const m = mapByItem[it.id];
    const b = m ? m.balloon : '';
    const tol = (it.upper!=null||it.lower!=null) ? ((it.upper!=null?it.upper:'') + ' / ' + (it.lower!=null?it.lower:'')) : (isDim?'未注':'');
    tr.innerHTML = '<td>'+esc(b)+'</td><td>'+esc(it.id)+'</td><td>'+esc(it.raw)+'</td><td>'+esc(tol)+'</td><td>'+((isDim&&pend)?'<span class="tag tagP">待确认</span>':'')+'</td>';
    if (isDim && !pend) {
      tr.onclick = () => highlight(it);
    }
    tb.appendChild(tr);
  });
  document.getElementById('nDim').textContent = nDim;
  document.getElementById('nPend').textContent = nPend;
}

function highlight(it){
  document.querySelectorAll('tr.item').forEach(tr => tr.classList.remove('itemSel'));
  const m = mapByItem[it.id];
  if (!m) return;
  const svg = document.getElementById('ov');
  const c = m.balloon_center;
  // DXF 坐标 → 图像像素：若 SCALE=1 且 H 为图高，则 px=x, py=H-y
  const px = c.x * SCALE;
  const py = (H - c.y) * SCALE;
  const r = Math.max(14, m.radius * SCALE);
  svg.innerHTML = '<circle class="hl" cx="'+px+'" cy="'+py+'" r="'+r+'"/>' +
                  '<circle class="hl" cx="'+(it.coords.x*SCALE)+'" cy="'+((H-it.coords.y)*SCALE)+'" r="6" fill="#e53935"/>';
}

window.onload = () => { buildList(); };
</script>
</body>
</html>
"""


def read_image_size(path):
    try:
        from PIL import Image
        im = Image.open(path)
        return im.size  # (w, h)
    except Exception:
        return (0, 0)


def main():
    ap = argparse.ArgumentParser(description="生成检验项对照页 HTML")
    ap.add_argument("--image", required=True, help="原图路径")
    ap.add_argument("--items", required=True, help="items.json")
    ap.add_argument("--map", dest="mapfile", help="*_map.json（可选）")
    ap.add_argument("-o", "--output", required=True, help="输出 HTML 路径")
    ap.add_argument("--title", default="", help="页面标题")
    ap.add_argument("--scale", type=float, default=1.0, help="DXF 单位→图像像素的比例（默认 1）")
    ap.add_argument("--dxf-height", type=float, default=0.0, help="DXF 图高（用于 y 翻转，默认取图像高）")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    for p in (args.image, args.items):
        if not os.path.isfile(p):
            print(json.dumps({"status": "error", "error": "文件不存在: " + p}, ensure_ascii=False))
            sys.exit(1)
    items = json.load(open(args.items, encoding="utf-8")).get("items", [])
    mapping = []
    if args.mapfile and os.path.isfile(args.mapfile):
        mapping = json.load(open(args.mapfile, encoding="utf-8")).get("mapping", [])
    w, h = read_image_size(args.image)
    ext = os.path.splitext(args.image)[1].lower()
    mime = "image/png" if ext in (".png", ".PNG") else ("image/jpeg" if ext in (".jpg", ".jpeg") else "image/png")
    b64 = base64.b64encode(open(args.image, "rb").read()).decode()
    dxf_h = args.dxf_height if args.dxf_height and args.dxf_height > 0 else float(h)
    html = (HTML_TMPL
            .replace("__TITLE__", args.title or os.path.basename(args.image))
            .replace("__SRC__", os.path.basename(args.items))
            .replace("__IMG__", "data:%s;base64,%s" % (mime, b64))
            .replace("__ITEMS__", json.dumps(items, ensure_ascii=False))
            .replace("__MAP__", json.dumps(mapping, ensure_ascii=False))
            .replace("__IMGW__", str(w))
            .replace("__IMGH__", str(h))
            .replace("__SCALE__", str(args.scale))
            .replace("__DXFH__", str(dxf_h)))
    os.makedirs(os.path.dirname(os.path.abspath(args.output)) or ".", exist_ok=True)
    with open(args.output, "w", encoding="utf-8") as f:
        f.write(html)
    result = {"status": "ok", "output": os.path.abspath(args.output),
              "image": [w, h], "items": len(items), "balloons": len(mapping)}
    if not args.quiet:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
