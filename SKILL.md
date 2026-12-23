---
name: pdf-to-cad-3d
display_name: PDF图纸转CAD和3D建模
display_name_en: PDF Drawing to CAD and 3D
description: Convert mechanical or industrial drawings delivered as PDF or image into editable CAD (DXF/DWG), then rebuild them as parametric 3D solids (FCStd/STEP/STL) in FreeCAD. Use when the user asks for PDF drawings to CAD, drawing vectorization, part drawings to 3D models, or parametric modeling of mechanical parts such as shafts, flanges, plates, gears and sheet-metal brackets. 触发词：PDF转CAD、图纸转DWG、图片转CAD、扫描图纸矢量化、机械图纸转3D、零件图转三维模型、曲轴/法兰/齿轮转CAD。
description_zh: 把机械/工业图纸（PDF 或图片）转成可编辑 CAD（DXF/DWG），并在 FreeCAD 里按标注尺寸参数化重建 3D 实体（FCStd/STEP/STL）。适用于轴类、盘类、法兰、板件、齿轮、钣金支架等零件图。含开工校验（清晰度/朝向）、标注优先的比例校准、版面与要素双重自检，不达标即报错退出。
description_en: Turn mechanical/industrial drawings (PDF or raster) into editable DXF/DWG, then rebuild parametric 3D solids in FreeCAD (FCStd/STEP/STL) for shafts, discs, flanges, plates, gears and sheet-metal parts. Includes pre-flight resolution/orientation gates, dimension-first scale calibration, and dual post-checks on layout and element coverage, failing loudly instead of passing silently.
agent_created: true
---

# PDF 图纸转 CAD 和 3D 建模

把机械/工业图纸变成两样东西：**可编辑的二维矢量图**（DXF/DWG）和**可改参数的 3D 实体**（FCStd/STEP/STL）。
二维来自矢量化，三维来自参数化重建，共用同一份尺寸源。

## 适用场景

| 输入 | 典型用途 |
|---|---|
| PDF / 扫描件 / 图纸照片 | 零件图、剖视图、装配图、工艺卡插图 |
| 线稿 / CAD 截图 | 批量转换、二次标注、出图归档 |
| 建筑/土木二维图 | 建筑平面图、结构布置图（仅 2D，不做 BIM 3D） |

零件类型：回转体、盘类、板件、齿轮/链轮、钣金展开件；土木要点/样例/边界见 `references/civil-drawings.md`。

## 拍照图与描线数字

倾斜拍照图先 `perspective_rectify.py` 出四角预览、人工确认后矫正；描线数字用 `texts_from_ocr.py` 出候选，确认后才写 TEXT。见 `references/ocr-and-rectify.md`。

## 标题栏·朝向·扩展图类

标题栏字段 `title_block_extract.py`、朝向四图 `orientation_candidates.py`（`--choose` 应用）、剖面线过滤 `hatch_filter.py`、多页批量 `batch_convert.py`、CV 离群 `cv_diagnose.py`。见 `references/p0p1-scenarios.md`。

## 打分与自检

`scripts/score.py --truth assets/bench/<case>.truth.json` 出四项分；按 `error-catalog.md` 归因、`drawing-rules.md` 改规则，结果记 `results.tsv`。知识层：`gb-drawing-rules.md`（国标规则）、`atlas-requirements.md`（图集模板）；图集样张 `assets/bench/atlas/`；批处理 `traced_to_editable.py`。

## 检验项（可选下游）

检验链：`dxf_items.py`→`balloon_mark.py`→`make_inspection_sheet.py`（见 `references/inspection-workbench.md`）。

## 环境

```bash
pip install -r requirements.txt
```

- Python ≥ 3.10；依赖 `opencv-python-headless`、`ezdxf`、`numpy`、`Pillow`、`pypdfium2`、`matplotlib`
- DWG 需 ODA File Converter（或 LibreDWG `dwgwrite`）；缺失只出 DXF 并提示安装
- 3D 输出需 FreeCAD（命令行 `FreeCADCmd` 用于无界面建模，GUI `FreeCAD` 用于查看）

## 工作流

五阶段，硬闸/卡点不许跳：阶段1开工校验、阶段3卡点1标注确认、阶段4卡点2假设确认、阶段5交付自检。

### 阶段 1 · 开工校验

图纸不合格就别往下做——八成的返工出在"图不清楚"或"图是转的"。

**先只读试连，再正式过闸**：

```bash
python scripts/gate_check.py <图纸> --dry-run   # 第一步：只读回报来源、尺寸、可判性；不写文件、不给定论
python scripts/gate_check.py <图纸.pdf|png|jpg>            # 第二步：清晰度 + 朝向正式判定
python scripts/gate_check.py <图纸> --apply                # 判完顺带把转正的图存下来
```

`--dry-run` 只回报来源与可判性，退出码恒 0；确认后去掉它再过闸。不改源文件。

判据：
- **清晰度**：最小字符高度 ≥ 8px 且归一化锐度 ≥ 3.0。不达标给补拍/重导出参数，不硬转。
- **朝向**：0/90/180/270 四选一。判据落在死区时输出 `warning` 并说明"需人工确认"——不猜。
- 退出码 `0` 通过 / `1` 不通过；**朝向警告也返回 0**，警告看 JSON 的 `orientation.status`，不能只看退出码。

