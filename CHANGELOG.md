# 镜序 · 版本记录

[下载推荐正式版 1.1.0](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)　·　[全部发布页](https://github.com/zmbeacon/JingXu/releases)　·　[数据与隐私](PRIVACY.md)

每个版本都有独立 ZIP、校验文件、设计计划和验收记录。任选一个 ZIP 完整解压即可，不用先安装旧版。三个版本均只完成离线验收。

| 版本 | 首次运行后从哪里看样片 |
| --- | --- |
| **1.1.0 正式版** | 按窗口最后提示的路径打开 `index.html`，或播放旁边的 `review.mp4` |
| 1.5.0-preview.1 | 打开 `offline-example/index.html` 或 `offline-example/film.mp4` |
| 1.0.0 首发版 | 按窗口最后提示的路径打开 MP4，按需加载 SRT 字幕 |

## [v1.5.0-preview.1](https://github.com/zmbeacon/JingXu/releases/tag/v1.5.0-preview.1) · 运动接续、声音后期与逐帧检查（预览版）

- **运动接续**　可选 5、22 或 39 个保留帧和对应原声作为下一段参考。剪辑时按帧裁去重复区。
- **长片规划**　按已有动作说明逐段组织任务，网页可预览分批与用量。空间不足时可先取中间帧。
- **声音与字幕**　支持已有旁白、环境声、独立切点的声音柔化和同一镜头里的多句定时字幕。
- **检查与交付**　并排回放修改前后画面，标出黑场、长静音、画面跳变和音量突变，生成带清单的审片目录。

半小时音画校准逐个核对了 43,200 帧和两个声道的 86,400 个声音标记。另用 22 批离线演练验证断点续做，修改一段后复用了其余 149 段。

[设计计划](design/1.5.0-preview.1.md) · [验收记录 · 130 项测试](reports/1.5.0-preview.1.md) · [下载独立包](https://github.com/zmbeacon/JingXu/releases/download/v1.5.0-preview.1/JingXu-1.5.0-preview.1.zip)

## [v1.1.0](https://github.com/zmbeacon/JingXu/releases/tag/v1.1.0) · 阶段审片与单镜返修

- **提前审片**　随附示例的前两段完成后就能打开 24 秒预览，按镜头跳转、标记重拍并导出意见。
- **局部返修**　修改一个独立镜头时另存制作单，保留旧稿。需要接续上一镜的片段会列入影响范围。
- **节省空间**　中间音轨改用 ALAC 无损压缩，已有长素材可以直接按时间点取片。
- **分块回传**　为大文件增加分块核对，用量变化、失联与释放结果分开记录。

在同一份半小时静音计时卡测试中，中间 MOV 总量从约 357 MB 降到 12.4 MB。降幅只适用于这份静音样例。1.0 已完成的两段在升级后得到复用。

[设计计划](design/1.1.0.md) · [验收记录 · 52 项测试](reports/1.1.0.md) · [下载独立包](https://github.com/zmbeacon/JingXu/releases/download/v1.1.0/JingXu-1.1.0.zip)

## [v1.0.0](https://github.com/zmbeacon/JingXu/releases/tag/v1.0.0) · 一分钟离线试片与长片分段

- **自动分段**　按 24 帧/秒计算时间线，优先将长场景拆成 10 至 15 秒的片段。
- **离线演练**　输入定稿和参考信息，先检查镜头依赖、总时长与用量估算，再输出计时卡。
- **断点续做**　用同一份制作单再次运行，先比对已保存片段的内容摘要，合格的片段可以复用。
- **素材剪辑**　从本机读入已有视频，统一画幅和音轨后拼接，保留原素材。

半小时计时片由 150 段组成，共 43,200 帧。另检查了暂停、恢复、时间线和成片回读。

[设计计划](design/1.0.0.md) · [验收记录 · 31 项测试](reports/1.0.0.md) · [下载独立包](https://github.com/zmbeacon/JingXu/releases/download/v1.0.0/JingXu-1.0.0.zip)
