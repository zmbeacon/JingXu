# 维护与离线复测

本目录仅用于开发者验收。正常使用只需阅读发行包 README 和 jingxu/SKILL.md。以下命令都在完整解压目录运行。建议选择仅用于测试的独立目录。不要覆盖已有项目。

## 快速检查

```powershell
$env:JINGXU_OFFLINE = '1'
$env:PYTHONUTF8 = '1'
python -B install.py
python -B jingxu/scripts/jingxu.py doctor --test-media
python -B -m unittest discover -s tests -v
```

运行测试需要 Python、FFmpeg 与 ffprobe。Node.js 仅用于页面交互和跨语言计算验证，缺少时相关测试会跳过。Python 测试还设有禁止直接发起网络连接与调用外部云端命令的检查，兼容 Windows 和 POSIX 两类进程事件。这些断言只覆盖当前测试进程，不能代替系统网络隔离。云端模拟使用临时目录、伪造的接口回执与计时卡，不访问账号或真实模型。测试中出现的显卡信息、费率和额度只代表输入数据。

## 可选的长时间测试

所有大型检查会创建自己的临时目录。请预留约 2 GiB 可用空间，按需单独运行。前两项不需要动画绘图库。

- `python -B tools/transfer_check.py --directory scratch --report recovery.json` 使用自行构造的数据，启动并中断独立测试子进程。8 MiB 媒体分块包含一次主动破坏，128 MiB 权重缓存用合成字节验证跨进程恢复。
- `python -B tools/worker_check.py --report worker.json` 启动三个独立的 Python 隔离进程，直接从实际打包的 pyz 作业加载模块和网页模板。以本地模拟挂载和计时卡分别做两段、续做三段、复用五段。验证不需要借用开发目录里的模块或模板。没有登录或联通测试。
- `python -B tools/batch_check.py --directory scratch --report batches.json` 对 coast30 制作单执行 22 批离线演练，每次重启命令行。最后检查全量复用和单段返修。结束后清除自己的临时影片，保留报告。
- `python -B tools/interrupt_check.py film.mp4 interruptions.json` 使用一分钟动态样片的私有临时副本，在第三段开始前和换片后合成前两次中断自己的剪辑子进程。新进程核对旧剪辑和改稿，最后破坏临时副本中一个中间文件，检查能否只修复它。
- `python -B tools/sync_check.py --minutes 30 --report sync.json` 本机创建 320×180 的音画校准信号，不用模型。每一帧有 16 位帧号和反码，两个声道分别有与序号匹配的短噪声。程序读回多帧参考和对应声音，检查交付的每一帧与每一块声音。首尾填充帧另编高位编号以识别漏裁。省略 --minutes 先试一分钟。
- 另用 `python -B tools/sync_check.py --minutes 30 --report binary.json --binary` 做对照。普通二进制标记在进位时可能同时翻转多格，默认的格雷码每次只改变一格。两种模式使用同一套画面阈值。在二进制模式下，程序会单列切点处至少 12 格翻转引起的亮度提醒，其他意外跳变均视为异常。两种模式都必须读回连续无缺的帧号、反码和双声道标记。
- `python -B tools/long_check.py film.mp4 stress.json` 输入一份 60 秒的本地 H.264 / AAC、24 fps、双声道 48 kHz 动态样片。按 10、14、12、11、13 秒截取，重复编排 30 次到 640×360，完整解码并检查 300 句字幕和 149 处接缝。报告保留源片摘要、合成摘要和异常时间点。重复内容用于检验工程时钟，不评估生成模型。

## 复现《潮线》

仅此项额外使用 Python 环境中的 Pillow、NumPy 和本机已有的中文字体。Windows 验收时使用系统微软雅黑、楷体和 Consolas。缺失时可用 JINGXU_SAMPLE_FONT 指向本人获准使用的字体文件。发行包不分发字体或模型。

```text
python -B tools/tideline_demo.py scratch/tide --render
```

在全新目录绘制 60 秒原创动画。声轨由本地程序合成非音乐性的海风和浪声测试信号。初版第三段带有故意设置的黑场、静音和定格。脚本使用镜序的素材剪辑、单段替换、字幕封装和质量检查，保留两版与 results.json。已有本脚本的完整测试素材时，可把 --render 换成 --edit-only。需要交付目录时，读取 results.json 中的 manifest、previous，按[交付说明](../jingxu/references/声音与交付.md)执行 export。

## 发行复验

`python -B tools/check_release.py <本版完整 ZIP>` 在临时目录验证归档、重复安装、版本切换备份、演示和测试，再故意修改临时副本确认拒绝替换。只对来源可信的本地发行包运行，工具会执行包内测试代码。

`tools/release.py` 只把白名单中的源码、模板、示例和说明装进 ZIP。封存前重新构建，内容必须与已验收的候选包逐字节一致。已经封存的不同内容不能被同版本覆盖。
