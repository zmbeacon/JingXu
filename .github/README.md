# 镜序 JingXu

把定稿交给 Agent，按分镜执行、分批审片、局部返修，再交付带字幕的视频。支持 Codex、Antigravity，也可以直接用 Python 运行。

**[下载 1.1 正式版](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)　·　[试用 1.5 预览版](https://github.com/zmbeacon/JingXu/releases/download/v1.5.0-preview.1/JingXu-1.5.0-preview.1.zip)**　·　[安装指南](../jingxu/references/首次使用.md)　·　[版本对照](../CHANGELOG.md)

![海边来信的五格分镜插图，按时长标出从零秒到一分钟的剪辑时间点](assets/jingxu.svg)

*《海边来信》分镜示意 · 5 段 · 12 + 12 + 10 + 14 + 12 秒 · 24 帧/秒*

> [!NOTE]
> 当前分支为 **1.5.0-preview.1**，正式版为 **1.1.0**。离线演练可以直接试用。Colab、Google Drive 和 MiniMax H3 接入仅完成本地模拟，真实显卡、费用与模型画质仍待验证。

## 第一次使用

准备 Python 3.10 或更高版本、FFmpeg 和 ffprobe。本地试用无需显卡、模型权重或 Google 登录。

1. 下载 [JingXu-1.5.0-preview.1.zip](https://github.com/zmbeacon/JingXu/releases/download/v1.5.0-preview.1/JingXu-1.5.0-preview.1.zip)，完整解压到新目录。想先试正式版，可以选 [1.1.0](https://github.com/zmbeacon/JingXu/releases/tag/v1.1.0)。
2. Windows 双击 **Start-Offline.cmd**。macOS 或 Linux 在解压目录运行 `python3 -B demo.py`。
3. 打开 `offline-example/index.html` 逐镜审片，或播放 `offline-example/film.mp4`。演练使用五段计时卡和七句字幕。

演练生成的是标有 **OFFLINE** 的静音计时卡，供检查节奏和时长。已有素材可以直接交给 Agent 剪辑。

## 给 Agent 的第一条指令

> 请读取解压目录里的 `jingxu/SKILL.md`，先检查本机环境。用运动接续示例先演练两段，把计划页和 24 秒审片页给我。等我确认后再完成其余三段。全程离线，不登录、不上传、不启动 Colab。

也可以安装到你选定的工作区。先核对文件，再把第二行的占位路径换成实际项目目录。已有同名技能时不会直接覆盖。

```shell
python -B install.py
python -B install.py --workspace "<已有的视频项目目录>"
```

## 1.5 预览版 · 运动接续、声音后期与逐帧检查

| 你要做什么 | 镜序怎样执行 |
| --- | --- |
| **运动接续** | 可选 5、22 或 39 个保留帧和对应原声作为下一段参考。剪辑时按帧裁去重复区。 |
| **长片规划** | 按已有动作说明逐段组织任务，网页可预览分批与用量。空间不足时可先取中间帧。 |
| **声音与字幕** | 支持已有旁白、环境声、独立切点的声音柔化和同一镜头里的多句定时字幕。 |
| **检查与交付** | 并排回放修改前后画面，标出黑场、长静音、画面跳变和音量突变，生成带清单的审片目录。 |

### 做一部 1 至 30 分钟的片子

先保留用户指定的场景边界。长场景优先拆成 10 至 15 秒的片段，按整数帧分配时长。若某个场景无法均分、需要更短节奏或接续要留重叠帧，实际段长会调整。

| 示例 | 适合试什么 |
| --- | --- |
| [海边来信](../jingxu/assets/letter.json) | 一分钟、五种动作，查看独立切镜与末帧接力 |
| [潮线](../jingxu/assets/motion.json) | 一分钟、三处运动接续，查看分段动作与七句字幕 |
| [沿岸一日](../jingxu/assets/coast30.json) | 30 分钟、50 场、150 段，查看分批和用量假设 |

## 离线验证

该版通过 **130 项**离线测试。半小时音画校准逐个核对了 43,200 帧和两个声道的 86,400 个声音标记。另用 22 批离线演练验证断点续做，修改一段后复用了其余 149 段。

[设计计划](../design/1.5.0-preview.1.md)　·　[验收记录](../reports/1.5.0-preview.1.md)　·　[本版安装说明](../README.md)　·　[隐私与数据](../PRIVACY.md)

## 使用边界

真实生成前请核对素材权利、H3 许可、部署区域、Drive 挂载权限和单批预算。Windows 本机可直接做离线操作，WSL2 云端控制尚未真机验收。计费估算无法保证平台最终扣费上限。

[制作单](../jingxu/references/制作单.md)　·　[审片与返修](../jingxu/references/审片与返修.md)　·　[分批与用量](../jingxu/references/分批与用量.md)　·　[声音与交付](../jingxu/references/声音与交付.md)　·　[故障处理](../jingxu/references/故障处理.md)　·　[云端执行](../jingxu/references/云端执行.md)　·　[来源与许可](../NOTICE.md)
