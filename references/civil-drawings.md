# 土木工程图纸识别要点

适用：建筑平面图、结构布置图等**二维**土木图纸。本技能做矢量化和比例校准，**不做 BIM 3D**（Revit/IFC 是另一套体系，不在能力内）。

## 图纸构成与识别预期

| 要素 | 在 DXF 里的形态 | 可靠性 |
|---|---|---|
| 外墙/内墙双线 | 多个闭合 LWPOLYLINE | 高 |
| 轴线网（点划线） | LWPOLYLINE，虚线型可能丢失 | 中，需人工核对 |
| 轴线编号圈 | 近正圆 → CIRCLE | 高 |
| 门弧（开口弧） | 归入 LWPOLYLINE，**不是 ARC** | 中 |
| 窗（三线） | LWPOLYLINE | 中 |
| 房间名/尺寸数字 | 描线，**不是可编辑 TEXT** | 低，不可改字 |

## 样例

`assets/examples/civil/plan_source.png`：自建教学图（1200×900，编造尺寸，无真实项目数据）。含外墙、5 段内墙、4 门、4 窗、4×4 轴线网、5 个房间名、3 段尺寸标注。

配套 `plan.case.json`：期望 8 个轴线编号圈（`0|CIRCLE`）+ 实体数 ≥200。期望值由图纸语义推出（4 竖轴+4 横轴的编号圈），非抄输出。

端到端跑法：

```bash
python scripts/gate_check.py assets/examples/civil/plan_source.png -q
python scripts/trace_to_cad.py assets/examples/civil/plan_source.png -o work/plan --layers single --dwg --preview -q
python scripts/check_layout.py work/plan.dxf --case assets/examples/civil/plan.case.json -q
```

实测：门禁 status=ok（锐度173、字高11px），矢量化 296 实体、8 圆，要素对账全过、退出 0。

## 土木图三条特有边界（必须告知用户）

1. **朝向误判**：轴线密集图竖线占比高，`gate_check` 常判 90°；建筑平面图实际是 0°，人工确认即可，不要据此旋转。
2. **文字不可编辑**：房间名、尺寸数字都是描线。二次标注走阶段 3 `--texts` 手工补录数值，不能指望自动读字。
3. **不做 BIM**：本链路产出的是二维 CAD 图形，没有墙高、材质、楼层等三维语义，不能当建筑信息模型用。

另：`trace_to_cad` 结果 JSON 的 `by_type` 偶报 ellipse，但写入 DXF 时可能降级——回读以 DXF 实际实体为准，不按 JSON 计数下结论。
