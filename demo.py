"""Beginner entry. An offline lock is set before the production modules are imported."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import sys

sys.dont_write_bytecode = True
os.environ["JINGXU_OFFLINE"] = "1"
ROOT = Path(__file__).resolve().parent
SKILL = ROOT / "jingxu"
sys.path.insert(0, str(SKILL / "scripts"))

from jx import VERSION
from jx.cli import dispatch, parser
from jx.files import Error, file_digest, require, under
from jx.finishing import finish
from jx.plan import get_plan
from jx.readiness import local_test
from jx.rehearsal import rehearse


def offer(source, folder, name):
    """Keep convenient local copies. Never overwrite even a user-edited example."""
    item = Path(source)
    dest = under(folder, name)
    if dest.exists() or dest.is_symlink():
        require(
            not dest.is_symlink() and dest.is_file() and file_digest(item) == file_digest(dest),
            f"样片目录的 {name} 已有其他内容，未覆盖。请在独立目录解压试用。",
        )
        return dest
    with item.open("rb") as original, dest.open("xb") as out:
        shutil.copyfileobj(original, out, length=1024 * 1024)
    require(file_digest(dest) == file_digest(item), "简易副本保存不完整，请检查磁盘。")
    return dest


def start(open_page=False):
    print(f"\n镜序 {VERSION}　|　一分钟本地演练\n")
    print("只用本地工具和静音测试卡。不会连接账号、申请显卡或下载模型。", flush=True)
    print("[1/4] 正在试做两秒短片，检查本机环境。", flush=True)
    result = local_test()
    if not result["passed"]:
        hint = result["problem"]["message"]
        if result.get("missing"):
            hint += "\n缺少 " + "、".join(name for group in result["missing"].values() for name in group)
        raise Error(hint + "\n请让 Agent 阅读 jingxu/references/首次使用.md，检查 FFmpeg 与 ffprobe。")
    folder = under(ROOT, "offline-example")
    folder.mkdir(exist_ok=True)
    sheet = under(folder, "project.json")
    if not sheet.exists():
        dispatch(parser().parse_args(["init", str(folder), "--template", "motion"]))
    require(
        not sheet.is_symlink() and sheet.read_bytes() == (SKILL / "assets" / "motion.json").read_bytes(),
        "演示制作单已有改动，已原样保留。请另行使用技能制作，或解压到新目录再试。",
    )
    plan = get_plan(sheet)
    print("[2/4] 正在校对分段和接续。共 5 段、7 句字幕、60 秒。", flush=True)

    def progress(event):
        if event["status"] == "recorded":
            print(
                f"      已就绪 {event['new'] + event['reused']}/{event['total']}　{event['current']}",
                flush=True,
            )

    state = rehearse(sheet, plan, notify=progress)
    require(state["status"] == "complete", "演练在分段边界暂停。再次运行即可继续。")
    print("[3/4] 正在封装字幕和检查时长。", flush=True)
    master = finish(sheet, plan, kind="rehearsal")
    report = state["screening"]
    offer(master["output"], folder, "film.mp4")
    offer(master["subtitles"], folder, "film.srt")
    offer(report["video"], folder, "review.mp4")
    offer(report["subtitles"], folder, "review.srt")
    page = offer(report["index"], folder, "index.html")
    print(f"[4/4] 校验完成。新做 {state['new']} 段，复用 {state['reused']} 段。\n")
    print("双击 offline-example 目录里的 index.html，可以逐镜回放和导出意见。")
    print("带字幕的计时样片", folder / "film.mp4")
    print("审片网页", page)
    if open_page and os.name == "nt" and os.environ.get("JINGXU_NO_BROWSER") != "1":
        try:
            os.startfile(os.fspath(page))
        except OSError:
            print("未能自动打开浏览器。请双击上方网页文件。")
    return 0


if __name__ == "__main__":
    args = argparse.ArgumentParser(description="镜序本地离线演练")
    args.add_argument("--open-page", action="store_true", help="完成后在 Windows 打开审片页")
    opt = args.parse_args()
    try:
        raise SystemExit(start(opt.open_page))
    except (Error, OSError, ValueError) as exc:
        print("\n演练停下了。", str(exc), file=sys.stderr)
        raise SystemExit(2) from None
