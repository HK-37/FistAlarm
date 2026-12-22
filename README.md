# FistAlarm — 拳头闹钟

> 桌面「久坐提醒 / 闹钟」(Windows / macOS)。到点后屏幕会被一只拳头砸碎,碎片飞散,再浮现提醒文字——用一记"实感冲击"提醒你起来活动,而不是温吞吞弹个框。

```
    拳头砸入  →  冲击波 + 裂纹蔓延  →  截图像玻璃一样碎成多边形掉落  →  显示提醒
```

## 特性

- **真的砸碎你的屏幕**——触发时先给桌面截一张图,然后把这张图当玻璃砸碎。看起来就是屏幕被击穿,不是弹个对话框。
- **两类提醒方式**:
  - **固定时间点**——每天 / 工作日 / 自选星期 / 仅一次。
  - **每隔一段时间(久坐提醒)**——从一个开始时间起,每隔 N 分钟提醒一次,可设结束时间(当天到点停、次日再来)。
- **对表计时,不靠 sleep**——电脑睡眠唤醒后不会漏掉闹钟。
- **扩展屏全覆盖**——接了几块显示器就开几个全屏窗口,每块屏各自截图、各自被砸碎。提醒文字每块屏都显示,「知道了」按钮只在主屏;在任意一块屏按 Esc,所有屏一起关闭。
- **可以换成自己的图片/视频**——每条闹钟可单独选「碎屏动画 / 图片 / 视频」。选了素材就不播拳头,直接全屏展示素材,文字可设为立即出现、延迟 N 秒出现,或视频播完后出现(视频默认有声,可勾静音;播完停在最后一帧)。素材文件会拷一份进数据目录,原文件挪走了也照样能播;素材丢了自动退回碎屏动画,闹钟照样响。
- **提醒文案、拳头停留时长都可配**——在管理界面里改,改完即时生效。
- **截图失败也能响**——全屏独占程序等场景截不到图时,自动降级为纯黑背景,提醒照常。
- **托盘常驻**——托盘菜单能看"接下来要响的几条"、开管理界面、试播。
- **自动更新**——启动后和之后每天自动在后台查一次 GitHub 上有没有新版本;有就静默下好,托盘菜单里出现「重启并更新」,点一下确认即完成替换并重启,不用去网页下载。自动检查本身不会重启程序。托盘菜单手动点"检查更新"时,有新版会直接问"是否现在下载并自动更新"。
- **开机自启**——管理界面一个勾选框,勾上即登记开机启动(Windows 写当前用户注册表 Run 键,macOS 写 LaunchAgent),开机自动常驻托盘;取消即删除。不需要管理员权限。
- **Windows / macOS 双平台**——Windows 是一个 exe 两种模式;macOS 是一个 `.app`,支持 Apple Silicon 与 Intel。

## 安装与运行

### 方式一:直接用打包好的安装包

**Windows**:从 [Releases](../../releases) 下载 `FistAlarm.exe`,双击即可。托盘出现拳头图标后,右键 → 闹钟管理。

Windows 上需要 WebView2 运行时——Win11 自带;Win10 若缺失,装一次
[Microsoft Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/) 即可。

**macOS**(最低 macOS 13):
- Apple Silicon 下载 `FistAlarm-macOS-arm64.zip`,Intel 下载 `FistAlarm-macOS-x64.zip`。
- 解压得到 `FistAlarm.app`,拖进「应用程序」。
- 本程序**没有 Apple 开发者签名**。首次打开请右键 →「打开」,或到「系统设置 → 隐私与安全性」里点「仍要打开」。
- 首次触发提醒(或试播)时,系统会要求授予「屏幕录制」权限:到「系统设置 → 隐私与安全性 → 屏幕录制」勾选 FistAlarm,然后**重启程序**。没授权时会退回纯黑背景,提醒照常响。
- 从 v0.7.3 起安装包用固定的自签名证书签名,升级后屏幕录制授权会保留,不用每次重新勾选。
  从更早版本(ad-hoc 签名)升级到 v0.7.3 时需要再授权一次,之后升级不再需要。
