# 第三方组件与来源说明

FishSub 自己没有识别能力。语音识别、字幕检索、警情解析全部来自上游项目，
这里把每一块的来路、许可证、源码位置写清楚。

## 识别引擎（app/gamesub、libs）

| 项 | 内容 |
|---|---|
| 项目 | Veyra-LocalizationPlus |
| 仓库 | https://github.com/liusihang/Veyra-LocalizationPlus |
| 作者 | liusihang |
| 许可证 | **GNU General Public License v3.0**（全文见 `LICENSE-GPL-3.0.txt`） |
| 本包内版本 | **2.2.6.1**（NVIDIA 构建） |
| 版本来源 | 上游 GitHub release `v2.2.6.1` 的 `Veyra-LocalizationPlus-2.2.6.1-NVIDIA-Full-Windows-x64.zip.001/.002/.003` |

**关于源码**：本包内的 2.2.6.1 引擎取自上游 GitHub release `v2.2.6.1`，对应源码就在上游仓库同一 tag 下：https://github.com/liusihang/Veyra-LocalizationPlus/tree/v2.2.6.1 。

按 GPL-3.0 的要求，分发二进制时应能提供对应源码：请直接取上述 tag，或向上游作者索取。

想完全避开这一条，用启动器的【下载】按钮自己取上游版本，或者把上游 zip 丢进
`GameSub` 点【一键解压】—— 那样你手上这份 FishSub 发布包本身就不含引擎。

## 字幕数据库（GameSub/*.json 之外的 sqlite 文件）

| 项 | 内容 |
|---|---|
| 项目 | LocalizationPlus-Database |
| 仓库 | https://github.com/liusihang/Veyra-LocalizationPlus/releases |
| 许可证 | 随上游项目，GPL-3.0 |
| 本包内 | **不含**。发布包只带 `GameSub/resources.json` 与 `resources.available.json` 两份清单，字幕库首次使用时由启动器从上游现取。 |

## 运行时（runtime/）

Python 3.12 官方 Windows 发行版（python.org），PSF License。
二进制与许可证文本随发行版原样分发，未作修改。

## 引擎依赖的第三方组件（app/licenses/）

`app/licenses/` 下是引擎所依赖各组件的许可证原文，包括但不限于：

- NVIDIA DLSS / RTX SDK、NVIDIA VFG
- AMD FidelityFX
- FFmpeg（LGPL/GPL 部分）、libass、FreeType、FriBidi
- OpenCV、MediaPipe（Apache-2.0）
- Intel XeSS
- libdshowcapture（LGPL）

**这些文件不要删**，删了就不符合各自的再分发条款了。

特别说明：`app/licenses/ANR-NOT-DISTRIBUTED.txt` 声明 ANR 运行时、模型、
配置与程序包**均未包含在本发行包中**，上游 beta 禁止第三方再分发这些内容。
FishSub 的包内确实不含任何 ANR 权重或模型文件。

---

# 汇总

| 部分 | 许可证 | 能否再分发 |
|---|---|---|
| FishSub 本体（启动器、叠字层、打包脚本） | MIT | 可以，保留声明即可 |
| 识别引擎 `app/gamesub`、`libs` | GPL-3.0 | 可以，但须保留声明并提供对应源码 |
| 引擎依赖（`app/licenses/` 所列） | 各自开源许可 | 随包保留许可证文本 |
| 字幕数据库 | GPL-3.0（随上游） | 本发布包不含，由用户从上游获取 |
| Python 运行时 `runtime/` | PSF | 可以，保留许可证 |