PDF 还要先定位真正的图纸区（去 PPT 底色、标题栏、页边框）：

```bash
python scripts/pdf_to_image.py <图纸.pdf> --auto-crop -o work/
```

**输出命名**：`<PDF名>_p1.png`（整页）与 `<PDF名>_p1_drawing.png`（图纸区），后续用后者。无白底或整页全白时 `--auto-crop` 退化为保留整页，需人工核对裁框。

### 阶段 2 · 二维矢量化

```bash
python scripts/trace_to_cad.py work/<PDF名>_p1_drawing.png -o work/part --dwg --preview
```

- 轮廓 → `LWPOLYLINE`；近圆轮廓 → 真 `CIRCLE`；近椭圆 → `ELLIPSE`
- 彩色图按色聚类分层；虚线识别为 `DASHED`
- 输出 `part.dxf`（R2010）+ `part.dwg`（有转换器时）；**预览 `part_preview.png` 仅在加 `--preview` 时生成**，不加就没有。
- 结果 JSON 的 `by_type` 含圆/椭圆计数；**幻影圆无字段**，须人工看预览（粗线＋中心线尤甚）。

### 阶段 3 · 标注优先的比例校准

**卡点 1：标注读数确认（读图后、校准前，必须过）**。把读到的标注值按视图列表给用户核对：

| 视图 | 标注值 | 量取像素 | 反算 mm/px |
|---|---|---|---|
| C-C 底宽 | 45.0 | 198 | 0.227 |
| B-B 高 | 67.8 | 280 | 0.242 |

用户确认后才继续，拒认则重读或终止。标注读错则 CV 照样过、3D 建错。读不准的留空列需确认项，不许填看似合理的值。

扫描图有透视和局部缩放，**单一比例不可能让所有标注同时精确**。做法：

1. 从图上量取多条标注界线之间的像素距离；
2. 用"标注值 ÷ 像素距离"反算比例，取多组的中位值；
3. **交叉验证**：多组比例变异系数 > 8% 说明测量有误（大概率取错了界线），必须重测，不许硬用；
4. 把描线数字替换为可编辑 `TEXT`，数值以标注为准。

**必须用 `--pairs` 触发交叉验证**（用 `--scale` 直接指定比例会跳过 CV 校验，只在确信比例时手填）：

```bash
python scripts/calibrate.py work/part.dxf --pairs "45.0:198,52.38:226,67.8:280" --texts work/texts.json -o work/part_cal
```

`--pairs` 格式 `标注值:像素距离`，逗号分隔；CV > 8% 报 `status=error` 须重测（可先用 `cv_diagnose.py` 定位离群组）。`--texts` 由 `texts_from_ocr.py` 候选经人工确认生成，缺省只缩放不加字。

**口径**：校准后几何只代表形状，加工尺寸以 `TEXT` 里的数值为准；真要下料须以原图或实物测量复核。

### 阶段 4 · 参数化 3D 重建

图纸给出的是截面尺寸，3D 需要轴向/厚度信息。**图上没有的一律做参数，不许臆造**。

**卡点 2：假设参数确认（填 spec 前，必须过）**。把所有图上没有、准备用工程比例推算的参数列成表给用户：

| 参数 | 拟用值 | 推算规则 | 影响 |
|---|---|---|---|
| `HubHeight` | 12.0 | 0.4×盘厚 | 轮毂凸出高度 |

用户确认或给实测值后才写入 spec 标 ASSUMED，拒认则该参数留空、模型不出该项；不许自行填值。

**必须用 FreeCAD 自带的 FreeCADCmd 运行，系统 `python` 无 FreeCAD 模块必失败；且 FreeCADCmd 会吞掉 `-o`，必须走环境变量**：

```bash
# Windows CMD（PowerShell 见下）
set P2C_SPEC=C:\path\to\flange.spec.json
set P2C_OUT=C:\path\to\work\flange
"F:\FreeCAD\FreeCAD_1.1.4-Windows-x86_64-py311\FreeCADCmd.exe" scripts/build_3d.py
```

```powershell
# PowerShell
$env:P2C_SPEC="C:\path\to\flange.spec.json"
$env:P2C_OUT="C:\path\to\work\flange"
& "F:\FreeCAD\FreeCAD_1.1.4-Windows-x86_64-py311\FreeCADCmd.exe" scripts/build_3d.py
```

**中文路径坑**：环境变量传给 FreeCADCmd 会 mojibake（我的文件→鎴戠殑鏂囦欢）致 FileNotFoundError。用纯 ASCII 目录（E:/p2c_work/flange）；含中文时建 junction（mklink /J E:/p2c_work "E:/我的文件/.../work"），spec/out 都用它。

产物：`flange.FCStd`（参数在 Spreadsheet 里可改）+ `flange.step` + `flange.stl` + `flange_preview.png` + `flange_result.json`（含 valid/cutters/params 核验）。

