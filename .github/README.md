# 镜序 JingXu

将已经确认的分镜交给 Agent，先做一份离线计时片，再决定怎样安排拍摄和剪辑。支持 Codex、Antigravity，也可以直接用 Python 运行。

**[下载 正式版 v1.0.0](https://github.com/zmbeacon/JingXu/releases/download/v1.0.0/JingXu-1.0.0.zip)　·　[发行记录](https://github.com/zmbeacon/JingXu/releases/tag/v1.0.0)**　·　[安装指南](../jingxu/references/首次使用.md)　·　[版本对照](../CHANGELOG.md)

![海边来信的五格分镜插图，按时长标出从零秒到一分钟的剪辑时间点](assets/jingxu.svg)

*《海边来信》分镜示意 · 5 段 · 12 + 12 + 10 + 14 + 12 秒 · 24 帧/秒*

> [!NOTE]
> 当前版本为 **1.0.0**。离线演练可以直接试用。Colab、Google Drive 和 MiniMax H3 接入仅完成本地模拟，真实显卡、费用与模型画质仍待验证。

## 第一次使用

准备 Python 3.10 或更高版本、FFmpeg 和 ffprobe。本地试用无需显卡、模型权重或 Google 登录。

1. 下载 [JingXu-1.0.0.zip](https://github.com/zmbeacon/JingXu/releases/download/v1.0.0/JingXu-1.0.0.zip)，完整解压到新目录。
2. Windows 双击 **Start-Offline.cmd**。macOS 或 Linux 在解压目录运行 `python3 -B demo.py`。
3. 按窗口最后显示的位置打开 MP4。旁边的 SRT 文件是可单独加载的字幕。

演练生成的是标有 **OFFLINE** 的静音计时卡，供检查节奏和时长。已有素材可以直接交给 Agent 剪辑。

## 给 Agent 的第一条指令

> 请读取解压目录里的 `jingxu/SKILL.md`，先检查本机环境。用《海边来信》先演练两段，汇报进度，等我确认后接着做剩下三段。全程离线，不登录、不上传、不启动 Colab。

也可以安装到你选定的工作区。先核对文件，再把第二行的占位路径换成实际项目目录。已有同名技能时不会直接覆盖。

```shell
python -B install.py
python -B install.py --workspace "<已有的视频项目目录>"
```

## 1.0 基础版 · 一分钟离线试片与长片分段

| 你要做什么 | 镜序怎样执行 |
| --- | --- |
| **自动分段** | 按 24 帧/秒计算时间线，优先将长场景拆成 10 至 15 秒的片段。 |
| **离线演练** | 输入定稿和参考信息，先检查镜头依赖、总时长与用量估算，再输出计时卡。 |
| **断点续做** | 用同一份制作单再次运行，先比对已保存片段的内容摘要，合格的片段可以复用。 |
| **素材剪辑** | 从本机读入已有视频，统一画幅和音轨后拼接，保留原素材。 |

### 做一部 1 至 30 分钟的片子

先保留用户指定的场景边界。长场景优先拆成 10 至 15 秒的片段，按整数帧分配时长。若某个场景无法均分、需要更短节奏或接续要留重叠帧，实际段长会调整。

打开[一分钟制作单](../jingxu/assets/letter.json)，让 Agent 按已确认的动作改写。更长的项目也使用同一种[制作单格式](../jingxu/references/制作单.md)。

## 离线验证

该版通过 **31 项**离线测试。半小时计时片由 150 段组成，共 43,200 帧。另检查了暂停、恢复、时间线和成片回读。

[设计计划](../design/1.0.0.md)　·　[验收记录](../reports/1.0.0.md)　·　[本版安装说明](../README.md)　·　[隐私与数据](../PRIVACY.md)

## 使用边界

真实生成前请核对素材权利、H3 许可、部署区域、Drive 挂载权限和单批预算。Windows 本机可直接做离线操作，WSL2 云端控制尚未真机验收。计费估算无法保证平台最终扣费上限。

[制作单](../jingxu/references/制作单.md)　·　[云端执行](../jingxu/references/云端执行.md)　·　[来源与许可](../NOTICE.md)
