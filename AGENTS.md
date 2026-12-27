# AGENTS.md — AI 协作开发规范

本文件是本仓库的**唯一开发约定来源**。任何 AI（或人）在改动前先读完本文件与 `README.md`，
再动手。与本文件冲突的习惯一律以本文件为准。

---

## 1. 项目速览

| 项 | 值 |
| --- | --- |
| 是什么 | Blender 扩展（add-on）：戴 VR 头显直接编辑网格（刷选 / 拖动 / 平滑 / 双手变换） |
| 扩展 ID | `blender_vr_tweak`（安装后模块路径 `bl_ext.user_default.blender_vr_tweak`） |
| 运行环境 | Blender **4.4+**（`blender_manifest.toml` 的 `blender_version_min`），内置 Python 3.11 |
| 依赖 | **零第三方依赖**。只用 `bpy` / `bmesh` / `mathutils` + 标准库 |
| 包形态 | Blender extension（`type = "add-on"`），源码根目录本身就是模块，**没有** `src/` 中间层 |

关键含义：不能在根目录外面套一层 `blender_vr_tweak/`，`blender_manifest.toml` 和
`__init__.py` 必须紧贴仓库根；否则 `blender --command extension build` 打不出包。

---

## 2. 红线（未经用户明确许可，一律不做）

1. **不改版本号**：`blender_manifest.toml` 的 `version`、`README.md` 的更新日志，只在用户
   明确说"发版 / 升版本"时才动。
2. **不执行 `git commit` / `git push` / `git tag` / `git reset --hard` / rebase**。可以
   `git status` / `git diff` / `git log` 只读查看。改动留在工作区，由用户自己决定何时提交。
3. **不新增第三方依赖**、不引入构建链（npm / pip / 打包器）。Blender 里装不了第三方包。
4. **不做大规模格式化 / 重命名 / 文件搬迁**，除非这次任务就是结构整理；任何搬迁都必须同步
   改导入、改文档、跑结构自检。
5. **不删用户数据**：`.blend` 文件、`dist/` 产物、日志文件都不算"垃圾"，不要顺手清理。
6. **不擅自改变交互行为**（手柄映射、面板按钮含义、默认参数）。这类改动属于需求变更，
   先问清楚；顺带修改要在回复里单列"行为变化"。

---

## 3. 目录契约

```
.
├── blender_manifest.toml   # Blender 扩展清单（固定位置）
├── __init__.py             # 扩展入口：属性 / 操作符 / 面板 / register-unregister
├── api.py                  # 对外自动化接口，路径被 README 和测试引用，禁止移动
├── core/                   # 内核：mesh.py 网格操作, undo.py 撤销栈, session.py 会话主循环
├── ui/                     # 表现层：overlay.py 场景覆盖物, panel.py 左手四面悬浮面板
├── xr/                     # 输入层：actions.py action set, tip.py 笔尖解算
├── tests/                  # check_structure.py 结构自检, headless_api_test.py 无头功能自测
├── dist/                   # 打包产物（.gitignore 忽略）
└── AGENTS.md, README.md
```

**根目录白名单**只有：`blender_manifest.toml`、`__init__.py`、`api.py`、`README.md`、
`AGENTS.md`、`.gitignore`，加上 `core/ ui/ xr/ tests/ dist/` 五个目录。新模块必须进
三个包之一，不许再往根目录丢 `.py`。这条由 `tests/check_structure.py` 强制校验。

**分层与导入方向（单向，不许反向）**：

```
__init__.py ─┬─> ui/      （只依赖 bpy + 同级模块）
             ├─> xr/      （只依赖 bpy/mathutils + 同级模块）
             └─> core/ ──> ui/, xr/      ← core/session.py 是唯一调度者
api.py ─────────> core/, ui/
```

- `ui/`、`xr/` 内部**不许** import `core/`，否则产生循环依赖。
- `core/session.py` 是唯一允许同时引用三者（`ui` / `xr` / `core` 兄弟模块）的模块。
- 子包 `__init__.py` 只写 docstring，**不做 re-export**；一律显式写 `from ..ui import panel`。

---

## 4. 代码规范

- **导入**：只用相对导入；禁止 `import blender_vr_tweak.x` 这类绝对路径（开发期模块名不固定）。
- **异常**：允许 `except Exception:  # noqa: BLE001` 兜底，但必须注释说明为什么不能中断
  （XR 回调、`poll()`、`unregister()` 里出错会直接崩 Blender 或留下脏状态）。
