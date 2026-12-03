# MAautodori

MAautodori 是一个面向《BanG Dream! 少女乐团派对！》简中服的 MuMu 单人自动化工具。可以启动游戏并处理常见的登录后弹窗、自动打歌清火，以及领取每日免费演出招募。本项目的自动演出范围限于单人模式，协力等多人入口未接入。

> **使用声明**
>
> 本项目为第三方工具。使用本工具产生的后果由使用者自行承担。

## Windows 便携包

[在 GitHub Releases 下载 Windows x64 便携包](https://github.com/Evan-Fantasque/MAautodori/releases/latest)

使用 Windows x64。将便携 ZIP 完整解压到一个目录，双击 `mxu.exe`。便携包内含 Python、Agent 依赖、OCR 和触控组件。MuMu 和游戏需自行安装，并先在游戏中完成登录。打歌时可自动从 Bestdori 获取原始谱面并在本地解析。

### 从 GitHub 更新

在客户端「设置 → 更新」选择正式版或公测版，再点「检查更新」。支持更新索引的客户端会比较已安装文件，并从完整 ZIP 按需下载有变化的程序文件。分段更新不可用时自动使用完整包。请在任务完成后安装，安装完成后点「立即重启」。任务配置、手动谱面和打歌记录保存在 `config/`、`charts/` 和 `data/`。

新版客户端在更新完成前会检查目标便携包的框架、OCR 和 Agent 是否能正常启动。自检失败会恢复旧版本。旧客户端升级到包含此功能的版本后，从下一次更新起启用自检。

v1.5.0 和 v1.5.1 可通过客户端完整包更新启用新的更新方式。更早的版本可以关闭 MXU，手动用新包覆盖程序文件，并保留上述三个用户目录。发布页的 `.update-index.json.gz` 由客户端自动读取，手动安装时下载 ZIP 即可。

如果系统缺少运行库，请分别安装 [Edge WebView2 Runtime](https://developer.microsoft.com/microsoft-edge/webview2/#download-section) 和 [Visual C++ x64 运行库](https://learn.microsoft.com/cpp/windows/latest-supported-vc-redist)。

### 日志与故障反馈

便携包默认保留 `debug/` 下的任务日志、警告和失败截图。排查触控问题时，可以关闭 MXU，再从包目录的 PowerShell 运行 `$env:MAAUTODORI_DEBUG_LOGS = '1'` 和 `.\mxu.exe`，为本次启动启用详细诊断。`debug/play-runs/` 保留最近 20 场的诊断，每份最多 32 KB，包含曲目、触控链路、首音和输入时序。能读到结算时，同一份文件会附上判定统计。

## 从 MuMu 启动到单人演出准备

1. 在 MXU 的空配置中使用「启动模拟器到一键每日」预设。它会依次添加「启动游戏到主菜单」和「每日清火＋免费三抽」。
2. 第一次先手动打开 MuMu。在这份 MXU 配置中选择「模拟器」和「简中服」，选中并保存实际要使用的 MuMu 设备。
3. 在同一配置里添加「前置程序」，选择 MuMu 安装目录下的 `nx_main\MuMuManager.exe`。填入 `control -v 0 launch`，把 `0` 改成实际实例编号，启用「等待退出」。下次点「开始任务」，MXU 会先启动 MuMu，再连接设备并运行任务。

如果只想导航到开打前，可在任务列表中依次添加「启动游戏到主菜单」和「单人演出准备（停在开打前）」，再选择单人模式。

## 任务列表

| 任务 | 用途 |
| --- | --- |
| 启动游戏到主菜单 | 游戏已在前台时直接尝试回主页，否则启动简中服。处理已识别的弹窗，有菜单时使用「主页」，也可沿已识别的返回箭头逐级返回。找不到入口时停止，遇到需要登录的提示时关闭游戏并停止。 |
| 单人演出准备（停在开打前） | 从主菜单进入自由演出、挑战演出或舞台挑战。自由演出和舞台挑战停在开打前的准备页，挑战演出停在挑战点数确认处。 |
| 自由演出（单曲） | 可以指定曲目和难度，从普通自由演出自动选歌。曲目留空时，从「选择乐队」页按当前曲目和难度打一场。开始前请关闭游戏内「自动演出」，并检查用火设定。 |
| 演出预先设置 | 保存自由演出的 0～3 火档位，并确认自动演出与演奏模式关闭。 |
| 指定谱面直接演出 | 从已选好的普通自由演出编队页开打，核对曲目、难度和用火预览后停在结算。 |
| 更新歌曲列表 | 从 Bestdori 刷新国服目录。核验成功后应用缓存。 |
| 挑战演出 | 活动开放时自动打单人挑战演出。每场核对挑战点数消费，结算后按实际余额决定是否继续。 |
| 舞台挑战（单场） | 可从主菜单进入主舞台或特别舞台，也可接续已选关或已编队的页面。按当前关卡、难度和用火打一场，结算后停在选关页或主页。 |
| 舞台挑战（连续）（可靠性未验证） | 在指定舞台连续打已解锁的「未完成」或「未满星」关卡，最多打到设置的场数。使用当前用火设置。 |
| 每日清火＋免费三抽 | 先清到 0 火，再领取当天剩余的免费演出招募。若已是 0 火、当天尚未完成演出且招募要求先完成演出，会补打一场 0 火自由演出。 |
| 每日清火 | 循环打一首指定歌曲。每场开打前核对用火预览，确认结算后重读火焰余额，读到 0 火结束。 |
| 每日免费招募 | 领取当天剩余的免费次数。游戏要求先完成演出时停下并提示。 |
| 活动免费招募 | 独立扫描活动卡池，默认预览。启用领取时，确认页必须明确说明免费且不会消耗星石。 |
| 领取礼物 | 领取礼物箱中未领取的礼物。 |
| 领取任务奖励 | 优先查看有数字红点的任务，复核不确定的标记。也可选「完整检查」逐类逐页确认。 |
| 自由演出（挖矿） | 从自由演出选曲页开始，按编队页的曲目和难度打歌，保存成绩并回到选曲页循环。可开启演出前火焰检查。 |
| 挖矿（成员小故事） | 按星级预览或阅读未读剧情，运行后恢复筛选。也可允许一轮一次、最多 10 个绿色碎片的普通故事解锁。 |
| 自由演出（未 FC 挖矿）（可靠性未验证） | 从易到难扫描勾选的难度，以 0 火补 Full Combo。所有难度共用总场数上限。 |
| 同名成员技能升级（可靠性未验证） | 默认预览技能经验变化。执行前填写卡面和角色，或打开目标成员的技能练习休息室。素材须显示「相同成员加成」。 |
| 成员练习券预览 | 从已选成员的练习页预览推荐经验与预计等级，随后重置选择。 |
| 3D 演出服饰解锁（可靠性未验证） | 从乐队或服装角色选择页检查指定角色首屏的锁定服装。默认预览，解锁时须指定完整服装名和费用上限。 |
| 米歇尔贴纸交换（可靠性未验证） | 每次最多处理 1 件，默认预览。执行时须指定完整名称，并核对数量、贴纸费用和余额。 |
| 巡回演出（可靠性未验证） | 活动开放时，从巡回演出页面选曲、开始各曲并处理结算。曲名识别区域需按活动页面核对。 |

「每日清火」和「每日清火＋免费三抽」默认选 `SAVIOR OF SONG`（`EXPERT`）。在任务里输入完整曲名或 `#曲目ID`，从下拉框选择难度和常规用火（1、2、3 火，默认 3 火）。「优先10火」默认开启，可用 10 火且余额足够时优先用 10 火。如果结算后重读的余额比 10 火预览高出超过 1 火，本次任务改用常规档。找到选中曲目并核对难度后才会开打。

可以分别添加清火和免费招募来组合日常任务。一键每日包含招募解锁所需的补演出判断。旧配置自定义过难度、用火档或关闭过「优先10火」时，升级后请在新控件里重新选择。

「挑战演出」默认使用当前选中的曲目、`EXPERT` 和 200 点档。可填写完整曲名，选择难度和 200／400／800／1600 点档。「点数不足时」默认停止，也可选择降档下限。开启降档后，余额不够首选档时使用仍付得起的最高档，低于下限即结束。

「舞台挑战（单场）」可以接在设为舞台挑战的「单人演出准备」后面，也可以单独运行。要打指定关卡，可先手动选关并调好用火。开始前请关闭游戏内「自动演出」。默认沿用当前乐队，需要时可启用「舞台推荐编组」。游戏要求更换区域道具时默认停在确认窗口。启用「舞台区域道具」后会采用游戏推荐的摆放。

在 MXU 的「设置 → 任务设置 → 打歌」中可以切换「打歌触控链路」。默认使用带延迟补偿的 EvATive7 Minitouch，也可以选 MaaFramework 控制器。设置用于自由演出、挑战演出、舞台挑战和每日清火。使用 EvATive7 时，请选择 MXU 自动识别的 MuMu 实例，以便读取模拟器画面。

开演前会检查左下角的演奏模式。若开启 3D 演奏或动画 MV，任务会切换到 `OFF`。没有该控件的歌曲可以直接准备，画面无法确认时会停止。

「自由演出（单曲）」与「指定谱面直接演出」提供两项实验性设置，触控随机偏差和避免 Full Combo，默认均关闭。偏差只调整普通点击，保留首音及长条时序。避免 Full Combo 会跳过一个首音之外的独立普通点击。

客户端标题栏可显示国服活动名称和结束倒计时，数据来自 Bestdori。活动任务仍以游戏内页面为准。

## 本地谱面

自由演出单曲、挑战演出和每日清火共用便携包内的国服曲目目录，支持完整曲名、目录里的别名和 `#曲目ID`，例如 `#306` 是 `SAVIOR OF SONG`。同名版本会提示选择 ID，任务开打前会检查所选难度在国服已开放。自由演出优先用游戏内的乐队和对应难度等级筛选，找不到时逐步放宽范围。维护者可在仓库根目录运行 `python tools/update_song_catalog.py` 从 Bestdori 更新目录。

两种触控链路都会在演出准备阶段按曲目 ID 和难度下载简中服原始 BMS。解析成功的文件会缓存 24 小时。下载失败或格式暂不支持时，任务在日志中记录原因，并继续使用 Bestdori 已解析的 JSON。

如需手动指定谱面，在 `mxu.exe` 同级的 `charts/` 放入 `曲目ID-难度.bms`。也接受同名 `.txt`。手动文件优先，文件无法解析时会停止并提示原因。《舞台に立って》EXPERT 的连续滑键修正会在读取匹配的原始 BMS 时自动生效。 [《舞台に立って》EXPERT 简中服原始 BMS](https://bestdori.com/assets/cn/musicscore/musicscore800_rip/792_butai_expert.txt)

开发时也可以在仓库根目录单独下载一张经过验证的 BMS。

```powershell
.\install\.venv\Scripts\python.exe -m tools.fetch_bms 792 expert --output-dir .\install\charts
```

## 本地开发和打包

当前 Windows x64 基准为 MaaFramework `v6.0.0-beta.3`（`MaaFw==6.0.0b3`）和 MXU `v2.11.2`。下载对应版本的 Windows x64 压缩包，将 MaaFramework 解压到 `deps/`，将 MXU 解压到 `deps/mxu/`。安装脚本会读取 `deps/bin/`、`deps/share/MaaAgentBinary/`、`deps/LICENSE.md`、`deps/mxu/mxu.exe` 和 `deps/mxu/LICENSE`。[MaaFramework 下载](https://github.com/MaaXYZ/MaaFramework/releases/tag/v6.0.0-beta.3) · [MXU 下载](https://github.com/MaaXYZ/MXU/releases/tag/v2.11.2)

在仓库根目录执行以下命令。子模块提供简中 OCR 模型，打包脚本会配置模型并生成 `install/`。

```powershell
git submodule update --init --recursive
python -m pip install -r tools/requirements.txt
python tools/install.py v0.0.1-local win x86_64
python -m venv install/.venv
.\install\.venv\Scripts\python.exe -m pip install -r install/requirements.txt
.\install\mxu.exe
```

GitHub Actions 会构建并验证包含 Python 的 Windows x64 便携包。可在 Actions 的 `portable-win-x64` 产物中下载测试包；用于开发的 `MAautodori-win-x86_64` 产物需要在包根目录创建 `.venv` 并安装 `requirements.txt`。[打包工作流](.github/workflows/install.yml)

发布时提交代码，创建并推送对应的 Git 标签，例如 `v1.6.0`。标签决定客户端显示的版本。Actions 会检查资源、构建并验证便携 ZIP、生成通用更新索引，再发布两个文件和根据提交标题生成的更新日志。

发布版使用带 GitHub 更新功能的 MXU 2.11.2。构建使用固定的 MXU 源码提交和本仓库补丁，MXU 仍附带自己的许可证。[MXU 源码](https://github.com/MaaXYZ/MXU/tree/2f309effe43bbf151ef71e10895d461eaaad9201) · [更新补丁](tools/mxu-github-update.patch)

在 Windows x64 上用 Python 3.14.4 执行 `python tools/package_portable.py`，可将生成的 `install/` 打包成 `build/portable/MAautodori-win-x64-<版本>.zip`。

- 任务入口与选项在 [assets/interface.json](assets/interface.json)，游戏流程在 [assets/resource/pipeline/](assets/resource/pipeline/)，Python Agent 在 [agent/](agent/)。
- 修改 Pipeline 或任务配置后，在仓库根目录执行 `npm ci` 和 `npx @nekosu/maa-tools check`。涉及识别或触控时，再在 MuMu 验证实际受影响的步骤。
- 巡回演出沿用旧 Minitouch 流程。Minitouch 文件布局和识别配置见 [Agent 开发指南](agent/ARCHITECTURE_GUIDE.md)。

## 来源和许可证

项目使用 MaaFramework 和 MXU，打歌实现参考 [autodori](https://github.com/EvATive7/autodori)。曲目目录、单人任务和诊断流程参考了 [MaaBanG](https://github.com/hiaatcnd/MaaBanG) 与 [MaaBanGDream](https://github.com/coatcn1/MaaBanGDream)。[Bestdori](https://bestdori.com/) 提供曲目信息和谱面。

本仓库使用 [MIT 许可证](LICENSE)。部分服饰与贴纸识别模板来自 MaaBanG v0.7.15，版权与许可证随模板保留。打包的上游组件许可见包内 `licenses/` 和组件目录。[MaaBanG v0.7.15](https://github.com/hiaatcnd/MaaBanG/tree/v0.7.15)
