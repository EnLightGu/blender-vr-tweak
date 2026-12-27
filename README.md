# En-VR（P9）

在 Blender 里戴着 VR 头显直接改网格：刷选、拖动、平滑、双手缩放旋转，配合贴在左手柄四个侧面的悬浮面板。

- 作者：人和大肥鱼
- 许可：GPL-3.0-or-later
- Blender：4.4+（清单最低版本 4.4.0）

## 开发交接（先读 AGENTS.md）

日用版 EnNote 主图「VRBlender｜手柄建模 · 修复与验收」ID 为 59f25ab8。打开 A–F 子图，
每次选一个任务，先复现、再最小修改、跑对应测试和文末全量回归，最后把证据追加到原节点。
已有工作区包含目录迁移和未跟踪源码，请勿还原、清理或只复制 git diff。

| 专题 | 子图 ID | 先看哪些文件 | 回归脚本（tests/ 下） |
| --- | --- | --- | --- |
| A 安全 | a4fb8ec6 | core/undo.py、core/session.py、ui/resources.py | safety_test.py、topology_test.py、lifecycle_test.py |
| B 交互 | b3ef0a42 | ui/panel.py、core/practice.py、xr/tip.py | interaction_test.py、latch_logic_test.py |
| C 精度 | 22fef144 | core/mesh.py 的 Translate、Pinch，core/spatial.py | precision_test.py、interaction_test.py |
| D 建模 | 60c19051 | core/mesh.py 的 model，core/modeling.py | modeling_test.py、workflow_test.py |
| E 雕塑 | 8fc22781 | core/mesh.py 的 Sculpt，core/session.py 的 _brush_apply | sculpt_test.py、strokes_test.py |
| F 验收 | c8d39358 | api.py、tests/benchmark.py | headless_api_test.py 和全量回归 |

### 推荐下一步

1. A07 补同数量换选测试。预览后换选相同数量的顶点，再确认应取消，旧选择以外的点不得删除。
2. B04 头显上核对四面板正面、箭头、最后一行与长按移出。若命中错位，同时检查 _layout 和 _button_at。
3. C04 在两个相邻吸附目标间缓慢移动，检查锁轴冲突和目标保持。先补可重复的数值轨迹。
4. D 目前只允许停止 VR 后发布副本。先在原生撤销前后检查 XR、动作集、引用和 UI 存活，
   未验收前不要解除保护。副本与原物体位置重叠，可在大纲视图手动隐藏原件。副本不复制修改器、动画或约束。
5. F 真机测试用工程副本。分开记录运行时版本、失追重连、30 分钟使用、回调 P95 及五人首次完成时间。
   没有设备时保留「待真机」。不要把 CPU 热缓存时间当头显帧率。

## 安装

```bash
blender --command extension build --source-dir <仓库根目录> --output-dir dist
blender --command extension install-file -r user_default -e dist/blender_vr_tweak-0.0.5.zip
```

或 `Preferences → Get Extensions → Install from Disk…` 选 zip。

## 使用

1. 打开 Blender，3D 视图 → `N` 面板 →「En-VR」→「开始 En-VR 微调」
2. 先开 PICO Connect / SteamVR，头显与手柄连接正常
3. 会话会自动把视点放到原点前 2 m、朝原点

## 手柄操作

| 输入 | 动作 |
| --- | --- |
| 右扳机 | 双击＝笔刷开 / 关；开着时按住不放＝调半径（3–20 mm，只改大小不动作） |
| 右摇杆按下（R3） | 切换笔刷模式：选择 → 推 → 鼓吸（卡片显示当前模式） |
| 右握把 | 拖动选中顶点，松开提交一步撤销 |
| 左扳机 + 拖动 | 精细移动（×0.1） |
| 右 A | 按住平滑选中 |
| 右 B | 保存 |
| 左 X | 顶点/边/面模式循环 |
| 左握把 | 撤销 |
| 左摇杆 | 移动（按下切换垂直移动） |
| 右摇杆左右/上下 | 转身 / 俯仰（绕右手柄为支点） |
| 双手扳机 | 有选中→缩放旋转选中；无选中→缩放旋转平移视野 |
| 左 Y | 显示/隐藏悬浮面板 |

## 刷子球（右手指尖的覆盖范围）

- 右手柄笔尖处有一个**半透明橙色球**，半径 = `Brush Radius`（默认 6 mm），球体即
  常规作用范围。雕塑时若球内没有有效命中，会以 0.5 权重拾取三倍半径内最近的顶点
