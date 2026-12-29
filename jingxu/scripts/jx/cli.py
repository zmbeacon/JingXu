"""Human-oriented help, structured results and no implicit network operations."""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sys
from pathlib import Path

from . import FPS, VERSION, cloud, media
from .files import Error, integer, read, require, safe_id, under, write
from .finishing import finish
from . import estimates
from .locations import localize
from .plan import cautions, estimate, get_plan, project_dir, suggestions
from .production import Cards, Clips, latest, local_status, produce, request_pause
from .revisions import propose, recut

SKILL = Path(__file__).resolve().parents[2]


def output(data, stream=None):
    print(
        json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False),
        file=stream or sys.stdout,
        flush=True,
    )


def doctor():
    windows = os.name == "nt"
    tools = {k: bool(shutil.which(k)) for k in ["ffmpeg", "ffprobe", "colab"]}
    first = []
    if not tools["ffmpeg"] or not tools["ffprobe"]:
        first.append("本机生成测试片或执行剪辑需要 FFmpeg、ffprobe。")
    if windows:
        first.append("Windows 可离线使用。真实 Colab 操作请从 WSL2 中运行并在 Linux 内检查 CLI。")
    if not tools["colab"]:
        first.append("如需真实制作，在 Linux 或 macOS 准备 Python 3.12+ 和官方 google-colab-cli。")
    first.append("首次使用前请阅读 references/首次使用.md。此检查没有连接 Colab。")
    return {
        "tool": "镜序 JingXu",
        "version": VERSION,
        "platform": platform.system(),
        "python": platform.python_version(),
        "tools_on_path": tools,
        "offline_lock": os.environ.get("JINGXU_OFFLINE") == "1",
        "cloud_checked": False,
        "instructions": first,
    }


