#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""batch_convert.py — 多页 PDF 逐页批量转换与归档。

每页独立走 gate → trace，互不阻断；失败页只记入 manifest，其余继续。
产出：outdir/pXX.png、pXX.dxf、pXX.dwg（加 --dwg 且转换器可用时）、manifest.json。

用法:
    python scripts/batch_convert.py drawing.pdf -o work/batch
    python scripts/batch_convert.py drawing.pdf -o work/batch --dpi 200 --max-pages 5 --dwg

退出码: 0 全部成功 / 2 部分失败 / 1 全部失败
"""
import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def eprint(*a):
    print(*a, file=sys.stderr)


def run_script(name, args):
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    p = subprocess.run([sys.executable, os.path.join(HERE, name)] + args,
                       capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    out = (p.stdout or "").strip()
    data = None
    if out:
        i = out.find("{")
        if i >= 0:
            try:
                data = json.loads(out[i:])
            except Exception:
                data = None
    return p.returncode, data, (p.stderr or "").strip()[-300:]


def main():
    ap = argparse.ArgumentParser(description="多页 PDF 批量转换（失败页不阻断其余）")
    ap.add_argument("pdf", help="输入 PDF")
    ap.add_argument("-o", "--output", required=True, help="输出目录")
    ap.add_argument("--dpi", type=int, default=200, help="渲染 DPI，默认 200")
    ap.add_argument("--max-pages", type=int, default=0, help="最多处理页数，0=全部")
    ap.add_argument("--dwg", action="store_true", help="尝试同时输出 DWG")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args()

    if not os.path.isfile(args.pdf):
        raise IOError("找不到 PDF: %s" % args.pdf)
    outdir = os.path.abspath(args.output)
    os.makedirs(outdir, exist_ok=True)

    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(args.pdf)
    total = len(doc)
    n = total if args.max_pages <= 0 else min(total, args.max_pages)

    pages = []
    ok = failed = 0
    for i in range(n):
        pno = i + 1
        entry = {"page": pno, "png": None, "base": None, "gate": None,
                 "trace": None, "dxf": None, "dwg": None, "status": "pending", "error": None}
        try:
            pil = doc[i].render(scale=args.dpi / 72.0).to_pil().convert("RGB")
            png = os.path.join(outdir, "p%02d.png" % pno)
            pil.save(png)
            base = os.path.join(outdir, "p%02d" % pno)
            entry["png"] = png
            entry["base"] = base

            grc, gd, gerr = run_script("gate_check.py", [png, "-q"])
            entry["gate"] = {"rc": grc, "status": (gd or {}).get("status"),
                             "orientation": (gd or {}).get("orientation")}
            if grc != 0:
                entry["status"] = "gate_failed"
                entry["error"] = (gd or {}).get("error") or gerr or "gate_check 未通过"
                failed += 1
                pages.append(entry)
                continue

            tcmd = ["trace_to_cad.py", png, "-o", base, "--layers", "single", "-q"]
            if args.dwg:
                tcmd.append("--dwg")
            trc, td, terr = run_script(tcmd[0], tcmd[1:])
            entry["trace"] = {"rc": trc, "status": (td or {}).get("status"),
                              "entities": (td or {}).get("entities")}
            if trc != 0 or not td or td.get("status") != "ok":
                entry["status"] = "trace_failed"
                entry["error"] = (td or {}).get("error") or terr or "trace_to_cad 未通过"
                failed += 1
                pages.append(entry)
                continue
            entry["dxf"] = (td or {}).get("dxf")
            entry["dwg"] = (td or {}).get("dwg")
            entry["status"] = "ok"
            ok += 1
        except Exception as exc:
            entry["status"] = "error"
            entry["error"] = str(exc)
            failed += 1
        pages.append(entry)

    doc.close()
    manifest = {
        "source": os.path.abspath(args.pdf),
        "outdir": outdir,
        "total_pages": total,
        "processed": n,
        "ok": ok,
        "failed": failed,
        "pages": pages,
    }
    mpath = os.path.join(outdir, "manifest.json")
    with open(mpath, "w", encoding="utf-8") as f:
        json.dump(manifest, f, ensure_ascii=False, indent=2)

    report = {"status": "ok" if failed == 0 and ok > 0 else ("partial" if ok > 0 else "error"),
              "manifest": mpath, "total_pages": total, "processed": n, "ok": ok, "failed": failed,
              "pages": [{"page": p["page"], "status": p["status"],
                         "entities": (p.get("trace") or {}).get("entities"),
                         "error": p.get("error")} for p in pages]}
    if not args.quiet:
        eprint("manifest: %s" % mpath)
    sys.stdout.write(json.dumps(report, ensure_ascii=False, indent=2) + "\n")
    sys.exit(0 if (failed == 0 and ok > 0) else (2 if ok > 0 else 1))


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        sys.stderr.write("FATAL %s\n" % exc)
        sys.stdout.write(json.dumps({"status": "error", "error": str(exc)}, ensure_ascii=False) + "\n")
        sys.exit(1)