- **注释与 docstring 用英文**（与现有代码一致）；**面向用户的文字中英双语**（面板按钮、提示、
  报错），例如 `"开始 En-VR 微调 / Start"`。
- **命名**：操作符类 `VRTWEAK_OT_*`、面板 `VRTWEAK_PT_*`、`bl_idname = "vrtweak.*"`；
  常量全大写；私有函数前缀 `_`。
- **缩进 4 空格，行宽 ≤ 110**，不写行尾分号，不堆一行多语句。
- **状态**：跨帧状态放模块级 `_STATE` 字典或类字段，不要塞进 `bpy.types.Scene` 之外的全局。
  插件重载（`unregister` → `register`）后不能有残留。
- **性能**：`core/session.py` 的 20 Hz 回调里禁止做重活（重建场景、遍历整个 bmesh、`bpy.ops.object.mode_set`）。
  每帧只读手柄姿态 + 处理增量；重计算放到事件触发点。

---

## 5. 改动流程（每次任务照做）

1. **读**：`AGENTS.md`、`README.md`、要改的模块，以及它被谁调用（`grep` 模块名）。
2. **改**：最小 diff。顺手重构单独说明，不和功能改动混在一起。
3. **跑**（不需要 Blender 的部分必须自己跑通）：
   ```powershell
   python -m compileall -q .          # 语法
   python tests/check_structure.py    # 目录契约 + 相对导入能否解析
   ```
   需要 Blender 的部分（真机 / 无头）本机若无 Blender，**明确告诉用户"未验证"**并给出命令：
   ```powershell
   blender --background --factory-startup --python tests/headless_api_test.py
   blender --command extension build --source-dir . --output-dir dist
   ```
   不许把"没跑"写成"应该没问题"。
4. **报**：说明改了哪些文件、为什么、验证到哪一步、哪些没验证、有什么行为变化。

**完成的定义**：语法通过 + 结构自检通过 + 受影响的调用点全部更新 + README 里的路径/表格与
实际一致。缺一项就不算完成。

---

## 6. 本项目的坑（踩过，别再踩）

- **注册/注销必须对称**：`register()` 里 `append` 的 handler、`bpy.types.*_append` 的菜单/头部
  绘制函数，`unregister()` 里都要 `remove`，且要 try 包裹 —— 重复注销会抛异常并让插件残留。
- **加载 .blend 会清空 XR handler**：`__init__._on_load` 挂在 `load_post` 上重挂
  `actions.session_pre`，改注册逻辑时别把它弄丢。
- **场景脏数据**：面板 / overlay 都是真实物体 + 材质（`vrtweak_*` 命名），停止会话必须删干净，
  否则下次启动会出现重名 action / 重名物体导致会话起不来。
- **`panel.add()` 会先清空所有 `vrtweak_*` 物体**（清上一次会话的残留）：`session._begin` 里必须
  **先 `panel.add(context)` 再 `overlay.add(context)`**。顺序反了会把刚建好的刷子球 / 刷子环 /
  选中高亮全删掉，`overlay._prune()` 随后把它们置 None，笔尖上什么都不显示（0.0.4 踩过）。
- **action 只创建一次**（`xr/actions.py`）：同名 action 重复创建会让会话直接启动失败。
- **左手系镜像**：面板文字镜像 / 法线方向反了，都是坐标系手性造成的，改朝向先看 `ui/panel.py`
  里长轴与法线的推导，别只在单块面板上调。
- **bmesh 与 UI 状态**：所有几何写入走 `core/mesh.py`，撤销栈（`core/undo.py`）存的是 bmesh
  坐标快照；绕过 `core/mesh.py` 直接改 `bm.verts` 会导致撤销错位。
- **扳机一个键干两件事**：`core/session.py` 的 `_update_brush_toggle()` 用滞回阈值
  （`BRUSH_TAP_ON=0.70` / `BRUSH_TAP_OFF=0.35`，0.30 s 内按下再松开算一次 tap，两次 tap 间隔
  ≤0.40 s 才算双击，即 `BRUSH_LATCH_GAP`）判定开 / 关；常开后按住超过 `BRUSH_DIAL_DELAY`
  才进调半径（`_dial_radius()`，3→20 mm 线性、0.5 mm 吸附）。**调半径期间不动作**，否则半径
  变大时会顺着笔尖刷出一片；改这几个常量前先跑 `tests/latch_logic_test.py`（需要 Blender）。
