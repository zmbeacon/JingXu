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
from .plan import cautions, estimate, get_plan, project_dir
from .production import Cards, Clips, latest, produce, request_pause
from .revisions import propose

SKILL = Path(__file__).resolve().parents[2]


def output(data, stream=None):
    print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False), file=stream or sys.stdout, flush=True)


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
    return {"tool":"镜序 JingXu", "version":VERSION, "platform":platform.system(),
            "python":platform.python_version(), "tools_on_path":tools,
            "offline_lock":os.environ.get("JINGXU_OFFLINE") == "1",
            "cloud_checked":False, "instructions":first}


def parser():
    p = argparse.ArgumentParser(prog="jingxu", description="镜序 · 将定稿做成影片。默认离线。")
    p.add_argument("--version", action="version", version="JingXu " + VERSION)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="仅查看本地环境，不联网")
    init = sub.add_parser("init", help="新建一分钟制作单示例，不覆盖现有文件")
    init.add_argument("folder", type=Path)
    check = sub.add_parser("plan", help="核对制作单和素材，列出帧数及情景估算")
    check.add_argument("--rate", type=float, default=6.73, help="每小时 CU 费率")
    check.add_argument("--per-ten", type=float, default=370, help="生成 10 秒画面耗时多少秒")
    check.add_argument("--attempts", type=float, default=1, help="每镜平均尝试次数")
    check.add_argument("--setup-min", type=float, default=6)
    check.add_argument("--short", action="store_true", help="不列出每个片段")
    check.add_argument("--save", action="store_true", help="另存完整剪辑计划")
    demo = sub.add_parser("demo", help="离线合成带测试标识的计时样片")
    edit = sub.add_parser("edit", help="按单剪辑自己已有的素材，不调用模型")
    edit.add_argument("--clips", type=Path, help="以片段编号命名的素材目录。指定 source 时可省略")
    status = sub.add_parser("status", help="查看本地留存的执行回执")
    status.add_argument("--kind", choices=["demo","import","cloud"], default="demo")
    pause = sub.add_parser("pause", help="请求正在运行的项目在当前片段后暂停")
    pause.add_argument("--kind", choices=["demo","import","cloud"], default="demo")
    revise = sub.add_parser("revise", help="预览单镜重拍和后续影响，另存新的制作单")
    revise.add_argument("--shot", action="append", default=[], help="完整片段编号，可重复")
    revise.add_argument("--review", type=Path, help="读取审片页导出的决定")
    revise.add_argument("--prompt", help="只修改这一段的画面描述")
    revise.add_argument("--seed", type=int, help="指定新种子，缺省递增")
    revise.add_argument("--write", action="store_true", help="另存制作单，仍不启动生成")
    verify = sub.add_parser("verify", help="离线解码并校验本地交付文件")
    verify.add_argument("video", type=Path)
    verify.add_argument("--frames", required=True, type=int)
    run = sub.add_parser("cloud", help="默认只预览。真实运行须有明确授权、预算和执行开关")
    run.add_argument("--execute", action="store_true", help="允许创建付费 Colab 机器")
    run.add_argument("--allow-drive", action="store_true", help="明确同意挂载 Drive")
    run.add_argument("--accept-h3", action="store_true", help="已确认模型许可适用且本人同意")
    run.add_argument("--max-cu", type=float, help="本次 CU 预算，按当前费率留余量")
    run.add_argument("--minutes", type=int, default=90)
    run.add_argument("--cache-models", action="store_true", help="将模型另存至 Drive，增加同步时间")
    run.add_argument("--fetch", action="store_true", help="优先取回成片，在本机额度内分块下载")
    run.add_argument("--local-mib",type=int,default=32,help="本次回传文件大小预算，默认 32 MiB")
    run.add_argument("--no-review",action="store_true",help="不取回轻量审片目录，仅保存回执")
    for sp in [check, demo, edit, status, run, pause, revise]:
        sp.add_argument("manifest", type=Path, help="已确认的 JSON 制作单")
    for sp in [demo, edit, run]:
        sp.add_argument("--limit", type=int, help="本批最多新做几段，重复原命令即可继续")
    return p


