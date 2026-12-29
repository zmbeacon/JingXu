# 依赖与使用边界

镜序按公开接口自行编写。用户向工具提供的素材须具有制作和发布所需的权利。此包不附第三方模型、可执行程序或登录凭证。

## 直接调用的项目

| 项目 | 核查时 GitHub 星数 | 调用方法 |
| --- | ---: | --- |
| [Google Colab CLI](https://github.com/googlecolab/google-colab-cli) | 5,268 | Apache 2.0 独立程序，未捆绑 |
| [ComfyUI](https://github.com/Comfy-Org/ComfyUI/tree/908b255d84823bcd8449ce149bdd1ef3706a6490) | 153,600 | GPL 3.0 独立进程，云端按固定提交安装，调用本机接口 |
| [ComfyUI 官方模板](https://github.com/Comfy-Org/workflow_templates) | 1,636 | MIT，核对节点输入输出与组件选择，未打包官方模板文件 |
| [MiniMax H3](https://github.com/MiniMax-AI/MiniMax-H3) | 13,044 | [社区许可](https://huggingface.co/MiniMaxAI/MiniMax-H3/blob/main/LICENSE) 约束的开放权重，非通用开源许可。采用 [Comfy-Org 转换的权重](https://huggingface.co/Comfy-Org/MiniMax-H3/tree/7361244d1a5a44bb6d1b3e72b9b2fe3d7bba968e) |
| [FFmpeg](https://github.com/FFmpeg/FFmpeg) | 70,933 | 独立程序，具体许可视所安装构建而定，见 [FFmpeg 说明](https://ffmpeg.org/legal.html) |

星数为 2026-12-28 UTC 查询 GitHub 公共 API 的快照。对直接选用的源码项目应用 100 星门槛。模型文件另查权利，依赖工具的完整传递依赖未逐项做星数审计。没有复制低于门槛项目、无明确复用授权的短片技能或 Windows 补丁的代码。未使用任何第三方导演节点。

## 开发和验收使用的工具

- [Pillow](https://github.com/python-pillow/Pillow) 约 14,200 星和 [NumPy](https://github.com/numpy/numpy) 约 33,800 星。仅可选开发样片使用。绘图、动作和非音乐性测试声轨由本项目独立编写，没有包含第三方视频或音频。
- [Node.js](https://github.com/nodejs/node) 约 122,800 星，用于离线测试随附网页脚本和预算公式。[Ruff](https://github.com/astral-sh/ruff) 约 52,300 星，仅在临时开发目录做代码检查和格式整理。正常使用不依赖这两项。
- [ComfyUI 原生 H3 节点](https://github.com/Comfy-Org/ComfyUI/blob/v0.50.0/comfy_extras/nodes_minimax_h3.py)、[分窗](https://github.com/Comfy-Org/ComfyUI/blob/v0.50.0/comfy_extras/nodes_context_windows.py)、[音频](https://github.com/Comfy-Org/ComfyUI/blob/v0.50.0/comfy_extras/nodes_audio.py)和[视频接口](https://github.com/Comfy-Org/ComfyUI/blob/v0.50.0/comfy_extras/nodes_video.py)用于核验请求字段。接口测试是本地手写的数据结构，没有在生成服务器上运行。
- 以上星数为 2026-12-28 UTC 的 GitHub 页面显示值，可能被四舍五入。测试工具、解释器、字体与其他第三方二进制均不随包分发。

## 估算来源

默认参考 [一组 A100 40 GB 低分辨率口播的作者自测](https://aiview.tw/articles/colab-free-units-video-generation-2026-10)，没有复用其实现。真实扣费、资源分配和高分辨率速度随账号、硬件、用法变化。请先核对 [平台说明](https://research.google.com/colaboratory/faq.html?hl=zh-CN)。模型条款与部署区域、输出使用地域和公开标注有关。代码授权不替代这些义务。

本地离线试用不涉及下载 H3 或运行真实模型。项目设计与功能说明以本版本中的文件为准。
