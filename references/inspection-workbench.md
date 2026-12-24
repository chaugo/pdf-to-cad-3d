# 检验项工作台（DXF 直读 → 气泡编号 → 检验表）

> 来源：2026-12-23 吸收《用 WorkBuddy 搭建精密制造业智能质检工作台》一文，
> 把其中「图纸解析 → 结构化清单 → 气泡编号 → 检验表 → 复核与复用」一段落成技能能力。
> 定位：**可选下游**，不改变「PDF 转 CAD 和 3D」主链；同一份尺寸源多一个出口（检验）。

## 三段脚本

| 脚本 | 输入 | 输出 | 作用 |
|---|---|---|---|
| `scripts/dxf_items.py` | 可编辑 DXF | `items.json` | 抽取 TEXT/MTEXT，分类、解析公差、标 pending |
| `scripts/balloon_mark.py` | DXF + items.json | `*_balloon.dxf`、`*_map.json` | 在 DXF 上画气泡圆+引线+编号，出映射表 |
| `scripts/make_inspection_sheet.py` | items.json + map.json | `*_检验表.xlsx` | 生成 4 页 Excel：检验表 / 待确认项 / 其他记录 / 说明 |

一键链路：

```bash
python scripts/dxf_items.py <editable.dxf> -o <dir>/<code>_items.json -q
python scripts/balloon_mark.py --dxf <editable.dxf> --items <dir>/<code>_items.json -o <dir>/<code> -q
python scripts/make_inspection_sheet.py --items <dir>/<code>_items.json --map <dir>/<code>_map.json -o <dir>/<code>_检验表.xlsx -q
```

## 字段字典（items.json）

| 字段 | 含义 | 取值 |
|---|---|---|
| `id` | 项目 ID | `T001`… 按 DXF 文字顺序，唯一 |
| `raw` | 图纸原文 | 逐字保留，不改写 |
| `kind` | 分类 | `dimension` / `dimension_ref` / `technical` / `title` / `roughness` / `other` |
| `prefix` | 尺寸前缀 | `Ø` / `R` / 空 |
| `nominal` | 名义尺寸 | 数值 |
| `upper` / `lower` | 上下偏差 | 数值；`±0.2` → +0.2/-0.2 |
| `tolerance_class` | 配合代号 | 如 `H7`（**标 pending，不查表**） |
| `coords` | 文字插入点 | DXF 坐标，可回查 |
| `pending` | 是否待确认 | true 不进检验表、不画气泡 |
| `pending_reason` | 待确认原因 | 文字说明 |

## 气泡映射表（map.json）

| 字段 | 含义 |
|---|---|
| `balloon` | 气泡号（两位，01…），与检验表「气泡号」列一致 |
| `item_id` | 对应 items.json 的 `id` |
| `raw` / `nominal` / `upper` / `lower` | 回查用 |
| `coords` | 原文字坐标 |
| `balloon_center` / `radius` | 气泡圆心与半径（半径封顶 60） |

**没有映射表的气泡只是画了几个圈**——映射表才是可回查的关键。

## 三条硬边界（必须保留）

1. **只收已确认项**：`pending=true` 的尺寸项不画气泡、不进检验表，单独列在「待确认项」页。原因：OCR 错读会顺着表放大（图集 LJT02.01 曾有 `LJT02.07`、`HRL` 两处错读）。
2. **实测值 / 判定永远留空**：脚本只提示异常、不自动判定、不代签审。检验方法与量具只给规则候选（卡尺/千分尺），需工艺确认。
3. **复杂要素只记录不换算**：形位公差、粗糙度、螺纹、基准体系进「其他记录」页，不套用普通尺寸的上下偏差算法。

## 图集 7 张实测（2026-12-23）

| 图号 | items | 尺寸项 | pending | 气泡 | 检验表行 |
|---|---|---|---|---|---|
| LJT01.01 | 92 | 5 | 11 | 5 | 5 |
| LJT02.01 | 43 | 6 | 6 | 5 | 5 |
| LJT03.01 | 56 | 12 | 12 | 9 | 9 |
| LJT04.01 | 44 | 5 | 6 | 4 | 4 |
| LJT05.01 | 44 | 6 | 7 | 6 | 6 |
| LJT06.01 | 62 | 20 | 7 | 20 | 20 |
| ZPT01 | 47 | 6 | 9 | 5 | 5 |

产物目录：`机械制图知识/图集-样张CAD/inspection/`（每张：items.json、map.json、*_balloon.dxf、*_检验表.xlsx）。


## 2026-12-24 增补（吸收「尺绘气泡图」文章）

### 新增能力
| 能力 | 位置 | 说明 |
|---|---|---|
| 孔数记法解析 | `dxf_items.py` | `4-Ø10` / `4×Ø10` / `2-M8` → `qty` + `prefix` + `nominal`；`4-Ø10H7`、`2×M12×1.25` 带后缀标 pending |
| 形位公差框解析 | `dxf_items.py` | `⌖0.05\|A\|B`、`◎Ø0.05 A B`、`⊥0.02 A`、`○0.02` → `gdt_type` / `gdt_value` / `gdt_datums`（保持原顺序） |
| OCR 置信度 | `traced_to_editable.py` 输出 `text_scores`；`dxf_items.py --scores` 透传 | `< 0.9` 自动标 `pending`，`pending_reason` 写明置信度 |
| 气泡图导出 | `balloon_mark.py --export png,pdf` | 渲染气泡图 PNG/PDF 供现场核对 |
| 检验表分页 | `make_inspection_sheet.py --rows-per-sheet 19` | 超出自动换张，表头带「第 N/M 张」 |
| 对照页 | `review_html.py` | 单文件自包含 HTML：原图 + 气泡高亮 + 右侧清单，点击行高亮对应气泡 |

### 两条硬约束（新增）
1. **置信度高≠读对**：文章实测 `4-Ø10` 被读成 `4-010`，置信度 99%。因此 `score` 必须透传；`< 0.9` 自动 pending，高置信度仍必须对照原图（卡点 1）。
2. **不照搬「未复核也导出」**：文章软件默认把未复核项也导出，我们用 `pending` 拦住，未确认项不进检验表。

### 验收集（2026-12-24）
- 孔数：`4-Ø10`、`4×Ø10`、`2-M8` 解析出 qty；`33-0.5`、`5 -0.030` 不再误判为孔数（偏差语义，上/下限 0/-0.5）。
- 形位公差：`⌖0.05|A|B` → type ⌖、val 0.05、datums A B；`⊥0.02 A` → A；`○0.02` → 无基准（不补）。
- 置信度：mock `12:0.71` → pending；`Ø9.5±0.05:0.99` 仍非 pending 但须人工。
- 分页：38 项 + `--rows-per-sheet 19` → `检验表1/检验表2`，各 19 行。
- 回归：7 张图集 text 100 / overall 85.4–93.4 无退化；fig1 95.3。

## 已知边界与后续

- 尺寸项偏少是 OCR 把大量尺寸读成 `other`（如 `45~50HRC`、`F2=427N`）所致；这些留在「其他记录」页，不是丢失。
- 配合代号（H7/k6）当前标 pending，未查 GB/T 1800 公差表；要用需另加查表脚本。
- 图纸版本/单位登记尚未做（文章第 1 步）；可在项目目录用 `manifest` 补。
- 气泡位置用「文字附近找空位」的简单策略，密集区可能重叠，需人工微调或加 `--offset`。
