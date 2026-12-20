# FishSub

给 **GTA6（Veyra 本地化版）** 用的实时中文字幕工具：电台对白、歌词、路人闲聊、警情通报、电台名，五条字幕叠在游戏画面上。

不装模组、不改游戏文件、不动存档，也不碰联机。原理是抓系统回环音频（loopback），把游戏正在放的声音送去识别，再把中文叠回屏幕上。

> 目前只在 Veyra 本地化版验证过；其他版本能听到声音、库里有对应台词，理论上都能用。

---

## 特性

- **五类字幕独立开关**：歌词 / 电台 / 路人 / 电台名 / 警情面板，各自可关、可单独缩放、单独调色
- **一条一个窗口**：每条字幕独立摆放，Ctrl+F1 里拖动、滚轮缩放，Esc 存盘
- **歌词四行式**：歌名·歌手 / 上一句 / 当前句（高亮）/ 原文 + 下一句
- **警情面板**：状态头、外观与载具、单位部署、最后位置与威胁，最多六行；每行前面带矢量图标（伤亡状态、载具类型、单位种类、视线、械具等级、说话人），放大到 4K 也不发毛
- **短句也能上屏**：库里近似句多，票数并列时 `margin` 判据会永远过不了，1.7.9 起给并列留了容差，连说三四句不会只剩最后一句
- **台标自动认**：念出台名就把「这首歌属于哪个台」记下来，下一首同曲也能反查
- **声道自动跟随**：默认跟着系统播放设备走；设备静音或抓不到声音时自动换一路，并记日志
- **资源一个按钮**：启动器里自检四个库，缺就出「下载资源包」（整包一次下完），导入了 zip 就变「一键解压」，边下边显示百分比，自动解压到位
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

见 [CHANGELOG.md](CHANGELOG.md)。

## 资源包

