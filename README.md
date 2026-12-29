# 镜序 JingXu 1.0.0

把已定稿的内容交给 Agent，在本地检查节奏，或在获得授权后用自己的云端机器生成。镜序不负责替你写剧本。这个发行包已经做过离线验证，未连接真实 Colab。没有附带模型、账号或访问密钥。

## 先双击体验，不需要登录

1. 将整个压缩包解压到独立目录。请勿在压缩包里直接运行。
2. Windows 双击 **Start-Offline.cmd**。已有 Python 3.10+、FFmpeg 和 ffprobe 即可运行。macOS / Linux 可以用 `python3 demo.py`。
3. 完成后按最后提示的路径打开 MP4。你会看到标着 OFFLINE 的 5 张动态计时卡，合计 60 秒。它们用于试时长和剪接。SRT 在旁边，播放器中可加载。这个入口锁定离线模式，绝不申请显卡。

## 让 Codex 或 Antigravity 接手

打开你平时做视频的项目目录，让 Agent 阅读这个解压目录，然后对它说：

> 请检查这份镜序发行包，把技能装到当前项目，执行本地体检。用自带的一分钟示例演示从第二段继续制作，最后告诉我成片位置。全程离线，不要连接 Colab。

供 Agent 使用的命令。先切到发行包所在目录，将路径换成实际工作区。第一条只核对文件，第二条只给选择的项目安装。

```powershell
python -B install.py
python -B install.py --workspace "D:\我的视频"
```

安装目录是所选项目下的 .agents/skills/jingxu。用户选择工作区后可由 Agent 安装。不要覆盖其他同名技能。切换已有版本时可用 --upgrade 备份原版。安装后打开对应项目的新会话，向 Agent 说“使用 $jingxu”。也可直接让 Agent 阅读本目录下的 jingxu/SKILL.md，无须复制安装。

## 能做什么

- 定稿预检、自动拆分、用量情景估算、离线计时样片、已有素材剪辑、片段和字幕复用。
- 云端控制路径包含显式授权、按名申请 A100、挂载 Drive、准备 H3、逐镜生成、回读校验、接续、合成和停机。此路径只用模拟服务测试，真实兼容性未验收。
- 成片和临时文件有不同位置。真实模式默认让成果留在 Drive，不往本机下载权重。离线体验的文件则存入本机的 offline-example。仅运行预览命令不会发起云任务。

## 阅读顺序

- [首次安装与授权说明](jingxu/references/首次使用.md)
- [示例和制作单](jingxu/references/制作单.md)
- [云端运行条件与限制](jingxu/references/云端执行.md)
- [本版设计计划](design/1.0.0.md) · [本版验收](reports/1.0.0.md) · [许可及来源](NOTICE.md)

命令帮助为 `python -B jingxu/scripts/jingxu.py --help`。完整离线测试为 `python -B -m unittest discover -s tests -v`。测试使用临时目录，需要可用的 FFmpeg 和 ffprobe。
