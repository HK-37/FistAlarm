# 设计：多屏全覆盖 + 图片/视频提醒

- **日期**：2026-12-02
- **状态**：设计已确认，待出实施计划
- **相关决策**：[决策记录-1202.md](../../决策记录-1202.md)

两个需求互相独立，分两期做，**先做多屏**（改动小、风险低），再做图片/视频。

---

## 现状（写设计时查到的）

| 事实 | 出处 |
|---|---|
| 只截主屏 | `fistalarm/capture.py` 的 `capture_primary_screen` 写死 `monitors[1]` |
| 播放器只开一个全屏窗口 | `fistalarm/strike_player.py` 的 `play()` |
| 文字出现时机写死：拳头收回一半时 | `fistalarm/ui/strike.html` 的 `frame()` 里的 `noticeAt` |
| 托盘和播放器靠退出码通信（0 关闭 / 2 贪睡） | `fistalarm/player.py` 文件头 |
| pywebview 能列出所有屏，`create_window` 支持 `screen=` 参数；全屏会铺满窗口所在的那块屏 | `webview/__init__.py` 的 `screens()`；`webview/platforms/winforms.py` 的 `toggle_fullscreen` |
| 本机两块屏：`1920x1200 at 0,0`（主）和 `2560x1440 at 1920,0` | 2026-12-02 实测 `webview.screens` 与 `mss.monitors` |

---

## 第一期：多屏全覆盖

### 行为

- 到点时，**每块屏各截一张图**，每块屏各开一个全屏窗口，各自播放拳头砸屏。
- **主屏**：和现在一样，显示文字和「关闭」按钮。
- **副屏**：碎完后显示同样的文字，**不带按钮**。
- 在任意一块屏上点关闭或按 Esc，所有屏一起关闭，退出码按现有约定返回。
- 某块屏截图失败时，只有这块屏降级成纯黑，其他屏照常。
- 只接了一块屏时，行为和现在完全一样。

### 结构

1. **`capture.py`**：新增 `capture_all_screens(dest_dir) -> list[ScreenShot]`。
   - `ScreenShot` 包含 `left, top, width, height, is_primary, path`；截图失败时 `path=None`。
   - 原来的 `capture_primary_screen` 保留，`--test` 等调用方逐步迁移。
2. **配对逻辑（纯函数，放逻辑层，新建 `fistalarm/screens.py`）**：`pair_screens(shots, windows)`。
   - 截图库（mss）返回的是物理像素，pywebview 返回的坐标可能经过缩放，所以**不按坐标精确匹配**。
   - 规则：两边都按（左上角 x，y）排序后，按顺序一一配对。主屏以截图库的 `is_primary` 为准。
   - 两边屏幕数量对不上（例如截图时刚拔掉一块屏）→ 只开主屏，记一条日志。
3. **播放计划文件**：屏一多，命令行参数会越来越长，改成托盘端写一份 JSON，播放器读取。
   - 逻辑层新增 `StrikePlan` 数据类（放 `player.py`），字段包括：`message`、`hold_seconds`、`screens`（每块屏的截图路径、是否主屏），第二期再加素材相关字段。
   - 文件写到 `%APPDATA%\FistAlarm\shots\plan-<时间>.json`，命令行改为 `--strike-plan <路径>`。
   - 旧的 `--strike "文字" --shot 图` 保留，供手动调试，内部转换成单屏计划。
4. **`strike_player.py`**：读取计划，每块屏 `create_window(screen=..., fullscreen=True)` 开一个窗口，注入时额外传 `role`（`primary` / `secondary`）。
   - 任一窗口调用 `close_window` → 销毁所有窗口。
5. **`strike.html`**：`__fistalarm_init` 增加 `role` 参数，副屏隐藏按钮区。
6. **`runner.py`**：`RunnerHooks.capture_screen` 换成 `capture_screens`，`_fire` 改为拼 `StrikePlan` 再交给播放器。托盘的「试播」走同一条路径。

---

## 第二期：图片/视频提醒

### 行为

每条闹钟新增**提醒方式**：碎屏动画（默认，和现在一样）/ 图片 / 视频。选了图片或视频的闹钟**不播拳头**，直接全屏展示素材。

| 设置项 | 图片 | 视频 |
|---|---|---|
| 文字出现时机 | 立即 / 延迟 N 秒（默认延迟 2 秒） | 立即 / 延迟 N 秒 / 播完后（默认播完后） |
| N 的范围 | 0–60 秒 | 0–60 秒 |
| 声音 | — | 默认有声，可勾选静音 |
| 播完以后 | — | 停在最后一帧，不循环 |

- **文字样式**：居中显示，同时整屏轻度变暗（加一层半透明黑色遮罩）。「关闭」按钮的位置不变。遮罩颜色写进 `strike.html` 顶部的 CSS 变量。
- **碎屏模式的文字时机不变**（仍然是拳头收回后出现），时机选项只对图片/视频生效。
- **多屏**：素材只在主屏播放，避免多块屏的声音叠在一起；副屏显示黑底加文字，出现时机跟主屏一致。
  - 「播完后」出文字时，副屏自己不知道视频什么时候结束：主屏页面在显示文字时调用 `api.notice_shown()`，Python 端再通知其他窗口一起显示。
- **格式**：图片 jpg / jpeg / png / gif / webp；视频 mp4 / webm。这些格式浏览器内核自带支持，**不新增第三方依赖**。
- **大小上限**：单个文件 500 MB，超过就在管理界面直接提示，不拷贝。