def parser():
    p = argparse.ArgumentParser(prog="jingxu", description="镜序 · 将定稿做成影片。默认离线。")
    p.add_argument("--version", action="version", version="JingXu " + VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)
    health = sub.add_parser("doctor", help="仅查看本地环境，不联网")
    health.add_argument(
        "--test-media", action="store_true", help="实际试做两秒合成片，检测本地编解码和接缝检查"
    )
    prep = sub.add_parser("prepare", help="本地截取短参考，画面与声音分别另存")
    prep.add_argument("source", type=Path, help="本地已有素材")
    prep.add_argument("--to", type=Path, required=True, help="项目下的素材目录")
    prep.add_argument("--kind", choices=["video", "audio"], required=True, help="只保留画面或只保留声音")
    prep.add_argument("--start", type=float, default=0, help="从第几秒开始")
    prep.add_argument("--seconds", type=float, required=True, help="提取 2 至 15 秒")
    init = sub.add_parser("init", help="新建制作单示例，不覆盖现有文件")
    init.add_argument("folder", type=Path)
    init.add_argument(
        "--template",
        choices=["letter", "motion", "coast30"],
        default="letter",
        help="一分钟接力 letter、一分钟运动 motion 或三十分钟长片 coast30",
    )
    check = sub.add_parser("plan", help="核对制作单和素材，列出帧数及情景估算")
    check.add_argument("--rate", type=float, default=6.73, help="每小时 CU 费率")
    check.add_argument("--per-ten", type=float, default=370, help="生成 10 秒画面耗时多少秒")
    check.add_argument("--attempts", type=float, default=1, help="每镜平均尝试次数")
    check.add_argument("--setup-min", type=float, default=6)
    check.add_argument("--minutes", type=int, default=90, help="按每次可用分钟数估算分批，默认 90")
    check.add_argument("--max-cu", type=float, help="每批 CU 情景上限，单纯估算")
    check.add_argument("--batches", action="store_true", help="列出每批首尾镜头和估算")
    check.add_argument("--timing", type=Path, help="按已取回的 H3 作业回执估算同类型镜头")
    check.add_argument("--short", action="store_true", help="不列出每个片段")
    check.add_argument("--save", action="store_true", help="另存完整剪辑计划")
    demo = sub.add_parser("demo", help="离线合成带测试标识的计时样片")
    rehearse = sub.add_parser("rehearse", help="离线演练作业打包、参考素材、节点接线与剪辑")
    edit = sub.add_parser("edit", help="按单剪辑自己已有的素材，不调用模型")
    edit.add_argument("--clips", type=Path, help="以片段编号命名的素材目录。指定 source 时可省略")
    status = sub.add_parser("status", help="查看本地留存的执行回执")
    status.add_argument(
        "--kind", choices=["demo", "import", "cloud", "finish", "rehearsal"], default="demo"
    )
    pause = sub.add_parser("pause", help="请求正在运行的项目在当前片段后暂停")
    pause.add_argument("--kind", choices=["demo", "import", "cloud", "rehearsal"], default="demo")
    revise = sub.add_parser("revise", help="预览单镜重拍和后续影响，另存新的制作单")
    revise.add_argument("--shot", action="append", default=[], help="完整片段编号，可重复")
    revise.add_argument("--review", type=Path, help="读取审片页导出的决定")
    revise.add_argument("--prompt", help="只修改这一段的画面描述")
    revise.add_argument("--seed", type=int, help="指定新种子，缺省递增")
    revise.add_argument("--write", action="store_true", help="另存制作单，仍不启动生成")
    swap = sub.add_parser("recut", help="更换一段本地素材，保留时间线和字幕")
    swap.add_argument("--shot", required=True, help="要替换的完整分段编号")
    swap.add_argument("--source-in", type=float, default=0, help="新素材使用的起始秒数")
    pick = swap.add_mutually_exclusive_group(required=True)
    pick.add_argument("--source", help="制作单所在目录内的相对视频路径")
    pick.add_argument("--clear", action="store_true", help="撤销该分段的替换")
    swap.add_argument("--write", action="store_true", help="另存新制作单，不修改旧稿")
    verify = sub.add_parser("verify", help="离线解码并校验本地交付文件")
    verify.add_argument("video", type=Path)
    verify.add_argument("--frames", required=True, type=int)
    bundle = sub.add_parser("export", help="生成离线可携带的成片目录，不上传")
    bundle.add_argument("--to", type=Path, required=True, help="新的交付目录")
    bundle.add_argument("--compare", type=Path, help="同一时间线的旧版影片")
    bundle.add_argument("--small-previous", action="store_true", help="上一版只保留轻量对照副本")
    bundle.add_argument(
        "--review-from",
        choices=["import", "rehearsal", "demo", "cloud"],
        help="加入可标注的 review.html，指定原始剪辑来源。移除制作提示词",
    )
    bundle.add_argument("--local-mib", type=int, default=32, help="交付文件合计大小额度，默认 32 MiB")
    btest = sub.add_parser("check-bundle", help="检查已拷贝的成片目录和影片可播放性")
    btest.add_argument("folder", type=Path)
    master = sub.add_parser("finish", help="离线封装字幕和旁白，保留原版影片")
    qc = sub.add_parser("qc", help="本地逐帧检查、接缝对照和异常提示")
    for sp in (master, qc, bundle):
        src = sp.add_mutually_exclusive_group()
        src.add_argument(
            "--kind",
            choices=["demo", "import", "cloud", "finish", "rehearsal"],
            default="finish" if sp is bundle else "import",
            help="选择本地成片来源，默认使用 " + ("finish" if sp is bundle else "edit") + " 的成果",
        )
        src.add_argument("--video", type=Path, help="直接使用已下载的本地成片")
    master.add_argument("--voice", type=Path, help="已有旁白音频，仅在本机后期使用")
    master.add_argument("--start", type=float, default=0, help="旁白从第几秒开始")
    master.add_argument(
        "--mode",
        choices=["mix", "replace", "duck"],
        default="duck",
        help="混合、替换或在有旁白时自动压低原声",
    )
    master.add_argument("--voice-db", type=float, default=0, help="旁白音量增益，单位 dB")
    master.add_argument("--bed-db", type=float, default=-5, help="叠加旁白时原声音量增益，单位 dB")
    master.add_argument("--ambience", type=Path, help="覆盖整片的本地环境声，不循环、不上传")
    master.add_argument("--ambience-db", type=float, default=-14, help="环境声音量增益，默认 −14 dB")
    master.add_argument(
        "--declick-ms", type=int, default=0, help="在独立切点两侧柔化原声，0 到 50 毫秒。默认关闭"
    )
    master.add_argument("--no-embed", action="store_true", help="仅输出独立字幕文件")
    qc.add_argument("--compare", type=Path, help="同一时间线的上一版影片，用于同步对照")
    space = sub.add_parser("storage", help="只读统计项目空间，不清理文件")
    receive = sub.add_parser("receive", help="用已取回的文件和作业回执补齐成片，不启动新实例")
    origin = receive.add_mutually_exclusive_group(required=True)
    origin.add_argument("--file", type=Path, help="本地可读的成片 MP4")
    origin.add_argument("--drive-root", type=Path, help="本机可读的 MyDrive 根目录，按当前回执定位成片")
    receive.add_argument("--verify-only", action="store_true", help="原位校验并解码影片，无需再复制一份")
    receive.add_argument("--receipt", type=Path, help="取回的作业 JSON，默认使用本地相符的作业记录")
    receive.add_argument("--local-mib", type=int, default=32, help="允许落盘的完整片大小，单位 MiB")
    run = sub.add_parser("cloud", help="默认只预览。真实运行须有明确授权、预算和执行开关")
    run.add_argument("--execute", action="store_true", help="允许创建付费 Colab 机器")
    run.add_argument("--confirm", help="来自相同制作单、版本和预算选项的离线确认编号")
    run.add_argument("--allow-drive", action="store_true", help="明确同意挂载 Drive")
    run.add_argument("--accept-h3", action="store_true", help="已确认模型许可适用且本人同意")
    run.add_argument("--max-cu", type=float, help="本次 CU 预算，按当前费率留余量")
    run.add_argument("--minutes", type=int, default=90)
    run.add_argument("--cache-models", action="store_true", help="将模型另存至 Drive，增加同步时间")
    run.add_argument("--fetch", action="store_true", help="优先取回成片，在本机额度内分块下载")
    run.add_argument("--local-mib", type=int, default=32, help="本次回传文件大小预算，默认 32 MiB")
    review_opts = run.add_mutually_exclusive_group()
    review_opts.add_argument("--no-review", action="store_true", help="不取回轻量审片目录，仅保存回执")
    review_opts.add_argument("--stills-only", action="store_true", help="审片只取中间帧与分镜信息")
    stills = sub.add_parser("stills", help="从本地已有审片记录生成单文件静帧初审页")
    stills.add_argument("--kind", choices=["demo", "rehearsal", "import", "cloud"], default="import")
    for sp in [
        check,
        demo,
        edit,
        status,
        run,
        pause,
        revise,
        master,
        qc,
        space,
        receive,
        rehearse,
        swap,
        bundle,
        stills,
    ]:
        sp.add_argument("manifest", type=Path, help="已确认的 JSON 制作单")
    for sp in [check, demo, edit, run, rehearse]:
        sp.add_argument("--limit", type=int, help="本批最多新做几段，重复原命令即可继续")
    return p