- 菜单栏出现拳头图标后,点击 →「闹钟管理…」。

### 方式二:从源码运行

需要 Python 3.11+(用到 `StrEnum`)。

完整的环境清单(依赖、验证命令、换机器要搬什么)见 [docs/开发环境.md](docs/开发环境.md)。

```bash
python -m pip install -r requirements.txt

# 托盘常驻(日常用这个)
python -m fistalarm

# 立刻试播一次动画
python -m fistalarm --test

# 命令行管理(调试用)
python -m fistalarm --list
python -m fistalarm --add 09:00 --message "开晨会"

# 检查一次更新,结果写入 tray.log(排查检查更新问题用)
python -m fistalarm --check-update
```

### 自己打包

**Windows**:

```bash
python -m pip install pyinstaller
python -m PyInstaller FistAlarm.spec --noconfirm
# 产物:dist/FistAlarm.exe
```

**macOS**(双架构):

```bash
python -m pip install -r requirements-dev.txt

# 只打当前架构
python tools/build_macos.py

# 两个架构都打(需要另一个 x86_64 的 Python 环境,见 docs/开发环境.md)
python tools/build_macos.py --all --x64-python /path/to/x64-venv/bin/python
# 产物:dist/FistAlarm-macOS-arm64.zip、dist/FistAlarm-macOS-x64.zip
```

## 数据与日志

