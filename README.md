# FishSub

给 **GTA6（Veyra 本地化版）** 用的实时中文字幕工具：电台对白、歌词、路人闲聊、警情通报、电台名，五条字幕叠在游戏画面上。

不装模组、不改游戏文件、不动存档，也不碰联机。原理是抓系统回环音频（loopback），把游戏正在放的声音送去识别，再把中文叠回屏幕上。

> 目前只在 Veyra 本地化版验证过；其他版本能听到声音、库里有对应台词，理论上都能用。

---

## 特性

- **五类字幕独立开关**：歌词 / 电台 / 路人 / 电台名 / 警情面板，各自可关、可单独缩放、单独调色
- **一条一个窗口**：每条字幕独立摆放，Ctrl+F1 里拖动、滚轮缩放，Esc 存盘
- **歌词四行式**：歌名·歌手 / 上一句 / 当前句（高亮）/ 原文 + 下一句
- **警情面板**：状态头、外观与载具、单位部署、最后位置与威胁，最多六行
- **台标自动认**：念出台名就把「这首歌属于哪个台」记下来，下一首同曲也能反查
- **声道自动跟随**：默认跟着系统播放设备走；设备静音或抓不到声音时自动换一路，并记日志
- **资源按需下载**：启动器里逐项自检，缺哪个点【下载】，边下边显示百分比，自动解压到位
- **完全本地**：识别引擎在本机跑，字幕不上传

## 安装

