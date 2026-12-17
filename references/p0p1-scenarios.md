# P0/P1 扩展场景：标题栏、朝向、剖面线、钣金、批量、离群

自建样张都在 `assets/examples/...`，尺寸为教学编造值。全部遵循「先候选、人工确认、不改源文件」。

## 1 标题栏字段（title_block_extract.py）

```bash
python scripts/title_block_extract.py assets/examples/titleblock/part_titleblock.png -o work/tb.json
# 人工核对候选：删改值、弃用项设 "keep": false，另存 work/tb_confirm.json，再：
python scripts/title_block_extract.py --confirm work/tb_confirm.json -o work/metadata.json
```

- 键集合：图名 / 图号 / 材料 / 比例 / 版本 / 设计 / 审核 / 日期 / 工艺 / 标准化。
- 取值：键文本内剩余部分优先，否则取同一行右侧最近文本块。
- 缺值回退：裁 key 右侧同行区域放大 2.5× 再 OCR（成功标记 `value_source: zoom_ocr`）。
- 实测：`part_titleblock.png` 6/6（图名=法兰盘、图号=WF-2026-017、材料=45钢、比例=1:2、版本=A1、设计=石工）。
- 边界：**孤立单字符值（如「A」）会被 OCR 检测层漏检，放大/加白边也无效**——样例版本写成
  `A1`；遇到单字符请接受人工补填，不要指望自动读全。

## 2 朝向四图确认（orientation_candidates.py）

```bash
python scripts/orientation_candidates.py photo.png -o work/orient          # 4 张 *_rot*.png + *_sheet.png
python scripts/orientation_candidates.py photo.png -o work/orient --choose 0   # 人工选定后应用
```

- 角度为顺时针；`--ocr` 附每角度的文本数与均值，仅作证据。
- 实测：`civil/plan_source.png` 拼图 2×2 清晰可辨；`--choose 0` 输出 1200×900。
  gate 对该图仍判 90°（warning），这是轴线密集图的已知误判（见 civil-drawings.md），人工选 0 即覆盖。
- 边界：sharpness（拉普拉斯方差）按设计旋转不变，不能用来判朝向；OCR 有内部方向分类，
  0° 与 180° 都可能有文本读数，二者必须靠人眼看拼图定。

## 3 钣金展开（复用现有链路）

- 样张 `sheet/sheet_flat.png`（展开 720×400 + 2 个孔 + 2 条虚线折弯线）、`sheet/sheet.spec.json`
  （`kind=sheet`、`profile` 4 点、`thickness=2`）、`sheet/sheet.case.json`。
- 链路：gate → trace → check → build_3d。
- 实测：gate ok；trace 44 实体（by_type circle=4，**回读 DXF 为 2 个 CIRCLE**，与 case 对账通过）；
  check 0/0/0、signoff pending；3D `valid=True`、bbox 720×400×2、`Thickness=2 EXACT`。
- 边界：3D 只把展开轮廓拉伸成板（`build_sheet` 不折弯）；折弯线只在二维图；虚线折弯线在
  DXF 中是多段 LWPOLYLINE，因此 case 只约束最少实体数，不锁死折弯线段数。

## 4 剖面线过滤（hatch_filter.py）

```bash
python scripts/hatch_filter.py assets/examples/section/section_hatched.png -o work/section_clean
```

- 做法：Canny + 概率霍夫找线段 → 5° 分箱找角度主峰（±1 箱）→ 峰值占比 ≥0.30 且 ≥15 条才擦除。
- 实测：主峰 137.5°，152/179 段（84.9%）；擦除后圆计数 4 → 2，`check_layout` 全绿。
- 边界：擦除按线段走，**同角度的圆弧也会被擦出缺口**（预览 PNG 可见）；但 DXF 里圆仍是
  完整 CIRCLE 实体，对账通过。主峰不显著时原样输出、不擦，防误杀。

## 5 多页批量归档（batch_convert.py）

```bash
python scripts/batch_convert.py assets/examples/batch/multi_page.pdf -o work/batch
```

- 每页独立 gate → trace，写 `manifest.json`（逐页 status/dxf/dwg/error）；失败页不阻断其余。
- 退出码：0 全部成功 / 2 部分失败 / 1 全部失败。
- 实测：3 页全 ok（13 / 12 / 24 实体）。
- 边界：门禁不过的页不做 trace（记 `gate_failed`）；**过细的 1px 线条会被门禁的连通域识别
  误当成小字形**（曾报「最小字符高 6px」），把线宽加到 4~5px 即可通过。此为 gate_check 已知特性。

## 6 比例离群定位（cv_diagnose.py）

```bash
python scripts/cv_diagnose.py --file assets/examples/outlier/pairs.json -o work/cv
python scripts/cv_diagnose.py --pairs "45.0:198,52.38:226,67.8:280,30.2:92" --limit 5
```

- 输出每组 mm/px、偏离中位 %、outlier 标记、cv_all 与剔除离群后的 cv_clean，并出 `<基名>_cv.png`
  （红条=离群，绿虚线=中位）。
- 实测：G1~G3 偏离 -4.1%~+2.2%，G4 为 +38.5% 被标红；cv_all 18.52% → 剔除后 3.26%。
- 边界：离群只提示「优先复测该组界线」，不代表一定读错；不改 `calibrate.py` 的行为与退出码。
