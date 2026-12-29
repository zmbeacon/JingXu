"""Double-clickable, offline-only sample. Does not install anything."""
import os
from pathlib import Path
import sys

os.environ["JINGXU_OFFLINE"] = "1"
sys.dont_write_bytecode = True
root = Path(__file__).resolve().parent
sys.path.insert(0, str(root / "jingxu" / "scripts"))
from jx.cli import main
from jx.files import read
from jx.plan import get_plan, project_dir
from jx.production import latest


def start():
    target = root / "offline-example"
    sheet = target / "project.json"
    result = main(["doctor"])
    if result:
        return result
    if not sheet.exists():
        result = main(["init", str(target)])
        if result:
            return result
    if sheet.read_bytes() != (root/"jingxu"/"assets"/"letter.json").read_bytes():
        print("演示目录内的制作单已被调整。请改用技能处理自己的制作单，或在新目录解压干净的发行包。")
        return 2
    for cmd in (["plan",str(sheet),"--short"], ["demo",str(sheet)]):
        result = main(cmd)
        if result:
            return result
    state=latest(project_dir(sheet,get_plan(sheet))/"demo")
    print("\n一分钟测试片已完成。只含计时图案和静音，不是模型生成的视频。")
    print("视频",state["output"])
    if state.get("subtitles"):
        print("外挂字幕",state["subtitles"])
    if state.get("screening"):
        print("双击此网页逐镜审片，字幕已自动匹配",state["screening"]["index"])
        print("可直接播放的 MP4",state["screening"]["video"])
    return 0


if __name__=="__main__":
    raise SystemExit(start())
