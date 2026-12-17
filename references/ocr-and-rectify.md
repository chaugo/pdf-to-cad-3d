# 拍照图矫正与描线数字转可编辑 TEXT

适用：手机拍图、扫描件带透视倾斜；图纸上的尺寸是描线数字、需要改成可编辑标注。
两个脚本都在 `scripts/`，**不修改源文件**，都遵循“先候选、后确认”。

## 1 透视矫正（半自动）

```bash
# 第一步：只读检测四角，出带编号预览；不写矫正图
python scripts/perspective_rectify.py photo.png --dry-run -o work/photo

# 第二步：人工核对预览上的 1/2/3/4，必要时改坐标，再正式变换
python scripts/perspective_rectify.py photo.png \
  --points "55,35,1165,8,1192,875,25,888" -o work/photo
```

角点顺序固定：左上、右上、右下、左下。检测不到四角时，脚本报 `status=error`，
此时人工给四点即可，不要强行 `--use-detected`。报告给出 `area_ratio`（占比）与
`max_angle_dev`（最大角度偏差），二者异常时预览必须人工复核。

产出 `work/photo_rectified.png` 与 `work/photo_rectify_result.json`。
矫正后重新走 `gate_check.py` → `trace_to_cad.py`，不要拿未矫正图直接量尺寸。

## 2 描线数字转可编辑文字（本地 OCR）

```bash
# 第一步：出候选（带坐标框、置信度、dimension/label 分类）
python scripts/texts_from_ocr.py drawing.png -o work/texts_candidates.json

# 第二步：人工核对候选 JSON——删误认、改错字；确认项保留，弃用项设 "keep": false
# 另存 work/texts_confirmed.json

# 第三步：生成 calibrate 兼容的 texts.json（scale 与阶段 3 --pairs 同源）
python scripts/texts_from_ocr.py --confirm work/texts_confirmed.json \
  --scale 0.24 -o work/texts.json

# 第四步：照旧校准，文字落到 尺寸文字 图层
python scripts/calibrate.py work/part.dxf --pairs "..." --texts work/texts.json -o work/part_cal
```

`texts.json` 每项含 `px/py/h/align`，由 `calibrate.py` 按 scale 换算。
**OCR 结果只是候选，未经人工确认不得写 DXF**；尺寸数值以人工读图确认为准。

## 3 实测与验收口径

样张：`assets/examples/ocr/plan_tilted_strong.png`（从建筑平面图合成强透视，教学编造值）。

| 检查 | 矫正前 | 矫正后 | 判定 |
|---|---|---|---|
| 角点检测 | 4/4 命中 | 面积占比 0.82，角度偏差 <8° | 通过 |
| 同值标注 CV（上下等长线） | 20.75% | 0.08% | 通过（>8% → <8%） |
| 尺寸数字识别 | 3/3（置信度 0.796~0.798） | 3/3（置信度 0.670~0.766） | 通过（数量不减） |
| 确认链路 | — | 3 条 TEXT 落 `px/py/h/align` | 通过 |

## 4 边界（必须告知用户）

1. **OCR 需人工确认**：识别错误（形近数字、描线断裂）不会被自动纠正；确认环节不可跳过。
2. **轻微倾斜不必矫正**：重采样会损失锐度，OCR 置信度可能反降；矫正的价值在几何比例，不在字符识别。
3. **py 方向未翻转**：`calibrate.py` 直接把 py 乘 scale，不翻转 Y；若 TEXT 上下颠倒，按 DXF 来源核对方向后再跑。
4. **四角检测非万能**：复杂底色、图纸边框缺失时会失败或选错框；必须看 `--dry-run` 预览再定。
5. **本地依赖**：`rapidocr-onnxruntime` + `onnxruntime`，模型随包，完全离线；首次加载约 4 秒。
   `opencv-python-headless` 已提供 cv2，pip 会提示缺 `opencv-python`，可忽略，实测可用。
6. **不涉外部服务**：图纸不出本机，不使用任何云端 OCR 或凭据。