- 球的材质是 Transparent + Emission 混色（18% 不透明），所以球里的网格还看得见；
  外层三道橙环仍在，用来在球面上找方向
- **开关**：双击右扳机。常开时笔刷跟着笔尖连续动作，不用一直按着扳机；再双击一次关掉
- **大小**：常开时按住扳机不放，行程从 **3 mm（松开阈值 35%）线性到 20 mm（按到底）**，手握一张
  橙色小卡片实时显示当前模式与毫米数；也可以摘头显在 N 面板 `En-VR → Brush Radius` 里输入
- 只想选一个点时，把球调到 3 mm 左右
- **模式**（R3 切换，卡片上写着当前是哪个，三个名字同一套叫法）：
  - `选择 / Select`：预选显示最近元素，刷选将球内可见的顶点、边或面加入选中集
  - `推 / Push`：球内顶点按权重跟着手走，等于用**刮刀**把点推走；这个模式下笔尖会出现一把
    半透明刀面 + 橙色刃口的刮刀，朝向跟着右手柄转，刀口就落在球的位置
  - `鼓吸 / Bump`：球内顶点沿自身法线移动。**方向不用切**：笔尖在表面外侧就是鼓（往外抬），
    笔尖压进表面里就是吸（往里收），中间留了一段死区，贴着表面时不会来回抖；HUD 上会写出
    当前是「鼓 / inflate」还是「吸 / deflate」
- 一次雕塑笔画（从按下到关掉笔刷）在撤销栈里算**一步**，左握把可以整段撤回

## 校准、精度与雕塑保护

在 3D 视图的 N 面板打开 En-VR。启动诊断会提示目标网格、编辑权限、XR 会话和手柄状态。

- **校准**：把 3D 游标放在已知接触点，将工具手笔尖对准它，点「校准」。插件会切到握持偏移模式。
  「重置」恢复默认 AIM 和偏移值。请在真机上核对触点和导航倍率。
- **拖动约束**：默认自由拖动。选择单轴或双轴平面，可选世界或物体局部方向。方向在握把按下时确定。
- **测量选区**：显示世界坐标包围盒尺寸，两个顶点另显示距离，三个顶点显示第二点的夹角。
  优先用 Blender 的选择历史，缺失时按网格遍历顺序。读场景单位比例，长度以毫米显示。
- **严格球内**禁用粗网格兜底。兜底命中时青色小球标记目标。「仅连通表面」只改最近命中点在球内的连通区域，
  「过滤反面」排除与该点法线方向相反的顶点。三个选项默认关闭，作用于雕塑。
- **推模式平面刮削**为可选原型，默认关闭。用刀面局部 +Y 侧削平凸起，范围受球和刀宽限制。
  没有握持朝向时不刮削。模式循环及原推模式保留。
- 识别到工具手失追后暂停，双手变换需要两只手都恢复。松开按键后按最后有效位置结束操作。

## 本轮新增入口

- 物体模式下选「五分钟练习」，在独立场景选点、拖动、撤销、保存副本，再返回原场景。
  练习场景保留在当前文件，插件保存命令只导出练习物体到临时目录。Blender 原生保存仍会保存整个文件。
- 进入 VR 前选择「快捷首页」或经典布局的「数字盘替换帮助页」。数字盘需先关闭笔刷，
  位移和旋转选择单轴。输入负号、小数或退格，问号预览位移或包围盒，勾号提交，叉号取消。
- 「选区」默认经典。添加、减选、替换默认使用最近连通片，可主动开启穿透。
  拖动可选吸附目标、基点、比例影响半径和连通限制。双手过近后请松开再张开。
- 推模式可切换平滑、遮罩、擦除。紫色十字显示遮罩，拓扑变化或会话结束后会清除。
  可选局部镜像、鼓吸补点、稳定距离及时间累计。零间距关闭补点。
- 「预览删除」「预览合并」确认后先另存副本，失败则阻止修改。原 VR 删除/合并按钮仍直接执行。
- 停止 VR 后用「建模预览」。预览仅显示统计与风险提示，确认发布新对象。脚本入口为 api.model，
  默认仅预览，apply=True 建立副本。凹槽仅支持单凸面，滑移仅支持规则平行边环。
- 开启匿名输入回放后，用 api.input_trace() 读取最近 1200 次内存采样，api.replay_inputs(samples)
  复算按键归属并汇总历史提交。回放默认关闭，既有调试日志独立于此开关。

## 保存与撤销