字幕数据来自上游 [Veyra-LocalizationPlus](https://github.com/liusihang/Veyra-LocalizationPlus/releases) 的完整字幕库（2.2.6.1 起上游发的是全功能整包，按显卡分 NVIDIA / AMD 两套、各三卷 `.zip.001/.002/.003`，启动器会按本机显卡只下一套、只取字幕资源）。2026-12-10 我也拆过四份分包，列在下面：

| 包 | 内容 | 体积 |
|---|---|---|
| music | 歌词 | ~70 MB |
| radio | 电台对白 + 台标 | ~60 MB |
| npc | 路人闲聊 | ~170 MB |
| police | 警情通报 | ~3.2 GB |

- **2026-12-10 我这边重新打了四份包**：`LocalizationPlus-Database-Radio/Music/NPC/Police-2026.12.8.zip`，内容取自上游 `v2.2.5.2` 的完整字幕库（上游发的是两卷 `.001/.002`，我拆成四份方便按需下）。各自顶层都是 `GameSub/`，丢进启动器目录点【一键解压】就行。**警情包是成品形态**，解压即用、不用再展开（2.1 GB → 3.2 GB）。
- 四份分包在 [网盘](https://pan.quark.cn/s/94fa1b4af748)；上游 GitHub 现在是 2.2.6.1 的 NVIDIA / AMD 两套 Full 包（各三卷，一套约 5 GB，里面除了字幕资源还带 Veyra 播放器），想从官方下也行——三卷丢进 `GameSub`，启动器会按本机显卡拼它那一套并只解出字幕资源。
- 四个包相互独立：装一个用一条，装几个用几个。
- **发行包不带数据库**（police 一套 3.2 GB，塞不进单个 Release 资产）。第一次打开启动器，「资源」那行四个全 ✗，右下角会出现【下载资源包】，点一下会下载上游全功能整包中对应本机显卡的那套（三卷 `.001/.002/.003`，约 5 GB），自动拼卷解压、只把 `music / radio / npc / police` 四个资源目录和资源清单装进 `GameSub`；也可以自己从网盘下四份分包丢进 `GameSub`，按钮会变成【一键解压】。
- 直连 GitHub 不通时会自动尝试公共镜像；获取下载地址的 API 被限流（403）时自动改走 release 网页。
- 只想先试听感：装 music 或 radio（60–70 MB）就够；police 最大，建议单独放最后下。

### 警情包（Police）

现在有两种来源，都是**解压即用的成品形态**，装完不用再等展开：

**① 网盘四份分包（12.8，推荐）** —— `LocalizationPlus-Database-Police-2026.12.8.zip`

丢进 `GameSub`，点【一键解压】。解完 `GameSub\police\2026.12.8-communications\` 里直接就是能读的 `unified.tracks.sqlite`、`police-metadata.sqlite` 这些。

**② 上游三卷整包（2.2.6.1）** —— `Veyra-LocalizationPlus-2.2.6.1-NVIDIA-Full-Windows-x64.zip.001` + `.002` + `.003`（AMD 卡把文件名里的 `NVIDIA` 换成 `AMD`）

三卷放同一目录、原样丢进 `GameSub`，启动器按序号拼成整包再解；它只取 `music / radio / npc / police` 四个资源目录和 `resources.json`、`resources.available.json` 两份清单，里面带的 Veyra 播放器本体不会进 `GameSub`。同一次点击把四套库都装好。

> 2026.12.7 那版是「便携压缩形态」：解压出来只有 `GameSub\.distribution\` 加 `prepare-needed.txt`，还得再展开 1~3 分钟才能变成能读的 sqlite。1.6.7 起启动器仍然认这种形态、会自动展开（不用你点），但旧库基本被 12.8 取代了，没必要特意去下。
> 判断是不是旧形态：`GameSub\police` 里如果只有一个 `.distribution` 目录和 `prepare-needed.txt`，就是旧形态；展开完会变成约 5 GB、里面出现 `unified.tracks.sqlite`、`unified.postings.packed.npy`。`.distribution` 是以点开头的隐藏目录，资源管理器默认不显示（查看 → 显示 → 隐藏的项目）。

> 不想手动也行：启动器右下角点【下载资源包】，自己下完、自己解压。

## 目录结构

```
FishSub启动器.exe    启动器（.NET Framework 4.x，单文件编译）
FishSub.pyw          主程序：音频抓取、事件解析、字幕调度
_overlay.py          全屏叠字（GDI 光栅化 → 分层窗口）
_conf.py             配置读写（启动器与主程序共用的 JSON 桥）
_packs.py            资源自检（包装没装全）
_prepare.py          警情包展开：.distribution\ → 能读的 sqlite / npy
_mk_hud_icons.py     警情面板那套矢量图标的绘制与光栅化（改图标改这里）
assets\icons\hud\npy  生成好的 96px 图标位图，运行时直接读
runtime\             内置 Python 3.12（引擎用，不用另装）
app\gamesub\         识别引擎（上游 Veyra 2.2.6.1，见 LICENSE）
libs\                引擎依赖
GameSub\             资源包：resources.json + radio\ music\ npc\ police\
  .distribution\    上游便携形态，展开完可以不管（点开头，默认隐藏）
config.json          位置 / 字号 / 颜色 / 停留时长
使用说明.txt          给玩家看的那份（比这个 README 更口语）
```

## 从源码跑

主程序是纯 Python，只依赖标准库 + `numpy`、Pillow：

```bash
python FishSub.pyw            # 需要系统播放设备可回环
python _mk_hud_icons.py       # 重新生成 assets\icons\hud\npy 下的图标（改了图标才需要）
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

## 资源占用

实测环境：Windows，31.2 GB 内存，四条通道全开（歌词 / 电台 / 路人 / 警情），GTA6 前台运行，5 秒采一次、连续两分钟。

| 状态 | 主程序 | 识别引擎 | 任务管理器合计 |
|---|---|---|---|
| 刚启动、还没进游戏 | 162 MB | 1,116 MB | **约 1.3 GB** |
| 游戏运行中（稳态） | 154 MB | 1,411 MB | **约 1.6 GB** |
| 游戏运行中（峰值） | — | — | **2,142 MB** |

进程列表里引擎显示为 `python.exe`，主程序是 `pythonw.exe`。

**主要占用是引擎，不是启动器。** 那 1.1~1.4 GB 用在这几件事上：

- 语音识别模型和声学特征：常驻，开几条通道都要付
- 指纹检索的倒排索引：警情库 5 GB、其余三库各 1~2 GB，靠内存映射（mmap）懒加载，用到哪块读哪块——所以“专用工作集”比库里真实体积小得多
- 每秒切出来的音频缓冲
- 事件循环里的匹配与打分

**关掉通道能省多少：** 关「警情面板」最见效，它是四库里唯一 5 GB 的大件，关掉后引擎大概落在 700 MB 上下；只留歌词更省。

> 上面这三句是按库体积推的，没有逐项实测过——表里那两行才是实测值。

**16 GB 内存够用吗：** 够。大概是游戏 6~8 GB + 系统 3~4 GB + 字幕 1.6~2.1 GB，合计 12~14 GB，跑得动但余量不多；吃紧就把警情面板关掉。

**任务管理器里“专用”显示 3.6 GB 是正常的**，那是含内存映射文件的私有提交量，不等于物理内存；“工作集”那列才对应实际占用的 RAM。

## 常见问题

**完全看不到字幕** —— 启动器是不是「● 运行中」；资源那行有没有 ✗；游戏是否在前台（默认只在游戏窗口激活时显示）。

**有字幕但一直是空的** —— 字幕靠系统回环录音，游戏声音必须走默认播放设备。游戏单独指定了输出设备（比如游戏里选了耳机、系统默认是显示器）就抓不到；把系统默认设备改到实际在用的那一路即可。

**字幕挡住游戏自带字幕** —— `Ctrl+F1` 把那条挪开。

**摆好的位置和实际显示的不一样，偏到一边** —— 多屏（尤其三块横排）在 1.7.1 之前按整块虚拟桌面算基准，
字幕会整体偏。1.7.1 起改成按**单块屏**算：`Ctrl+F1` 把条拖到你要用的那块屏上，滚轮缩到合适大小，`Esc` 保存，
之后就一直按那块屏的坐标摆。

**一句字幕不到一秒就消失了** —— 1.6.5 已修（居中的条不再随句子长短左右跑，也不会被空帧清掉）。
如果还遇到，把 `fishsub.log` 那几行发出来。

**启动器找不到了** —— 按 `Ctrl+F2` 把它叫回来；也可以从托盘图标里点。

**杀软报风险** —— 程序会读系统音频、做全屏叠字，行为上像“监听”，个别杀软会提示。源码就在 `src\`，可以自己看。

**换电脑** —— 整个文件夹拷过去即可，`runtime\` 自带 Python；`config.json` 想沿用就一起拷，想重来就删掉。

## 许可

代码 MIT，见 [LICENSE](LICENSE)；识别引擎与字幕库的来源、许可见 [THIRD-PARTY.md](THIRD-PARTY.md)。

字幕数据库与识别引擎归上游 [Veyra-LocalizationPlus](https://github.com/liusihang/Veyra-LocalizationPlus) 所有，本仓库只做显示层。

## 免责

与 Rockstar Games、Take-Two 及其关联方无关；不修改、不注入、不破解游戏，只处理本机音频回环。