def dispatch(args):
    if args.cmd == "doctor":
        return doctor()
    if args.cmd == "init":
        root = args.folder.resolve()
        doc = root / "project.json"
        root.mkdir(parents=True, exist_ok=True)
        require(not doc.exists() and not doc.is_symlink(), "已存在 project.json，未覆盖。")
        with doc.open("xb") as stream:
            stream.write((SKILL/"assets"/"letter.json").read_bytes())
        return {"created": str(doc), "message":"一分钟示例已创建。替换为已确认的内容后先运行 plan。"}
    if args.cmd == "verify":
        return media.verify(args.video, integer(args.frames, 1, 1800*FPS, "frames"), decode=True)
    if args.cmd == "revise":
        return propose(args.manifest,shots=args.shot,review=args.review,
                       seed=args.seed,prompt=args.prompt,write_changes=args.write)
    if args.cmd in ("status","pause"):
        val = read(args.manifest)
        require(isinstance(val, dict), "无效项目。")
        safe_id(val.get("project"))
        base=project_dir(args.manifest,val)
        try:
            revision=get_plan(args.manifest)["revision"]
        except Error:
            if args.cmd=="status" and args.kind=="cloud":
                other=latest(under(base,"cloud"))
                return {"status":"unmatched","job":other.get("job"),"released":other.get("released"),
                        "message":"当前素材或制作单已改变，无法比对版本。仅列项目最近会话，供核对停机。"}
            raise
        if args.cmd == "pause":
            return request_pause(base,args.kind,revision)
        return latest(under(base, args.kind),revision)
    plan = get_plan(args.manifest)
    base = project_dir(args.manifest, plan)
    if args.cmd == "plan":
        summary = {k:plan[k] for k in ("title","project","revision","aspect","canvas","frames","fps","seconds")}
        summary["count"] = len(plan["shots"])
        summary["warnings"] = cautions(plan)
        summary["estimate"] = estimate(plan, args.rate, args.per_ten, args.attempts, args.setup_min)
        if not args.short:
            summary["shots"] = [{k:s[k] for k in ("id","start","mode","parent","frames","raw_frames","trim_in","trim_out")}
                                for s in plan["shots"]]
        if args.save:
            target = under(base, f"plans/{plan['revision']}.json")
            write(target, plan)
            summary["plan_path"] = str(target)
        return summary
    if args.limit is not None:
        integer(args.limit, 1, 450, "limit")
    if args.cmd == "cloud":
        return cloud.run(args.manifest, plan, execute=args.execute, allow_drive=args.allow_drive,
                         accept_h3=args.accept_h3, max_cu=args.max_cu, minutes=args.minutes, limit=args.limit,
                         cache=args.cache_models, fetch=args.fetch,
                         review_copy=not args.no_review, local_mib=args.local_mib)
    provider = Cards(plan) if args.cmd == "demo" else Clips(plan, args.clips, base=args.manifest.resolve().parent)
    return produce(plan, base, provider, limit=args.limit,
                   notify=lambda data: print(f"{data['status']} {data.get('current','')} "
                                             f"{data['new'] + data['reused']}/{data['total']}",
                                             file=sys.stderr, flush=True))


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
        output({"error":exc.code, "message":str(exc)}, sys.stderr)
        return 2
    except KeyboardInterrupt:
        output({"error":"stopped", "message":"操作被中止。查看 status 以确认已完成片段和停机情况。"},sys.stderr)
        return 130
    except (OSError, ValueError, KeyError, TypeError) as exc:
        output({"error":type(exc).__name__, "message":str(exc)[:460]}, sys.stderr)
        return 3
