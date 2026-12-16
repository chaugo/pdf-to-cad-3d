# PDF图纸转CAD和3D建模

把 PDF / 扫描件 / 图纸照片转成可编辑 CAD（DXF/DWG），再按标注尺寸重建为 FreeCAD 参数化 3D 实体（FCStd/STEP/STL）。

面向机械与工业部件：轴类、法兰、板件、齿轮、钣金支架。图纸转 CAD 用开源栈本地跑通；3D 用 FreeCAD 建模，尺寸来源逐项标注，不臆造图上没有的值。

## 能力

- **二维**：PDF 渲染与图纸区裁切 → 清晰度/朝向门禁 → 轮廓矢量化 → 比例校准 → 版面自检
- **三维**：以标注数值为权威，参数化重建；Spreadsheet 驱动尺寸，改参数模型自动更新；导出 FCStd / STEP / STL / 轴测预览
- **质量纪律**：开工门禁、标注读数确认、假设参数确认两道事前卡点、比例变异系数拦截、四独立结论交付

## 安装

```bash
# 放到 WorkBuddy 技能目录
git clone https://github.com/chaugo/pdf-to-cad-3d.git ~/.workbuddy/skills/pdf-to-cad-3d
```

新开会话加载技能。Windows 路径为 `%USERPROFILE%\.workbuddy\skills\pdf-to-cad-3d`。

## 依赖

| 组件 | 用途 | 备注 |
|---|---|---|
| Python 3.10+ | 二维矢量化与校准 | 依赖见 `requirements.txt` |
| FreeCAD 1.1.4 | 参数化 3D 建模 | 需 `FreeCADCmd.exe` |
| ODA File Converter | DXF→DWG | 可选；无 DWG 需求可不用 |

```bash
pip install -r requirements.txt
```

## 用法

以法兰为例，完整链路：

```bash
# 1) PDF 渲染并裁出图纸区
python scripts/pdf_to_image.py <图纸.pdf> --auto-crop -o work/

# 2) 开工门禁（只读试连；正式过闸去掉 --dry-run）
python scripts/gate_check.py <图.png> --dry-run -q

# 3) 矢量化（预览仅在加 --preview 时生成）
python scripts/trace_to_cad.py work/<名>_p1_drawing.png -o work/part --dwg --preview -q

# 4) 比例校准：用 --pairs 触发交叉验证，CV>8% 直接拒绝
python scripts/calibrate.py work/part.dxf --pairs "45.0:198,52.38:226,67.8:280" -o work/part_cal

# 5) 参数化 3D（FreeCADCmd 吞 -o，必须走环境变量）
# CMD:     set P2C_SPEC=<spec.json 绝对路径> && set P2C_OUT=<输出基名> && "<FreeCADCmd.exe>" scripts/build_3d.py
# PowerShell: $env:P2C_SPEC="<spec.json 绝对路径>"; $env:P2C_OUT="<输出基名>"; & "<FreeCADCmd.exe>" scripts/build_3d.py

# 6) 版面与四结论自检
python scripts/check_layout.py work/part.dxf -q
```

示例 spec 在 `assets/examples/`：法兰 `flange`、阶梯轴 `stepped_shaft`、直齿轮 `spur_gear`、L 支架 `l_bracket`。

## 边界（务必看）

- DXF/DWG 是哑几何，改尺寸不会联动；参数化能力只在 FCStd。
- 图上没有的轴向尺寸（轴颈长、齿宽、板厚）按工程比例推算，标 `ASSUMED`，交付时单列请确认。
- 扫描图有局部变形，标注数值为精确值，几何仅作形状参考；不要拿 CAD 直接量取加工尺寸。
- 粗线加中心线的图纸可能产生“幻影圆”，需人工看预览核对；朝向判定有 180° 死区。
- `check_layout` 的四个结论全绿也不置 `usable_for_production=true`——脚本自检不能替代人工复核与加工签字。

详细方法论、识读要点与 FreeCAD 避坑清单见 `SKILL.md` 与 `references/`。

## 测试

`test-prompts.json` 含三个典型场景（主流程/歧义加工/边界提取）。技能经 Darwin 8 维评测三轮优化，总分 71.6 → 84.3，含独立子 agent 真实跑脚本验证。