spec 里的尺寸来源按 builder 各自读取的键标注，**脚本不读 `_sources` 字典**（写了也不生效）：

| 写法 | 适用 | 含义 |
|---|---|---|
| `"src": "EXACT"` / `"src_len"` | 回转体各段 | 图上有标注；极限偏差中值需人工算好填入，脚本不解析偏差 |
| `"src_hub"` / `"src_hub_h"` | 盘类轮毂 | 默认 EXACT / ASSUMED |
| `"src_th"` | 板件料厚、钣金 | 默认 EXACT |
| `"src_fw"` | 齿轮齿宽 | 默认 EXACT |
| 无 src 键时的内置判定 | 中心孔/螺栓孔/节圆 | 字段出现即为 EXACT，缺省即 ASSUMED |
| `"assumed"`（`result.json` 输出） | 全部 | 所有 ASSUMED 参数清单，交付时逐条列出请用户确认 |

**改 spec 来源键后核对 `result.json` 的 `assumed` 是否同步**——没变说明键名写错被忽略。

零件类型与建模方式：

| `kind` | 建模 | 关键参数 |
|---|---|---|
| `revolve` | 回转体 | 各段 `dia`/`len`、倒角、退刀槽 |
| `flange` | 盘类 | `outer_dia`、`bolt_circle`、`bolt_holes`、`hub_dia`、`thickness` |
| `plate` | 板件 | 轮廓点集、`thickness`、孔位、圆角 |
| `gear` | 齿轮 | `module`、`teeth`、`face_width`、`bore` |
| `sheet` | 钣金 | 展开轮廓、`thickness`、折弯线、`bend_radius` |

### 阶段 5 · 交付自检

```bash
python scripts/check_layout.py work/part.dxf --case work/part.case.json
```

三类问题必须为 0：

- **越界/出幅**：实体超出允许范围（dims 过大、图名超边、坐标单位错）；
- **文字重叠**：两个 `TEXT` 包围盒交叠 ≥35%；
- **要素缺失**：与 case.json 期望比对——轮廓、孔、尺寸链、文字的数量。

case.json 期望值须**由 spec 语义推出并写清来源**，不许跑一遍把输出抄下来（永远通过等于没测）。

**四个独立结论，不许合并成一句"成功"**（`check_layout.py` 的 `conclusions` 字段）：

| 结论 | 字段 | 谁能证明 |
|---|---|---|
| 脚本执行完成 | `script_executed` | 脚本自身 |
| 文件落盘可回读 | `file_reloadable` | 脚本重新读一遍文件 |
| 设计检查通过 | `design_check` | 版面 0/0/0 ＋ 要素对账 |
| 专业复核签字 | `professional_signoff` | **只能人工，恒为 pending** |

`signoff_required=true`、`usable_for_production=false` 固定输出。**前三条全绿也不代表能加工**——脚本自检不替代人工复核和审批签字。

### 交付三件套

每次交付必附：

1. **修正清单**：`原值 → 正确值 → 依据`；
2. **需确认项**：读不准、图上缺失、按比例推算处逐条列并说明原因——抄 `result.json` 的 `assumed` 数组；
3. **原图矛盾点**：两处对不上时写清哪两处、各是什么、按哪处画、差多少，注明未擅自统一。

三件套手写；无修正/无假设/无矛盾也须写"本次无"，不许留空。

## 参数

| 参数 | 默认 | 说明 |
|---|---|---|
| `--dpi` | 300 | PDF 渲染分辨率；线条极细可到 600 |
| `--scale` | 自动 | 1 像素对应多少毫米；可手填覆盖 |
| `--min-char` | 8 | 最小字符高度门禁（像素） |
| `--simplify` | 1.2 | 轮廓简化容差（像素），越大节点越少越干净 |
| `--layers` | color | `color` 按色分层 / `single` 单层 |
| `--dwg` | 关 | 是否尝试输出 DWG |
| `--fidelity` | 2 | FreeCAD 导出精度（1 粗 / 2 标准 / 3 精） |

## 输出约定

- 结果以 **JSON 输出到 stdout**；提示走 stderr，`--quiet` 抑制。
- 退出码：gate_check/build_3d 只 0 通过/1 不通过（朝向警告也返回 0，看 orientation.status）；check_layout 0 通过 / 2 仅叠字或计数偏差 / 1 越界或缺要素；batch_convert 0 全成 / 2 部分失败 / 1 全失败。
- 关键字段：`status`、`dxf`、`dwg`、`dwg_state`、`entities`、`layers`、`outputs`、`scale_mm_per_px`、`checks`，3D 另有 `fcstd`、`step`、`stl`、`params`。
- `warning` 时仍产出文件，须读 `error`/`assumed` 确认可用性，不能只看文件存在。

## 边界（必须让用户知道）

- 扫描图只能还原**形状**，不保证尺寸精度；加工必须复核实测。
- 朝向判定存在 180° 死区，需人工确认。
- 虚线圆/椭圆、极细的点划线不保证识别。
- 3D 重建需要轴向尺寸；图上没有的按比例假设，**交付时必须标注为待确认**。
- 齿轮齿形为简化梯形近似，不作强度校核或直接加工依据。