Windows 的数据目录是 `%APPDATA%\FistAlarm\`;macOS 是 `~/Library/Application Support/FistAlarm/`。里面放的东西一样:

| 内容 | 文件名 |
|------|--------|
| 闹钟列表 | `alarms.json` |
| 播放日志 | `player.log` |
| 托盘日志(检查更新等) | `tray.log` |
| 下载好的新版(临时) | `update/`(装完或下次启动自动清掉) |
| 截图缓存 | `shots/` |
| 闹钟用的图片/视频 | `media/`(没有闹钟引用的文件会在保存时自动清掉) |

`alarms.json` 是可读的 JSON,可以直接手改。文件损坏时程序不会静默覆盖,而是改名成
`alarms.json.bak-<时间戳>` 保留下来,再以空列表启动——闹钟不会因为一次解析错误就永久消失。

## 结构

```
fistalarm/
├── models.py         闹钟的数据结构(不含计算)
├── schedule.py       纯计算:下一次什么时候响(整个程序最容易出错的地方)
├── store.py          持久化:原子写 + 坏文件备份 + 全局配置(默认文案/停留时长)
├── capture.py        截屏(唯一依赖 mss 的地方,每块屏各截一张,失败要能降级)
├── screens.py        多屏配对:截图和窗口按位置排序后一一对应(纯计算)
├── media.py          用户素材:拷进数据目录、识别格式、清理没人用的文件
├── player.py         播放计划(StrikePlan)+ 拉起播放器子进程 / 管理窗口子进程,读退出码
├── runner.py         编排:对表 → 拼播放计划(截图或素材)→ 播放
├── tray.py           托盘常驻(后台线程跑调度,文件变了就重新读盘)
├── updater.py        检查更新(读 GitHub releases/latest 的跳转地址,和本地版本比较)+ 下载新版 exe
├── installer.py      自动替换:拉起新版进程,等旧进程退出后换掉 exe / .app 并重启
├── dialog.py         跨平台消息框(Windows MessageBoxW / macOS NSAlert)
├── strike_player.py  播放器:每块屏一个全屏窗口 + WebView2,任一屏关闭即全部关闭
├── procutil.py       进程工具:单实例锁等
├── autostart.py      开机自启(Windows 注册表 Run 键 / macOS LaunchAgent)
├── paths.py          资源路径(兼容源码运行与 PyInstaller 打包)
├── ui/
│   ├── strike.html     提醒页面:碎屏动画(Voronoi 切割 + Canvas)/ 图片 / 视频
│   ├── manager.py      管理窗口的 Python 侧(独立进程)
│   └── manager.html    管理页面
│   └── assets/fist.png 拳头素材
└── __main__.py       入口:按参数分发(托盘 / --strike-plan 按计划播放 / --strike 手动调试 / --manage 管理)
```

**分层原则**:`models / schedule / store / capture / player / runner` 是逻辑层,
不导入 `ui/` 与 pywebview。所以跑测试不需要装 UI 依赖。

**为什么管理窗口和动画都是独立子进程**:pywebview 的 GUI 事件循环必须独占主线程,
在托盘进程里直接开窗会和 pystray 的事件循环抢消息泵而死锁。拆成子进程后互不干扰,
子进程退出即被系统回收。

## 测试

```bash
python -m pytest tests/ -q
```

366 个用例,覆盖跨日、跨周(周末跳过)、月末、年末、间隔模式各种边界、单次闹钟生命周期、
截图失败降级、同分钟内不重复触发、多进程共享文件不互相覆盖、检查更新的版本比较与提醒规则、
自动下载的校验与替换流程(等旧进程退出、失败回滚到旧版)、开机自启开关等。

动画是视觉产物,靠 `--test` 人工验收,不适合断言。

## 开发提示

- 动画页支持 `?debug` 参数,会出现"重播 / 跳到结尾"按钮,便于反复调效果。
- 改动画时优先调 `ui/strike.html` 顶部的 `cfg`(碎片密度、屏震强度)与 `T`(时序)。
- `player.log` 记录了每次播放各节点的耗时,排查"卡顿"时看它。

## 发布新版本

打包和上传由 GitHub Actions 完成([.github/workflows/release.yml](.github/workflows/release.yml)),
不需要本机有 Windows 或 Mac:

1. 改 `fistalarm/__init__.py` 里的 `__version__`(版本号只在这一处写,`pyproject.toml` 自动读取)
2. `python -m pytest tests/ -q` 全部通过;改了动画/播放器的,在对应平台真机上 `--test` 看一眼
3. 提交,打 tag 并推送:`git tag -a vX.Y.Z -m "一句话说明"` → `git push origin master vX.Y.Z`
   (tag 注释的这句话会成为 Release 标题「拳头闹钟 vX.Y.Z —— 一句话说明」)

推送 tag 后工作流自动:核对 tag 与 `__version__` 一致 → Windows / macOS 各跑一遍测试 →
三个平台分别打包 → 建草稿 Release、上传全部安装包 → 转正式并设为 Latest。
任何一步失败,Release 都停留在草稿或根本不创建,用户看不到这个版本。

已推送的 tag 想重新发布,可在 Actions 页面手动运行「发布」工作流,填入 tag。

tag 必须是 `v` 加纯数字(如 `v0.7.1`)。不要标 Pre-release:GitHub 不把预发布版当作"最新版",用户就收不到提醒。

资产名是自动更新的契约(客户端按 `releases/latest/download/<资产名>` 取文件),不能改:

- Windows:`FistAlarm.exe`(老版本客户端只认这个名字)
- macOS Apple Silicon:`FistAlarm-macOS-arm64.zip`
- macOS Intel:`FistAlarm-macOS-x64.zip`(在 Apple Silicon 构建机上交叉打包;这一步失败不阻断发布)

客户端发现新版本后,会先确认新版本里有**本平台**的安装包,没有就当作已是最新——
某个平台晚发或打包失败,这个平台的用户不会看到一个永远下载失败的更新提示。

本机手动打包(调试用)见上文「自己打包」。

检查更新只访问 `https://github.com/HK-37/FistAlarm/releases/...` 下的跳转地址和安装包,不上传任何闹钟数据。

## 素材说明

`fistalarm/ui/assets/fist.png` 的拳头图由 AI 生成。你可以换成任意等价的透明背景 PNG
(替换这个文件即可),动画会自动使用;文件缺失时回退为代码绘制的矢量拳头。

## License

[MIT](LICENSE) © 2026 HK-37