- **笔刷三模式**（R3 循环，`BRUSH_MODES`）：`select` / `push` / `bump`。**鼓和吸是同一个模式**：
  `core/mesh.py` 的 `Sculpt.bump()` 用笔尖在表面哪一侧（命中顶点质心 + 平均法线的带符号距离）决定
  `+/-`，中间留 `radius * 0.4` 的死区防止贴面抖动，`sign` 存在 `Sculpt.sign` 上喂给 HUD。不要再退回
  “两个独立模式”，也不要把左扳机做成反向修饰键（都试过，用户否掉：吸无法操作 / 多一个要切的东西）。
  ui/ 不能 import core/，所以 `ui/overlay.py` 的 `_BRUSH_MODE_TEXT` 是同一组文案的第二份拷贝，改一处
  必须改另一处。`push` 模式在 `ui/overlay.py` 里显示刮刀（`_new_blade` 刀面 + `_new_blade_edge`
  刃口，跟随 `controller_grip_rotation_get` 的朝向，取不到姿态时退回 tip→grip 方向），尺寸常量是
  `_BLADE_WIDTH` / `_BLADE_LENGTH` / `_BLADE_THICKNESS`。**刮刀做成了有厚度的板子**：单张平面在
  侧视时看不见，真机反馈过“没看到刮刀”。
- **雕塑必须用世界坐标**：笔尖 `tip` 是世界坐标，`Sculpt` 里的 KDTree / 静息位置也必须是世界坐标
  （`matrix_world @ v.co`），写回时用**完整 4×4 的 `matrix_world.inverted()`**（只取 3×3 会漏掉物体
  位移，网格整体偏移一个 location）。0.0.4 踩过：在原点建的测试全过，真机网格不在原点时三种雕塑
  全都“没反应”。`tests/sculpt_test.py` 的 `moved_object_test()` 专门盯这个。
- **粗网格也要能咬住**：`Sculpt._hits()` 在球内一个顶点都没有时，退回到“3 个半径内最近的顶点”
  （权重 0.5）。低模上 3 mm 的球本来就圈不到任何顶点，没有这个兜底，用户看到的就是“什么都没发生”。
- **雕塑笔画 = 一步撤销**：`core/mesh.py` 的 `Sculpt` 在笔画开始时快照顶点，`session._end_sculpt()`
  在关笔刷 / 换模式时把快照交给 `undo.push_base()`。每帧只写球内顶点（`brush_weight()` 衰减），
  法线方向用 `bm.normal_update()` 取当前法线；**别在 20 Hz 里重建整棵 KDTree**（只在笔画开始时建）。
  改完跑 `tests/sculpt_test.py`（需要 Blender）。
- **别用 PowerShell 批量改源码**：`Get-Content | -replace | Set-Content -Encoding utf8` 会把
  中文串写坏（读成 ANSI 再写成 UTF-8），出现 `unterminated string literal`，还会留下 UTF-8 BOM。
  改文件只用编辑工具（BOM 用 Python 脚本剥）。
- **无头模式没有 XR**：`tests/headless_api_test.py` 只测 `api.py` 暴露的编辑/数学路径，
  手柄行为和面板渲染必须真机验证。

---

## 7. 版本与发版（需用户明确授权）

只有用户说"发版 / 升到 x.y.z"时才执行，顺序固定：

1. 确认功能改动已全部落地、工作区自检通过。
2. 改 `blender_manifest.toml` 的 `version`。
3. 改 `README.md` 的"更新日志"（新增段落，不覆盖历史）。
4. `blender --command extension build --source-dir . --output-dir dist`。
5. 把产物路径告诉用户；**提交由用户自己做**。

`dist/` 里可能残留旧版本 zip（旧目录结构打出来的），不要拿它当"当前代码"的证据。

**打包前必须先把 `dist/` 清空**：`--output-dir dist` 指向源目录内部，builder 不会排除它，
`dist/` 里已有的旧 zip 会被打进新包里（2026-12 踩过：产出的 zip 里躺着 `dist/*.zip`）。
正确顺序是先把旧 zip 移到备份处，再 build，让 `dist/` 里只剩刚生成的那一个。

---

## 8. 沟通约定

- 用中文回复。
- 不确定就问，尤其是：要不要升版本、要不要动交互默认值、要不要改目录划分。
- 不夸大：没验证就说没验证；猜测要标明是猜测。