- 未命名工程按 B 会在桌面保存带独立时间戳的副本。保存时临时解除本次会话辅助物体的集合链接，保存后恢复。
- VR 撤销只记录坐标。面板删除、合并、挤出、细分、翻转法线或切换编辑模式会清空插件历史。
  操作前请另存副本。旧版遗留的未标记物体需自行核对，插件不再按名称批量删除。

- 左握把在雕塑中取消当前笔画，N 面板也可取消。拖动、平滑或双手操作进行时暂停历史回放。
- 坐标历史最多 50 步，估算软预算 128 MiB，单步超出时仅保留最近完整操作。原生撤销、重做、读档及停止会话清空插件历史。
- 当前删除、合并按钮仍直接执行。脚本可用 `api.preview_removal("delete")` 或 `api.preview_removal("merge")` 预览数量。

## 悬浮面板

- 四块面板分别贴在左手柄**四个侧面**（+Y / +X / -Y / -X），随手柄移动与旋转
- 面板平面严格贴合侧面（面内缩 4 mm、离面 4 mm）
- 页面"上方向"跟随手柄长轴；四块面板绕长轴分布，`« »` 点击切换页面组合
- 按钮黑色圆角 + 亮橙黄双语文字（8 mm），悬停变蓝并弹出说明框（在按钮上方）
- 右手柄射线指向按钮、扣右扳机触发；射线检测对四块面板都生效

## 常见问题

- **没有手柄模型**：`PICO → PICO Connect → SteamVR` 不提供控制器网格时，Blender 会画球体兜底；本版用方块代理对齐握持姿态（默认隐藏，可在 `core/session.py` 中恢复）
- **进 VR 没反应**：确认用面板「开始 En-VR 微调」启动；旧会话会先关闭再重开
- **方向反了**：面板内提供 Invert Stick X/Y、Invert Two-Hand View
- **日志**：`%TEMP%\vrtweak-input.log`（含 `.hb` 心跳、`.err` 异常、`.toggle` 会话开关记录）

## 更新日志

### 0.0.5

- 名称统一为 **En-VR**；新增笔尖游标校准与重置，失追时冻结写入、恢复后按最后有效位置提交
- 新增拖动约束（自由/单轴/双轴平面，世界或物体局部）、吸附（格点/点/边中点/面，三种基点，保持半径与 `× Axis` 提示）、比例编辑（仅相连/空间衰减）
- 新增选区工具（经典/加/减/替换，默认最近连通片，可选穿透）、空间数字盘（距离/角度/比例输入与预览）、测量选区与 `api.measurements`
- 新增严格球内、仅连通表面、过滤反面；推模式可选平面刮削、局部平滑/遮罩/擦除、局部镜像、鼓吸补点与稳定/力度（时间累计）
- 新增预览删除/合并（先另存副本，失败阻止执行）；确认使用预览时选区身份，换选同数量顶点也会取消且不写备份
- 新增 N 面板建模预览与 `api.model`（独立网格预览，仅停止 VR 后发布可编辑副本，不复制修改器/约束/动画）
- 新增物体模式「五分钟练习」独立场景、快捷首页/数字盘替换帮助页、坐姿重定位与回到选区、可选匿名输入回放 `api.input_trace` / `api.replay_inputs`
- 新增会话诊断与 `api.timings` 回调耗时统计；坐标历史限制 50 步 / 128 MiB 估算软预算
- 修复原生撤销/重做回到最早快照后面板、overlay、HUD 与材质引用失效（自动原位重绑，不产生重复物体）
- 完善无头回归：11 组测试覆盖安全/交互/精度/建模/雕塑/性能，新增 A07 同数量换选、B04 四向射线与长按移出、C04 吸附轨迹、D 原生撤销存活与发布保护

### 0.0.4

- 悬浮面板改为**四块分别贴在左手柄四个侧面**，面内缩/离面间距统一
- 面板文字改为中英双语、字号加倍（8 mm），标题 10.5 mm
- 页面上下方向跟随手柄长轴（已按实际握持方向对调），四块面板绕长轴排布
- `« »` 只在点击时翻页（修复悬停连翻）
- 悬停说明框改为跟随页面并在按钮上方显示
- 面板材质改为纯自发光哑光（metallic=0, roughness=1, specular=0），消除反光
- 隐藏手柄代理立方体及六面坐标标签
- 修复面板整块不显示/位置错误：`PAGE_Z` 未定义、Matrix+Vector 非法运算、法线被重复旋转、左手系导致文字镜像
- 修复射线检测只命中第一页导致其它页按钮点不到
- 启动时自动把视点放到原点前 2 m、朝原点；已运行会话会先关闭再重开
- 动作集只保留一次创建（避免同名 action 冲突导致会话无法启动）

