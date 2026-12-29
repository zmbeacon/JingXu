# 镜序 JingXu

把定稿交给 Codex 或 Antigravity，先看一段，再决定哪一镜要改。镜序可以拆分 **1 至 30 分钟**的时间线，剪辑已有素材，导出带字幕的视频。也可以单独用 Python 运行。

**[下载 1.1 正式版](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)**　·　[首次安装](https://github.com/zmbeacon/JingXu/blob/v1.1.0/jingxu/references/首次使用.md)　·　[查看 1.5 预览版](https://github.com/zmbeacon/JingXu/releases/tag/v1.5.0-preview.1)　·　[全部版本](../CHANGELOG.md)

![《海边来信》一分钟分镜示意，从走近观测站、推门、发现信封、读信到眺望灯塔](assets/jingxu.svg)

*《海边来信》分镜示意图。五个镜头分别为 12、12、10、14、12 秒。实际演练显示静音计时卡。*

> [!IMPORTANT]
> **已验证的功能包括离线试片、已有素材剪辑、审片和返修。** Colab、Google Drive 和 MiniMax H3 接入只做过本地模拟。尚未验证真实模型画质、显存占用、运行速度或费用。发行包不含模型权重。

## 第一次试用

推荐从 **1.1.0 正式版**开始。需要 Python 3.10 或更新版本、FFmpeg 和 ffprobe。离线试用无需本地显卡，也不用登录 Google。

1. **解压**　下载 [JingXu-1.1.0.zip](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)，完整解压到一个新文件夹。
2. **运行**　Windows 双击 `Start-Offline.cmd`。macOS 或 Linux 在解压目录运行 `python3 -B demo.py`。
3. **审片**　等窗口提示测试片已完成，再按最后显示的路径打开 `index.html`。选第三镜，标为“需要重拍”，写下意见，再点“导出审片意见”。

![1.1 正式版的真实离线审片页。时间线停在第 24 秒，前两镜已通过，第三镜标为需要重拍。](assets/review-v1.1.png)

*1.1 正式版的离线审片页。前两镜通过后，在第 24 秒标记第三镜需要重拍。导出意见后，由 Agent 先列出受影响的镜头，等你确认再返修。*

<details>
<summary><strong>找不到审片页，或想校验下载的文件？</strong></summary>

- **1.1 正式版**的网页放在 `offline-example/.jingxu/letter/demo/screenings/` 下的版本子目录。可按窗口给出的完整路径直接打开。只想看视频时，打开同目录的 `review.mp4`。
- **1.5 预览版**提供更短的入口。双击 `offline-example/index.html`，或播放 `offline-example/film.mp4`。
- 在 [1.1 发布页](https://github.com/zmbeacon/JingXu/releases/tag/v1.1.0)找到 ZIP 的 SHA-256。Windows 可在下载目录用 PowerShell 运行下方命令。核对 64 位摘要后再解压。

```powershell
Get-FileHash .\JingXu-1.1.0.zip -Algorithm SHA256
```

</details>

## 交给 Agent 操作

让 Agent 打开已解压的文件夹，然后发送这段话。

> 请读取 `jingxu/SKILL.md`，先检查本地环境。在新目录用《海边来信》做前两镜，把 24 秒审片页给我。等我确认后再继续。全程离线，不登录、不上传、不启动 Colab。

有自己的分镜时，让 Agent 依据[制作单格式](https://github.com/zmbeacon/JingXu/blob/v1.1.0/jingxu/references/制作单.md)填写镜头动作、时长和素材位置。长场景优先拆成 **10 至 15 秒**的片段，切点按 24 帧/秒计算。接续镜头重拍前，可以先看哪些后续片段也会受影响。

<details>
<summary><strong>在自己的项目中安装技能</strong></summary>

试用时可以直接读取 `jingxu/SKILL.md`。需要反复使用时，在发行包内运行下面的命令。第一行只校验文件，第二行将技能安装到所选项目的 `.agents/skills/jingxu`。先把占位内容替换成已存在的项目目录。

```shell
python -B install.py
python -B install.py --workspace "<项目目录>"
```

如果系统使用 `python3`，请相应替换。已有不同版本时不会自动覆盖。[审片与返修](https://github.com/zmbeacon/JingXu/blob/v1.1.0/jingxu/references/审片与返修.md)介绍了暂停、恢复和另存改稿的操作。

</details>

## 选择版本

| 版本 | 适合的工作 | 离线验收 |
| --- | --- | --- |
| **[1.1.0 正式版](https://github.com/zmbeacon/JingXu/releases/tag/v1.1.0)** | 先审前两镜，导出重拍意见，保留旧稿并复用已完成片段 | [52 项测试](../reports/1.1.0.md) |
| [1.5 预览版](https://github.com/zmbeacon/JingXu/releases/tag/v1.5.0-preview.1) | 运动接续、声音后期、多句字幕、分批计划与逐帧检查 | [130 项测试](../reports/1.5.0-preview.1.md) |
| [1.0.0 首发版](https://github.com/zmbeacon/JingXu/releases/tag/v1.0.0) | 基础分段、断点续做、已有视频拼接与外挂字幕 | [31 项测试](../reports/1.0.0.md) |

当前 `main` 对应 **1.5.0-preview.1** 的程序。可从[预览版使用指南](../README.md)开始，试试[一分钟运动接续](../jingxu/assets/motion.json)或[半小时、150 段的分批示例](../jingxu/assets/coast30.json)。各版的设计计划、变更和验收结果汇总在[版本记录](../CHANGELOG.md)。

## 分享前先检查

请把制作工程、素材和账号配置放到仓库之外。反馈问题时优先使用自带样例，别附完整运行日志、私人云盘链接或包含个人信息的截图。启用真实云端任务前，请先核对模型许可、运行区域、素材授权、云盘权限和预算。

[数据与隐私](../PRIVACY.md)　·　[云端准备](../jingxu/references/云端执行.md)　·　[来源与许可](../NOTICE.md)　·　[离线复测](../tools/README.md)
