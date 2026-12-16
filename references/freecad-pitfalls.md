# FreeCAD 参数化建模避坑清单

本技能用 `FreeCADCmd`（无界面）建模。以下都是实测踩过的坑，按此顺序排查。

## 1 启动与脚本执行

| 现象 | 原因 | 做法 |
|---|---|---|
| 打印一屏 usage/help | 脚本参数里有 `-o`/`-h` 等，被 FreeCADCmd 自己解析 | 用环境变量传参（`P2C_SPEC`/`P2C_OUT`），别跟它抢 argv |
| 脚本完全没执行、无任何输出 | 传了带目录的相对路径，被当成未知参数 | `cd` 到脚本目录，用纯文件名调用 |
| 脚本执行了但 `main()` 没跑 | FreeCADCmd 执行时 `__name__` 是文件名，不是 `__main__` | 模块级直接调用，别依赖 `if __name__ == "__main__"` |
| 中文输出报 `GBK codec can't encode` | 控制台编码是 GBK | 开头 `sys.stdout.reconfigure(encoding="utf-8", errors="replace")` |
| 跑完不退出、挂住 | 进入了交互 shell | `finally: os._exit(0)` |

## 2 Spreadsheet 参数表

- **别名不能形如单元格地址**：`D1`、`L4`、`A1` 都是"列+行"，`setAlias` 会**静默失败**，随后表达式绑定报 `Property 'L4' not found`。
  → 用 `Seg1Dia`、`BoltHoleDia` 这类语义名，并**回读 `getAlias` 校验**。
- 值要带单位：`"180.0000 mm"`。裸数字会被当无单位量，缩放时出错。
- 改参数后必须 `doc.recompute()`，否则几何不更新。

## 3 布尔与合并

| 现象 | 原因 | 做法 |
|---|---|---|
| `Part::MultiFuse` 结果为空、`BRepCheck NULL shape` | 只有**一个**子形状时 MultiFuse 会产出空形状 | 单实体直通，不建 MultiFuse |
| 切孔没效果、`cutters_applied` 少于预期 | 切削体与实体轴向不一致（一个沿 Z、一个沿 Y） | 统一坐标轴；盘类沿 Z 建，不额外旋转 |
| 齿形/复杂轮廓布尔失败、`isValid()=False` | 单条自交折线生成的 Face 无效 | 齿形用"齿根圆盘 + 逐齿梯形凸台 union" |
| 环形区域被误判成独立圆形 | 中心线穿过圆，把环形切成近似方圆的块 | 判圆时加**周长吻合约束**（轮廓周长/理论椭圆周长 ∈ 0.75~1.35） |

## 4 导出

| 目标 | 做法 |
|---|---|
| FCStd | `doc.saveAs(path)`（无 GUI 时不含视图配置，见第 5 条） |
| STEP | `import Import; Import.export([obj], path)` |
| STL | `import Mesh; Mesh.export([obj], path)` |
| 预览 PNG | `shape.tessellate(tol)` 取三角面 → matplotlib `Poly3DCollection` 软件渲染 |

`numpy 2.x` 已移除 `ndarray.ptp()`，用 `np.ptp(arr)`。

## 5 FCStd 打开后 3D 视图空白

无界面保存的 FCStd **不含 `GuiDocument.xml`**，用 GUI 打开时所有几何不可见。

修复：用 `.FCMacro` 宏打开文档 → 设 `ViewObject.Visibility` → `viewAxonometric()` → `fitAll()` → `save()`。
- 宏必须用 `FreeCAD.exe <macro.FCMacro>` 启动，传 `.py` 不会执行；
- `fitAll()` 要延迟到 GUI 初始化之后：`PySide.QtCore.QTimer.singleShot(1200, reveal)`。

## 6 DWG 转换器探测

`shutil.which("ODAFileConverter.exe")` 只能找到 PATH 里的。装到非默认盘时：

- 读注册表 `HKCU\SOFTWARE\ODA\ODAFileConverter` 的 `InstallPath`；
- 或把安装目录加进 PATH。

转换命令：`ODAFileConverter.exe <in_dir> <out_dir> ACAD2010 DWG 0 1 *.dxf`（版本别用 ACAD2018，老 CAD 打不开）。
