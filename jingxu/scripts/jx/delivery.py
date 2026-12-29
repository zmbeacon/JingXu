"""Constrained, chunked receipt of a specific task's files. No general-purpose remote paths."""
from __future__ import annotations

import json
import os
import re
import shutil
import uuid
from pathlib import Path

from . import media, screening
from .files import Error, atomic_bytes, file_digest, integer, read, require, safe_id, under, write

CHUNK_SIZE = 8*1024*1024


def validated_source(project, source):
    safe_id(project,"项目编号")
    base=f"/content/drive/MyDrive/JingXu/{project}/h3/"
    require(isinstance(source,str) and source.startswith(base), "回传路径越界。", "bad_delivery")
    rel=source[len(base):]
    allowed=(r"exports/film-[0-9a-f]{16}(?:-[0-9a-f]{8})?\.mp4|"
             r"screenings/[0-9a-f]{24}/(?:screening\.json|review\.mp4)")
    require(re.fullmatch(allowed,rel), "回传文件名异常。", "bad_delivery")
    return source


def piece_script(project,job,remote_file,start,count):
    source=validated_source(project,remote_file)
    require(re.fullmatch(r"jx-[0-9a-f]{16}",job), "传输任务名无效。")
    integer(start,0,2**40,"分块起点")
    integer(count,1,CHUNK_SIZE,"分块长度")
    # Pass only validated ASCII constants, never prompts or local file names.
    meta={"file":source,"offset":start,"length":count,"out":f"/content/{job}.piece"}
    return ("# JINGXU_SLICE " + json.dumps(meta,separators=(",",":")) + "\n" +
            f"""from pathlib import Path
with Path({source!r}).open('rb') as jx_input:
    jx_input.seek({start})
    jx_slice = jx_input.read({count})
    if len(jx_slice) != {count}:
        raise RuntimeError('JingXu transfer truncated')
    Path('/content/{job}.piece').write_bytes(jx_slice)
del jx_slice
""")


class Puller:
    def __init__(self, client, job, project, tmp, budget, local_bytes):
        self.client, self.job, self.project = client, job, project
        self.tmp, self.budget, self.available = Path(tmp),budget,local_bytes

    def room(self,size,directory):
        require(type(size) is int and size>=0 and size<=self.available, "超出本次本地回传额度。","local_limit")
        require(shutil.disk_usage(directory).free > size + 64*1024**2, "本地剩余空间不足。","local_limit")

    def get(self, source, dest, expected, digest):
        src=validated_source(self.project,source)
        require(isinstance(digest,str) and re.fullmatch("[a-f0-9]{64}",digest), "成片摘要无效。","bad_delivery")
        integer(expected,1,2**40,"文件字节")
        if dest.is_file() and dest.stat().st_size==expected and file_digest(dest)==digest:
            return
        dest.parent.mkdir(parents=True,exist_ok=True)
        self.room(expected,dest.parent)
        stage=dest.with_name(f".{uuid.uuid4().hex}.receiving")
        chunk=self.tmp/"piece.bin"
        try:
            with stage.open("xb") as out:
                for start in range(0,expected,CHUNK_SIZE):
                    count=min(CHUNK_SIZE,expected-start)
                    remote=src
                    for attempt in range(2):
                        chunk.unlink(missing_ok=True)
                        try:
                            if expected>CHUNK_SIZE:
                                code=self.tmp/"piece.py"
                                code.write_text(piece_script(self.project,self.job,src,start,count),encoding="ascii")
                                remote=f"/content/{self.job}.piece"
                                self.client("exec","-s",self.job,"-f",code,"--timeout","40",
                                            timeout=min(60,self.budget.left(25)))
                            self.client("download","-s",self.job,remote,chunk,timeout=min(90,self.budget.left(20)))
                            require(chunk.is_file() and chunk.stat().st_size==count,
                                    "本次分块传输不完整。","incomplete_chunk")
                            break
                        except Error as exc:
                            if attempt or exc.code not in {"cloud_cli","cloud_timeout","incomplete_chunk"}:
                                raise
                    with chunk.open("rb") as srcfile:
                        shutil.copyfileobj(srcfile,out,length=2**20)
                out.flush()
                os.fsync(out.fileno())
            require(stage.stat().st_size==expected and file_digest(stage)==digest, "回传校验不通过。","bad_delivery")
            os.replace(stage,dest)
            self.available-=expected
        finally:
            stage.unlink(missing_ok=True)
            chunk.unlink(missing_ok=True)

    def get_screen(self, base, plan, info):
        rid=info["id"]
        require(isinstance(rid,str) and re.fullmatch("[a-f0-9]{24}",rid), "审片版本号无效。","bad_delivery")
        directory=under(base,f"h3/screenings/{rid}")
        prefix=f"/content/drive/MyDrive/JingXu/{self.project}/h3/screenings/{rid}/"
        directory.mkdir(parents=True,exist_ok=True)
        self.room(info["bytes"]+info["data_bytes"],directory)
        metadata=self.tmp/"downloaded-screening.json"
        self.get(prefix+"screening.json",metadata,info["data_bytes"],info["data_sha256"])
        doc=read(metadata,limit=32*1024**2)
        require(doc["project"]==self.project and doc["kind"]=="h3" and doc["id"]==rid and
                doc["revision"]==plan["revision"] and doc["videoSHA256"]==info["sha256"] and
                doc["videoBytes"]==info["bytes"] and doc["readyFrames"]==info["frames"]
                and [s["id"] for s in doc["shots"]]==[s["id"] for s in plan["shots"]],
                "审片记录与制作单不匹配。","bad_delivery")
        video=under(directory,"review.mp4")
        self.get(prefix+"review.mp4",video,info["bytes"],info["sha256"])
        write(under(directory,"screening.json"),doc)
        if doc.get("cues"):
            atomic_bytes(under(directory,"review.srt"),media.subtitles(doc["cues"]))
        index=under(directory,"index.html")
        # Never run a downloaded HTML page. Build with this installed version's trusted player.
        atomic_bytes(index,screening.render_page(doc,video))
        return str(index)


def deliver(client, tmp, root, budget, state, plan, *, fetch=False, preview=True, local_mib=32):
    cap=integer(local_mib,1,8192,"回传 MiB")*1024**2
    report=state["report"]
    name=state["job"]
    pull=Puller(client,name,plan["project"],tmp,budget,cap)
    state["delivery_notes"]=[]
    # An explicit full-film request takes priority over the optional local review copy.
    if fetch and report["status"]=="complete":
        if report["output_bytes"]<=cap:
            local=under(root,name+".mp4")
            try:
                pull.get(report["output"],local,report["output_bytes"],report["sha256"])
                state["local"]=str(local)
                if plan["subtitles"]:
                    atomic_bytes(local.with_suffix(".srt"),media.subtitles(plan["subtitles"]))
            except Error as exc:
                if exc.code not in ("budget","local_limit"):
                    raise
                state["delivery_notes"].append("时间或本地磁盘不足，保留云端原片。")
        else:
            state["delivery_notes"].append(f"成片超过 {local_mib} MiB 回传限额，保留云端原片。")
    if preview and report.get("screening"):
        try:
            state["review"]=pull.get_screen(root.parent,plan,report["screening"])
        except Error as exc:
            if exc.code not in ("budget","local_limit"):
                raise
            state["delivery_notes"].append("预览超过剩余时间或本地额度，请从 Drive 取回审片目录。")
