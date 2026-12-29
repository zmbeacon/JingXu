# 镜序 JingXu

从确认的分镜开始，先审一部分，标出需要返修的镜头，再把各段剪成完整视频。支持 Codex、Antigravity，也可以直接用 Python 运行。

**[下载 正式版 v1.1.0](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)　·　[发行记录](https://github.com/zmbeacon/JingXu/releases/tag/v1.1.0)**　·　[安装指南](../jingxu/references/首次使用.md)　·　[版本对照](../CHANGELOG.md)

![海边来信的五格分镜插图，按时长标出从零秒到一分钟的剪辑时间点](assets/jingxu.svg)

*《海边来信》分镜示意 · 5 段 · 12 + 12 + 10 + 14 + 12 秒 · 24 帧/秒*

> [!NOTE]
> 当前版本为 **1.1.0**。离线演练可以直接试用。Colab、Google Drive 和 MiniMax H3 接入仅完成本地模拟，真实显卡、费用与模型画质仍待验证。

## 第一次使用

准备 Python 3.10 或更高版本、FFmpeg 和 ffprobe。本地试用无需显卡、模型权重或 Google 登录。

1. 下载 [JingXu-1.1.0.zip](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)，完整解压到新目录。
2. Windows 双击 **Start-Offline.cmd**。macOS 或 Linux 在解压目录运行 `python3 -B demo.py`。
3. 打开 `offline-example/index.html` 看完整预览。可以给每一段标记通过或重拍，写下意见后导出。

演练生成的是标有 **OFFLINE** 的静音计时卡，供检查节奏和时长。已有素材可以直接交给 Agent 剪辑。

## 给 Agent 的第一条指令

> 请读取解压目录里的 `jingxu/SKILL.md`，先检查本机环境。用《海边来信》先完成前两段，发给我 24 秒的审片页。等我确认后继续，不要覆盖旧稿。全程离线，不登录、不上传、不启动 Colab。

也可以安装到你选定的工作区。先核对文件，再把第二行的占位路径换成实际项目目录。已有同名技能时不会直接覆盖。

```shell
python -B install.py
python -B install.py --workspace "<已有的视频项目目录>"
```

## 1.1 改进版 · 阶段审片与单镜返修

| 你要做什么 | 镜序怎样执行 |
| --- | --- |
| **提前审片** | 前两段完成后就能打开 24 秒预览，按镜头跳转、标记重拍并导出意见。 |
| **局部返修** | 修改一个独立镜头时另存制作单，保留旧稿。需要接续上一镜的片段会列入影响范围。 |
| **节省空间** | 中间音轨改用 ALAC 无损压缩，已有长素材可以直接按时间点取片。 |
| **分块回传** | 为大文件增加分块核对，用量变化、失联与释放结果分开记录。 |

### 做一部 1 至 30 分钟的片子

先保留用户指定的场景边界。长场景优先拆成 10 至 15 秒的片段，按整数帧分配时长。若某个场景无法均分、需要更短节奏或接续要留重叠帧，实际段长会调整。

打开[一分钟制作单](../jingxu/assets/letter.json)，让 Agent 按已确认的动作改写。更长的项目也使用同一种[制作单格式](../jingxu/references/制作单.md)。

## 离线验证

该版通过 **52 项**离线测试。在同一份半小时静音计时卡测试中，中间 MOV 总量从约 357 MB 降到 12.4 MB。降幅只适用于这份静音样例。1.0 已完成的两段在升级后得到复用。

[设计计划](../design/1.1.0.md)　·　[验收记录](../reports/1.1.0.md)　·　[本版安装说明](../README.md)　·　[隐私与数据](../PRIVACY.md)

## 使用边界

真实生成前请核对素材权利、H3 许可、部署区域、Drive 挂载权限和单批预算。Windows 本机可直接做离线操作，WSL2 云端控制尚未真机验收。计费估算无法保证平台最终扣费上限。

[制作单](../jingxu/references/制作单.md)　·　[审片与返修](../jingxu/references/审片与返修.md)　·　[云端执行](../jingxu/references/云端执行.md)　·　[来源与许可](../NOTICE.md)