### 0.0.3

- 初始公开版本：刷选、拖动、平滑、双手变换、手柄位姿与绑定

## 自动化 / 测试

`api.py` 提供选择、编辑、面板按钮、双手旋转数学等接口，可在 Blender 中直接调用：

```python
import importlib
api = importlib.import_module("bl_ext.user_default.blender_vr_tweak.api")
api.enter_edit(); api.select_all(); api.panel_click("smooth")
```

- 无头自测（需要 Blender）：`blender --background --factory-startup --python tests/headless_api_test.py`
- 笔刷状态机 / 半径行程 / 模式循环 / 权重衰减：`blender --background --factory-startup --python tests/latch_logic_test.py`
- 雕塑几何（推 / 鼓吸方向 / 变换物体 / 撤销一步）：`blender --background --factory-startup --python tests/sculpt_test.py`
- 保存隔离与撤销回归：`blender --background --factory-startup --python-exit-code 1 --python tests/safety_test.py`
- 结构自检（不需要 Blender）：`python tests/check_structure.py`

### 工作区回归测试

在仓库根目录用 PowerShell 执行，每组都运行独立的 Blender 进程。安全测试故意向无效父路径保存，
会打印一次写入错误，随后检查恢复和重试。拓扑测试仅比较原型，不会启用 VR 拓扑撤销。

```powershell
foreach ($test in Get-ChildItem tests/*test.py) {
    blender --background --factory-startup --python-exit-code 1 --python $test.FullName
    if ($LASTEXITCODE -ne 0) { throw $test.Name }
}
blender --background --factory-startup --python-exit-code 1 --python tests/benchmark.py
```

- `tests/lifecycle_test.py` 检查注册、清理、复制件和校准。`tests/precision_test.py` 检查拾取、约束、测量和缓存。
- `tests/topology_test.py` 对比原生历史与离线快照。`tests/benchmark.py` 分别测量冷建、热查、高亮、写入、法线和保存。
- `api.diagnostics()` 查询连接与目标问题，`api.measurements()` 返回米和度，`api.cancel_stroke()` 回退当前雕塑。
- `api.timings()` 返回最近 600 个会话回调的工作时长和间隔统计，单位为毫秒。无头测试不测头显帧率或追踪延迟。

## 目录结构

```
.
├── blender_manifest.toml   # 扩展清单（Blender 要求位于扩展根）
├── __init__.py             # 扩展入口：属性 / 操作符 / 面板 / register
├── api.py                  # 对外自动化接口（测试与脚本按 <addon>.api 引用）
├── core/                   # 内核：网格编辑、撤销、会话循环
├── ui/                     # 表现层：overlay、左手悬浮面板
├── xr/                     # 输入层：OpenXR action set、手柄位姿与笔尖
├── tests/                  # 结构自检 + Blender 无头自测
├── dist/                   # 打包产物（不入库）
└── AGENTS.md               # AI 协作开发规范
```

根目录只允许放 `blender_manifest.toml`、`__init__.py`、`api.py` 和文档；新逻辑一律进 `core/`、`ui/`、`xr/`。
这条约束由 `tests/check_structure.py` 强制检查。

## 代码结构

| 文件 | 职责 |
| --- | --- |
| `__init__.py` | 面板/操作符/属性，注册入口 |
| `xr/actions.py` | OpenXR action set（手柄输入、位姿） |
| `core/session.py` | 20 Hz 会话循环：选择、拖动、双手、导航、面板派发 |
| `core/spatial.py` | 会话内点、边 KDTree 与三角面 BVH 候选查询 |
| `ui/resources.py` | 会话物体、数据块和临时提示定时器的归属与回收 |
| `core/mesh.py` | bmesh 编辑操作（拾取/刷选/平滑/合并/挤出…） |
| `ui/panel.py` | 左手四面悬浮面板（贴面、翻页、射线点击） |
| `ui/overlay.py` | 场景物体 overlay（刷子球 + 刷子环、选中高亮、旋转 gizmo） |
| `core/undo.py` / `xr/tip.py` | 插件内撤销栈 / 笔尖位置 |
| `api.py` | 自动化接口 |

导入方向是单向的：`ui/` 与 `xr/` 不反向 import `core/`，`core/session.py` 是唯一把三者串起来的调度者。