def dispatch(args):
    if args.cmd == "doctor":
        result = doctor()
        if args.test_media:
            from .readiness import local_test

            result["local_test"] = local_test()
        return result
    if args.cmd == "prepare":
        from .reference_prep import prepare

        return prepare(args.source, args.to, args.kind, start=args.start, seconds=args.seconds)
    if args.cmd == "init":
        root = args.folder.resolve()
        doc = root / "project.json"
        root.mkdir(parents=True, exist_ok=True)
        require(not doc.exists() and not doc.is_symlink(), "已存在 project.json，未覆盖。")
        with doc.open("xb") as stream:
            stream.write((SKILL / "assets" / (args.template + ".json")).read_bytes())
        return {
            "created": str(doc),
            "seconds": read(doc)["seconds"],
            "message": "制作单示例已创建。替换为已确认的内容后先运行 plan。",
        }
    if args.cmd == "verify":
        return media.verify(args.video, integer(args.frames, 1, 1800 * FPS, "frames"), decode=True)
    if args.cmd == "check-bundle":
        from .bundles import bundle_check

        return bundle_check(args.folder)
    if args.cmd == "revise":
        return propose(
            args.manifest,
            shots=args.shot,
            review=args.review,
            seed=args.seed,
            prompt=args.prompt,
            write_changes=args.write,
        )
    if args.cmd == "recut":
        return recut(
            args.manifest,
            args.shot,
            source=args.source,
            source_in=args.source_in,
            clear=args.clear,
            write_changes=args.write,
        )
    if args.cmd in ("status", "pause", "storage"):
        val = read(args.manifest)
        require(isinstance(val, dict), "无效项目。")
        safe_id(val.get("project"))
        base = project_dir(args.manifest, val)
        if args.cmd == "storage":
            from .storage import inventory

            return inventory(base)
        try:
            revision = get_plan(args.manifest)["revision"]
        except Error:
            if args.cmd == "status" and args.kind == "cloud":
                other = latest(under(base, "cloud"))
                return {
                    "status": "unmatched",
                    "job": other.get("job"),
                    "released": other.get("released"),
                    "message": "当前素材或制作单已改变，无法比对版本。仅列项目最近会话，供核对停机。",
                }
            raise
        if args.cmd == "pause":
            return request_pause(base, args.kind, revision)
        result = localize(base, args.kind, local_status(under(base, args.kind), args.kind, revision))
        if args.kind == "cloud":
            from .locations import cloud_status

            return cloud_status(base, revision, result)
        return result
    plan = get_plan(args.manifest)
    base = project_dir(args.manifest, plan)
    if args.cmd == "stills":
        from .screening import stills_page

        return stills_page(base, plan, args.kind)
    if args.cmd == "export":
        from .bundles import export_bundle

        return export_bundle(
            args.manifest,
            plan,
            args.to,
            kind=args.kind,
            video=args.video,
            compare=args.compare,
            small_previous=args.small_previous,
            review_from=args.review_from,
            local_mib=args.local_mib,
        )
    if args.cmd == "receive":
        from .delivery import receive

        return receive(
            under(base, "cloud"),
            plan,
            args.file,
            receipt=args.receipt,
            local_mib=args.local_mib,
            drive_root=args.drive_root,
            verify_only=args.verify_only,
        )
    if args.cmd == "finish":
        return finish(
            args.manifest,
            plan,
            video=args.video,
            kind=args.kind,
            voice=args.voice,
            start=args.start,
            mode=args.mode,
            voice_db=args.voice_db,
            bed_db=args.bed_db,
            embed=not args.no_embed,
            ambience=args.ambience,
            ambience_db=args.ambience_db,
            declick_ms=args.declick_ms,
        )
    if args.cmd == "qc":
        from .quality import inspect_cut

        return inspect_cut(args.manifest, plan, video=args.video, kind=args.kind, compare=args.compare)
    if args.cmd == "plan":
        summary = {
            k: plan[k]
            for k in ("title", "project", "revision", "aspect", "canvas", "frames", "fps", "seconds")
        }
        summary["count"] = len(plan["shots"])
        summary["warnings"] = cautions(plan)
        summary["suggestions"] = suggestions(plan)
        summary["estimate"] = estimate(plan, args.rate, args.per_ten, args.attempts, args.setup_min)
        profiles = estimates.calibrate(args.timing, plan) if args.timing else None
        projection = estimates.forecast(
            plan,
            unit_rate=args.rate,
            sec_per_10=args.per_ten,
            attempts=args.attempts,
            setup_minutes=args.setup_min,
            minutes=args.minutes,
            max_cu=args.max_cu,
            limit=args.limit,
            profiles=profiles,
        )
        summary["forecast"] = projection if args.batches else estimates.summary(projection)
        if not args.short:
            summary["shots"] = [
                {
                    k: s[k]
                    for k in (
                        "id",
                        "start",
                        "mode",
                        "parent",
                        "frames",
                        "raw_frames",
                        "trim_in",
                        "trim_out",
                    )
                }
                for s in plan["shots"]
            ]
        if args.save:
            target = under(base, f"plans/{plan['revision']}.json")
            write(target, plan)
            summary["plan_path"] = str(target)
            summary.update(estimates.save_forecast(base, projection))
            from .planning import save_board

            summary["page"] = save_board(plan, projection, summary["forecast_file"])
        return summary
    if args.limit is not None:
        integer(args.limit, 1, 450, "limit")
    if args.cmd == "rehearse":
        from .rehearsal import rehearse

        return rehearse(
            args.manifest,
            plan,
            limit=args.limit,
            notify=lambda state: print(
                state["status"], state.get("current", ""), file=sys.stderr, flush=True
            ),
        )
    if args.cmd == "cloud":
        return cloud.run(
            args.manifest,
            plan,
            execute=args.execute,
            allow_drive=args.allow_drive,
            accept_h3=args.accept_h3,
            max_cu=args.max_cu,
            minutes=args.minutes,
            limit=args.limit,
            cache=args.cache_models,
            fetch=args.fetch,
            review_copy=not args.no_review,
            stills_only=args.stills_only,
            local_mib=args.local_mib,
            confirm=args.confirm,
        )
    provider = (
        Cards(plan)
        if args.cmd == "demo"
        else Clips(plan, args.clips, base=args.manifest.resolve().parent)
    )
    return produce(
        plan,
        base,
        provider,
        limit=args.limit,
        notify=lambda data: print(
            f"{data['status']} {data.get('current', '')} {data['new'] + data['reused']}/{data['total']}",
            file=sys.stderr,
            flush=True,
        ),
    )


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    args = parser().parse_args(argv)
    try:
        result = dispatch(args)
        output(result)
        return 0
    except Error as exc:
        output({"error": exc.code, "message": str(exc)}, sys.stderr)
        return 2
    except KeyboardInterrupt:
        output(
            {"error": "stopped", "message": "操作被中止。查看 status 以确认已完成片段和停机情况。"},
            sys.stderr,
        )
        return 130
    except (OSError, ValueError, KeyError, TypeError) as exc:
        output({"error": type(exc).__name__, "message": str(exc)[:460]}, sys.stderr)
        return 3