### 素材文件管理（新建 `fistalarm/media.py`，逻辑层）

- 在管理界面选好文件后，立即拷贝到 `%APPDATA%\FistAlarm\media\`，用随机文件名加原扩展名，闹钟里只记这个文件名。
- **清理方式**：管理窗口每次保存或删除闹钟后，扫描 `media\` 目录，删掉没有被任何闹钟引用的文件。这样换素材、删闹钟、选了文件又取消，都不会留下垃圾文件，也不需要逐个场景写删除逻辑。
- 函数：`import_media(src, media_dir) -> 文件名`、`media_kind(文件名) -> image|video|None`、`collect_garbage(media_dir, 引用到的文件名集合) -> 删掉的文件列表`。

### 数据结构（`models.py` 的 `Alarm`）

新增字段（都有默认值，旧的 alarms.json 读进来等于「碎屏动画」，不受影响）：

| 字段 | 类型 | 默认 |
|---|---|---|
| `mode` | `StrikeMode`：`shatter` / `image` / `video` | `shatter` |
| `media_file` | `str \| None`（media 目录里的文件名） | `None` |
| `text_timing` | `TextTiming`：`immediate` / `delay` / `after_video` | 按 mode 决定，见上表 |
| `text_delay_seconds` | `float` | `2.0` |
| `muted` | `bool` | `False` |

校验（`__post_init__`）：图片/视频模式必须有 `media_file`；`after_video` 只能配视频；延迟秒数必须在 0–60 之间；`media_file` 的扩展名必须和 mode 一致。

### 降级

| 情况 | 处理 |
|---|---|
| 到点时素材文件不存在 | 托盘端改用碎屏动画（照常截屏），写日志 |
| 页面里图片/视频加载或播放出错 | 页面直接在黑底上显示文字和按钮，回传日志 |
| 视频有声自动播放被拦截 | 见下方「风险 1」 |

原则：**素材出问题不能导致闹钟不响**。

### 管理界面（`ui/manager.html` + `ui/manager.py`）

编辑表单的「备注」下方新增一块：

```
提醒方式：(●) 碎屏动画  ( ) 图片  ( ) 视频
素材：    [选择文件…]  已选：xxx.mp4
文字出现：( ) 立即  ( ) 延迟 [2] 秒  (●) 视频播完后
          [ ] 静音
```

- 选「碎屏动画」时，素材区整块隐藏。
- 选「图片」时，「视频播完后」和「静音」隐藏。
- 选文件用 pywebview 自带的文件选择框（`window.create_file_dialog`，已确认存在），带格式过滤。
- 闹钟列表的备注列旁边，用一个小标记显示提醒方式。

---

## 先做小实验确认的风险

1. **视频有声自动播放**：浏览器内核默认不允许「用户没点击就带声音播放」，WebView2 会不会拦截**还没验证**。
   - 如果会拦截：推测可以通过环境变量 `WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS=--autoplay-policy=no-user-gesture-required` 放开（**推测，需实测**）。
   - 如果放不开：退一步，静音开播，同时在画面上提示「点击开声音」。
   - 第二期的第一步就做这个实验，结论写进决策记录。
2. **截图和窗口对错屏**：只要有一块屏开了非 100% 缩放，物理像素和缩放后的坐标就不一样。配对按排序顺序进行，不按坐标匹配；单测覆盖「两屏不同缩放」「副屏在主屏左边（x 为负）」「上下排列」这几种情况。本机两块屏都是 100% 缩放，测不出差异，需要你在不同缩放下实测一次。
3. **多窗口同时开**：一个进程里开多个 WebView2 窗口，启动会不会更慢、窗口会不会抢焦点导致 Esc 失灵，需要实测，并参考 `player.log` 里各节点的耗时。

---

## 测试

**单测（`python -m pytest tests/ -q`）**

- `test_screens.py`：配对逻辑，包括单屏、双屏、副屏 x 为负、上下排列、数量对不上时退回主屏。
- `test_player.py`：`StrikePlan` 的序列化和读回；`--strike-plan` 命令拼装。
- `test_models.py` / `test_store.py`：新字段的读写；旧 alarms.json（没有新字段）读进来是碎屏模式；各条校验规则。
- `test_media.py`：拷贝、扩展名识别、超出大小上限、清理不再引用的文件（用 pytest 的临时目录，不碰真实 APPDATA）。
- `test_runner.py`：素材缺失时退回碎屏动画；多屏时计划里屏幕数正确；截图失败的那块屏 `path=None`。

**人工检查（画面效果，退出码说明不了问题）**

- 双屏：`python -m fistalarm --test`，看两块屏是否都砸、副屏有没有按钮、在副屏按 Esc 能不能全部关掉。
- 图片和视频闹钟各建一条，把时间设成一分钟后，看文字时机、声音、停在最后一帧、变暗遮罩是否符合预期。

---

## 本次不做

- 管理界面里「按某条闹钟预览」的按钮（现在的「试播」只播碎屏动画）。如需要，单独再提。
- 让用户指定副屏行为（例如只覆盖主屏）。默认全覆盖，暂不做开关。
- 视频循环播放、音量调节。

## 版本号

第一期完成后升到 0.4.0，第二期完成后升到 0.5.0（AI 判断：两期各自可以独立发布）。