1. 到 [Releases](../../releases) 下载 `FishSub-v*-win64.zip`（含运行时，**不含字幕数据库**）
2. 解压到任意目录，**保持层级**：`FishSub启动器.exe`、`runtime\`、`app\`、`libs\`、`GameSub\` 都在同一层
3. 双击 `FishSub启动器.exe` → 点「启动」→ 状态变成「● 运行中」
4. 进游戏，字幕就出来了
5. 第一次用：游戏里按 `Ctrl+F1`，把五条字幕拖到合适位置，滚轮缩放，`Esc` 保存

想省一步：在启动器里指定 GTA 的启动程序（exe / bat / cmd / lnk），之后点「▶ 启动 GTA」会先起字幕再起游戏。

## 启动后要等一会儿

字幕进程起来之后，还要把字幕库读进内存——电台、路人、歌词各要几秒，警情包大一些。**这几秒里在启动器里改设置（勾选、对齐、颜色、停留时长）是不生效的**，看着像点了没反应，其实是引擎还没就绪。

等启动器状态稳定、日志里出现 worker 那一行之后再调，改一次就记住。急不得，也就几秒到十几秒。

## 快捷键

| 按键 | 作用 |
|---|---|
| `Ctrl+F1` | 编辑布局（拖动 / 滚轮缩放 / Esc 存盘） |
| `Ctrl+F2` | 显示或收起启动器 |
| `Ctrl+Alt+↑↓` | 整体字号微调 |

## 更新记录

### v1.6.16

- **修好了「游戏里没有字幕、日志里却在出字」**：上一版为了让 64 位句柄不截断，给 `_overlay.py` 补了 `restype` 却没补 `argtypes`，`CreateWindowExW` 的 `hInstance` 参数按 32 位转换时抛 `OverflowError`，Overlay 窗口建不出来 → 退回 Tk 窗口 → **独占全屏的游戏里 Tk 窗口根本画不上**。现在 `_overlay.py` 回到 1.6.0 的干净版本，Overlay 正常创建。
- **字幕进程不再反复重启**：打包脚本的排除前缀 `_rel` 把 `libs/scipy/stats/_relative_risk.py` 一起排掉了，引擎每次启动都 `ModuleNotFoundError`，表现为「一直在重复启动程序」。改成精确前缀。
- **worker 的报错不再被吞**：`stderr` 从 `DEVNULL` 改写到 `engine.err`；没下字幕库时 10 分钟内不再反复 spawn。
- **切设备时不再崩**：`stop()` 原来直接 `close()` 正在被 `read()` 的音频流，会把 WASAPI 内部堆写坏（`0xC0000374`）；现在只 `stop_stream()` 打断，`close()` 交给音频线程。
- **编辑面板关掉后日志不再刷 `TclError`**：`tick` 里对着已销毁的窗口调 `deiconify`，现在先判 `winfo_exists()`。
- **`Ctrl+F2` 在改过标题后也能找回启动器**：标题带版本号，精确匹配改成前缀匹配。

### v1.6.5

- **电台 / 路人 / 警情条的字不再随句子长短左右跑**：这几条是居中排的，但一句超过设计整条宽度（1080px）时，代码会把「整条」临时撑宽，居中的中心点跟着挪，于是长句整块往右、短句回原位，看起来像「电台」两个字在飘。现在居中的中心点固定钉在设计整条的中点，句子再长也不挪；右对齐的歌词保留原来的右缘放宽。
- 居中条不再给句尾全角标点做「墨迹补偿」（那会让字幕相对标签偏半个字），补偿只留给右对齐的歌词。

### v1.6.3

- **资源包 zip 丢进 `GameSub` 就能装**：不用自己解压、不用管目录层级。启动器每 3 秒扫一次 `GameSub` 下有没有 `.zip`，有就冒出「📦 一键解压 (N)」按钮；点一下按顺序解压（提示会合并就说明是同一个包）、解完自动展开、删掉 zip，面板上的 `✓` 立刻变绿。Police 这种 2 GB 的包实测：解压 10 秒、展开 40 秒。
- **只管 `GameSub` 里的包**：启动器目录里放着的 `FishSub-vX-win64.zip` 不会被当成资源包误吃。
- **切回窗口就刷新**：拖完 zip 切回启动器，按钮马上出来，不用重启。
- 发布包里的 `GameSub` 只留 `resources.json` 与 `resources.available.json`，不带任何资源本体。

### v1.6.2

- **手动装的上游警情包终于认了**：从 `Veyra-LocalizationPlus` 自己下的 `LocalizationPlus-Database-Police-*.zip`，解压进去以后面板一直显示 ✗、点【下载】还要重下 2 GB。原因是 `_packs.py` 只读 `GameSub\resources.json`，而上游包只在 `GameSub\.distribution\resources.json` 里带清单，读不到就直接报错、四个包一起判成缺失。现在读不到根目录那份就借 `.distribution` 的用，并且会立刻判成「✗ 待展开」，点一下就地展开，不重下。
- **解压成 `GameSub\GameSub` 也能认**：多套一层目录时自动把内层内容提到 `GameSub` 根上（顺手删掉空壳），不用再手动挪。
- **`.distribution` 在就一定就地展开**：`_packs.py` 万一超时或报错，启动器也会先看 `GameSub\.distribution` 有没有这个包，有就展开而不是重新下载。
- 展开完成后 `GameSub\police\` 里应该是 `unified.tracks.sqlite`、`unified.subtitles.zh-Hans.sqlite`、`police-metadata.sqlite`、`unified.postings.packed.npy` 这些真文件；只剩一个 `.distribution` 目录就是还没展开。

### v1.6.1

- **字幕条不再横向伸缩**：`layout()` 之前把「当前这句文字有多宽」算进了整条宽度，换一句更长的对白整条就跟着变宽；居中 / 右对齐的条两边一起动，看着就是「一会儿左一会儿右」，进出设置时又会因为示例文字和真实文字不同而变长变短。现在宽度只由配置 / 设计宽决定，文字装不下就缩这一句的字号（最低 10px），条本身不动。
- **设置模式与运行态同宽**：以前左右对齐的条在设置里被画成 760（好拖动），退出后恢复整条宽，进一次设置变一次。现在两边一律整条宽。
- 启动器标题带上版本号。
- **优先用包里自带的 `runtime\`**：以前会先找系统装的 Python 3.12，玩家自己装的常常缺 numpy / tkinter，一启动就在 import 阶段崩掉，连 `fishsub.log` 都来不及建（B 站那条「没起来、log 也找不到」就是这个）。现在一律先用自带的，没有才退回系统 Python。
- **启动失败会写 `fishsub.err.log`**：用带控制台的 `python.exe` 再跑一遍，把 stderr 原样留下来；面板提示也改成「没起来 · 已写 fishsub.err.log」。
- **拉起子进程时清掉 `PYTHONHOME` / `PYTHONPATH` / `PYTHONSTARTUP`**：从别人的 bat / cmd 启动器（比如 LARP 那套）里带进来的这几个变量会把自带 runtime 指到错误的库目录，pythonw 秒退、一条日志都不留。
### v1.6

- **修好了「字幕出来一秒就没了」**：早期版本留下的 `visible: false` 会随配置热重载被读回内存，五条字幕当场被清屏；现在这个键一律按显示处理。
- **全屏独占不再误收**：游戏瞬间拿不到前台句柄、或被系统弹窗抢一下焦点时，不再立刻整屏收起，改为宽限 1 秒。
- **歌词不再闪**：歌里句间空隙（间奏、无人声段）上游会回吐「当前句为空」的帧，以前会把它 set 上去，等于把刚唱的那句抹掉；现在空帧直接跳过。
- **拖位置不再来回漂**：设置面板之前按「收紧后的窗口宽」重排、退出时又把收紧后的 x 存回配置，面板 → 退出 → 面板反复几次，条会一格一格往左爬；现在设置模式按整条（配置宽度）对齐，存档也存整条左边界。
- **左对齐的条不再顶出半格**：行尾是全角标点时会做「墨迹偏左」补偿、把整行右移半格，这条补偿只对居中 / 右对齐有意义，左对齐的条（警情面板等）会被顶出一道空隙；现在左对齐跳过补偿。
- **设置模式宽度与运行态一致**：以前设置里是短框、运行时是长条，拖到最右时右缘对不上。
- **全局显隐（Ctrl+F3）移除**：字幕只跟游戏窗口走，`Ctrl+F2` 改为显示 / 收起启动器。启动器底部的快捷键提示同步更正。
- **警情包（Police）现在能装上了**：上游这个包是「便携压缩形态」（`GameSub/.distribution/` + `prepare-needed.txt`），解压后还要再展开一次才生成 `unified.tracks.sqlite` 这些真文件；以前的启动器只解压不展开，面板一直显示 ✗、警情字幕不出现。现在装完自动展开（首次约 1~3 分钟），手动解压过的点【下载】也会就地展开而不是重下 2 GB。

## 资源包

字幕数据来自上游 [Veyra-LocalizationPlus](https://github.com/liusihang/Veyra-LocalizationPlus/releases) 的四套库：

| 包 | 内容 | 体积 |
|---|---|---|
| music | 歌词 | ~50 MB |
| radio | 电台对白 + 台标 | ~36 MB |
| npc | 路人闲聊 | ~83 MB |
| police | 警情通报 | ~2.0 GB |

- 四个包相互独立：装一个用一条，装几个用几个。
- **发行包不带数据库**（police 一套就 2 GB，塞不进单个 Release 资产）。第一次打开启动器，「资源」那行会显示 ✗，点旁边的【下载】即可，程序自己取上游最新版并解压到位。
- 直连 GitHub 不通时会自动尝试公共镜像。
- 只想先试听感：装 music 或 radio（36–50 MB）就够；police 最大，建议单独放最后下。

### 警情包（Police）手动安装

上游的警情包是**便携压缩形态**：解压出来是 `GameSub\.distribution\` 加一个 `prepare-needed.txt`，
还要再展开一次才会变成能读的 `unified.tracks.sqlite`。启动器会替你做这一步，
你要是从上游手动下，就照这个顺序：

1. 上游下载 `LocalizationPlus-Database-Police-*.zip`（约 2 GB）
   <https://github.com/liusihang/Veyra-LocalizationPlus/releases>
2. 解压，得到一个 `GameSub` 文件夹
3. 把 `GameSub` 整个放进启动器目录（和 `FishSub启动器.exe` 同一层）；
   已有 `GameSub` 的选「合并/覆盖」，别解成 `GameSub\GameSub`，多一层就认不到
4. 打开启动器，警情面板那一行显示「✗ 待展开」
5. 点它旁边的【下载】——不用等下载，检测到是压缩形态会就地展开，
   第一次 1~3 分钟，进度看状态栏，期间别关窗口
6. 变成 ✓ 就成了，进游戏有警情字幕

**展开完成的判据**：`GameSub\police` 从约 2 GB 变成约 5 GB，里面出现
`unified.tracks.sqlite`、`unified.postings.packed.npy` 这些文件。
`.distribution` 是以点开头的隐藏目录，资源管理器默认不显示
（查看 → 显示 → 隐藏的项目）。

> 直接用启动器里的【下载】也行：它会自己下完再自己展开，不用手动解压。


## 目录结构

```
FishSub启动器.exe    启动器（.NET Framework 4.x）
FishSub.pyw          主程序：音频抓取、事件解析、字幕调度
_overlay.py          全屏叠字（GDI 光栅化 → 分层窗口）
_conf.py             配置读写（启动器与主程序共用的 JSON 桥）
_packs.py            资源自检
runtime\             内置 Python 3.12（引擎用）
app\gamesub\         识别引擎（上游）
libs\                引擎依赖
GameSub\             资源包：resources.json + radio\ music\ npc\ police\
config.json          位置 / 字号 / 颜色 / 停留时长
```

## 从源码跑

主程序是纯 Python，只依赖标准库 + `numpy`、Pillow：

```bash
python FishSub.pyw            # 需要系统播放设备可回环
```

启动器是单个 C# 文件，用 .NET Framework 自带编译器就能出：

```powershell
& "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe" /target:winexe `
  /win32manifest:src\_launcher.manifest /win32icon:src\fishsub.ico `
  /out:FishSub启动器.exe /r:System.Windows.Forms.dll /r:System.Drawing.dll `
  /r:System.Management.dll /r:System.IO.Compression.dll /r:System.IO.Compression.FileSystem.dll `
  /r:System.Net.Http.dll src\_launcher.cs
