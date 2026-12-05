# CLAUDE.md — FistAlarm 编码约定

> 本文件在每次会话自动加载。写代码前必须遵守。
> 冲突时优先级:**用户显式指令 > 本文件 > Skill > 默认行为**。
> 本文件随公开仓库分发:**禁止写入本机路径、账号、密钥、公司内部信息**。

---

## 0. 项目事实（写代码前的地基，不要臆测）

- **项目**:`FistAlarm` —— Windows 桌面闹钟。到点后屏幕被一只拳头砸碎,碎片飞散,再浮现提醒文字。
- **技术栈**:Python 3.11+(用到 `StrEnum`),UI 用 **pywebview**(Windows 上走系统自带 WebView2),托盘用 pystray,截屏用 mss。
- **交付形态**:一个 exe,PyInstaller 打包,靠启动参数区分「托盘常驻」与「动画播放」两种模式。
- **分层**:逻辑层(`models / schedule / store / capture / player / runner`)与界面层(`ui/`、`strike_player`、`tray`)分开。
  - **逻辑层禁止导入 pywebview / pystray / mss 之外的 UI 依赖**,也禁止导入 `ui/`——这样跑测试不需要装 UI 依赖。
  - 副作用(截屏、起进程、取当前时间)一律通过 `RunnerHooks` 注入,便于测试。
- **时间处理**:只用**对表**(拿系统时钟比较),不用 `sleep` 累计计时——否则电脑睡眠唤醒后会漏掉闹钟。
- **数据位置**:`%APPDATA%\FistAlarm\`(闹钟 json、日志、截图)。**不要写进仓库目录**。
- **换机器/新环境**:先按 [docs/开发环境.md](docs/开发环境.md) 补齐依赖、跑验证命令,再改代码。

---

## 1. Skill 路由（动手前先匹配）

> 下面这些 Skill 是**本机可选的工具集**,不随仓库分发。换机器没装时,
> 按对应流程手工做一遍即可,不要因为缺 Skill 就跳过步骤。

| 任务类型 | 必须先加载的 Skill |
|----------|-------------------|
| 需求/方案发散 | `brainstorming` |
| 多步任务规划 | `writing-plans` |
| 实现功能/修复前 | `test-driven-development` |
| 修 Bug / 测试失败 | `systematic-debugging`(**禁止凭直觉猜修**) |
| 界面改动 | `frontend-polish` 或 `design-taste-frontend` |
| 声称"完成"前 | `verification-before-completion` |

---

## 2. 红线（违反即返工）

1. ❌ 逻辑层导入 `ui/`、`webview`、`pystray`。
2. ❌ 调度逻辑改了却没有对应单测(时间计算是本项目最易错处,必须覆盖边界)。
3. ❌ 用 `sleep` 累计计时代替对表。
4. ❌ 声称"完成/通过"却未实际运行 `python -m pytest tests/ -q`。
5. ❌ 屏幕上的提醒文案写成英文(本项目面向中文用户)。
6. ❌ 新增第三方依赖未同步进 `requirements.txt` 与 `pyproject.toml`。
7. ❌ 硬编码颜色/字号写死在 Python 里——界面样式集中在 `ui/*.html` 顶部的 CSS 变量。
8. ❌ 把运行时产物(日志、截图、alarms.json)提交进仓库。

---

## 3. Git

- 这是**个人项目**,与他人协作无关。可直接在 `master` 提交,但仍建议按功能开分支。
- Commit 用 Conventional Commits:`<type>(<scope>): <中文描述>`。
- **不要**把本项目的任何东西提交进公司仓库。
- 仅在用户明确要求时才 commit/push。
- **提交/推送/合并前先想一遍敏感内容**:带用户名的本机路径、令牌、密钥、公司内部信息,
  一律不进公开仓库。本机 `.claude/hooks/sensitive_check.py` 会在这三个动作前自动拦截并列出位置;
  确认是误报时,命令前加 `FISTALARM_SKIP_SENSITIVE_CHECK=1` 放行。
- **敏感检查的源文件在 `tools/claude-hooks/`**,本机 `.claude/hooks/` 那份是安装出来的副本。
  改规则要改源文件,然后跑 `python tools/claude-hooks/install.py` 重新安装;不要直接改副本。
- **公司域名、内部系统名这类规则不在源码里**——它们写在本机 `.claude/sensitive-rules.json`
  (已被 `.gitignore` 排除)。源码只放通用规则,因为源码本身是公开的。

---

## 4. 完工前验证

```bash
# 以下命令都在仓库根目录执行
python -m pytest tests/ -q     # 必须实际运行并贴出结果
python -m fistalarm --test     # 改了动画/播放器时,人工看一次效果
```

- 动画效果属于视觉产物,**不能只靠退出码声称"效果正常"**——退出码 0 只能说明窗口开过、正常关闭,说明不了画面。
- 报告结果如实:测试失败就说失败并贴输出。

---

## 5. 决策留痕

触发条件同既有约定(用户拍板、否掉方案、外部限制改做法、AI 独自取舍)。落点:
`docs/决策记录-MMDD.md`(本项目不用 `_private` 目录——整个仓库都是私人的,没有"不得合入 master"的边界问题)。

只记**为什么这么定、代价是什么**,每条标明是用户判断还是 AI 判断。