```

想自己打完整包：`powershell -File tools\build_release.ps1`（需要一份已装好资源的目录，默认读 `E:\fishsub正式版`）。

## 常见问题

**完全看不到字幕** —— 启动器是不是「● 运行中」；资源那行有没有 ✗；游戏是否在前台（默认只在游戏窗口激活时显示）。

**有字幕但一直是空的** —— 字幕靠系统回环录音，游戏声音必须走默认播放设备。游戏单独指定了输出设备（比如游戏里选了耳机、系统默认是显示器）就抓不到；把系统默认设备改到实际在用的那一路即可。

**字幕挡住游戏自带字幕** —— `Ctrl+F1` 把那条挪开。

**杀软报风险** —— 程序会读系统音频、做全屏叠字，行为上像“监听”，个别杀软会提示。源码就在 `src\`，可以自己看。

**换电脑** —— 整个文件夹拷过去即可，`runtime\` 自带 Python；`config.json` 想沿用就一起拷，想重来就删掉。

## 许可

代码 MIT，见 [LICENSE](LICENSE)。

字幕数据库与识别引擎归上游 [Veyra-LocalizationPlus](https://github.com/liusihang/Veyra-LocalizationPlus) 所有，本仓库只做显示层。

## 免责

与 Rockstar Games、Take-Two 及其关联方无关；不修改、不注入、不破解游戏，只处理本机音频回环。
