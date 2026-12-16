"""Verify, decode and prepare a private preview."""

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import sys
import tempfile
import time


PILOT = Path(__file__).resolve().parent
SYNTHETIC = "结论：采用试点方案。提醒我明天发送纪要。安排明天14:30项目复盘。"


def require(ok):
    if not ok:
        raise ValueError("pilot invariant")


def private(path, mode, directory=False):
    s = path.lstat()
    require(s.st_uid == os.getuid() and stat.S_IMODE(s.st_mode) == mode)
    require(
        stat.S_ISDIR(s.st_mode)
        if directory
        else stat.S_ISREG(s.st_mode) and s.st_nlink == 1
    )
    return s


def snapshot(path, limit):
    def signature(s):
        return (
            s.st_dev,
            s.st_ino,
            s.st_mode,
            s.st_nlink,
            s.st_uid,
            s.st_size,
            s.st_mtime_ns,
            s.st_ctime_ns,
        )

    before = private(path, 0o600)
    require(0 < before.st_size <= limit)
    fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as src:
        require(signature(before) == signature(os.fstat(fd)))
        data = src.read(limit + 1)
        require(
            len(data) == before.st_size and signature(os.fstat(fd)) == signature(before)
        )
    require(signature(private(path, 0o600)) == signature(before))
    return data


def rules(text, day):
    """Narrow Mandarin prompts. Retain literal evidence, never guess an owner."""
    lines = [s.strip() for s in re.split(r"[。！？\n]", text) if s.strip()]
    require(lines)
    doc = dict(
        title="本地纪要预览",
        summary=lines[:2],
        decisions=[],
        action_items=[],
        events=[],
        open_questions=[],
    )

    def date(word):
        return (
            day + dt.timedelta(days=("今天", "明天", "后天").index(word))
        ).isoformat()

    for line in lines:
        decision = re.fullmatch(r"(?:结论|决定)[：:]?(.+)", line)
        task = re.fullmatch(r"提醒我(今天|明天|后天)(.+)", line)
        event = re.fullmatch(
            r"安排(今天|明天|后天)([01]?\d|2[0-3])[:：]([0-5]\d)(.+)", line
        )
        if decision:
            doc["decisions"].append(decision[1])
        elif task:
            doc["action_items"].append(
                dict(task=task[2], owner="未指定", due=date(task[1]), evidence=line)
            )
        elif event:
            doc["events"].append(
                dict(
                    title=event[4],
                    date=date(event[1]),
                    start=f"{int(event[2]):02d}:{event[3]}",
                    end=None,
                    location=None,
                    evidence=line,
                )
            )
    return doc


def indexed_cloud(wav, duration, stamp, end):
    """Use only the pinned upload worker. No provider fallback or model discovery."""
    import subprocess

    worker = PILOT / "cloud_asr.py"
    require(
        hashlib.sha256(worker.read_bytes()).hexdigest()
        == "420be6aec76e7b99bba47d279c0f1926355141f44d834c46deaabb430185d72b"
    )
    require(time.time() < end)
    env = dict(HOME=str(Path.home()), PATH="/usr/bin:/bin")
    subprocess.run(
        ["/usr/bin/python3", "-IBS", worker, wav, str(duration), str(stamp)],
        cwd=wav.parent,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        check=True,
        timeout=max(1, end - time.time()),
    )
    result = json.loads(snapshot(wav.parent / "cloud.json", 4 * 1024 * 1024))
    require(result["asr"] == ("deepseek" if duration <= 118 else "mimo"))
    require(result["llm"] == "deepseek-flash")
    return result


def preview_sample(trial, clock, receipt_hash, stamp, end, digest, fixture, mode):
    """Caller validates the authenticated receipt and source-specific time policy."""
    # A failed worker never silently retries or switches to synthetic ASR.
    with (trial / "worker.claim").open("xb") as claim:
        claim.write(receipt_hash.encode("ascii"))
        claim.flush()
        os.fsync(claim.fileno())
    require(mode == "indexed")
    indexed = True
    if indexed and not fixture:
        require(
            trial.parent == PILOT / ".live" and re.fullmatch("[0-9a-f]{32}", trial.name)
        )
        require(
            hashlib.sha256((PILOT.parent / "runner.py").read_bytes()).hexdigest()
            == "7410aeb3ce9e18b7d16dcca458c28df9c0d438a224cb0df616a4b35cae76d6ef"
        )
    runner = runpy.run_path(str(PILOT.parent / "runner.py"))
    sys.addaudithook(runner["deny_network"])
    if fixture:
        label = "synthetic-mock"

        def recognize(wav):
            return SYNTHETIC

    audio = snapshot(trial / "sample.m4a", 32 * 1024 * 1024)
    require(hashlib.sha256(audio).hexdigest() == digest)
    when = dt.datetime.fromtimestamp(stamp, runner["ZONE"])
    with tempfile.TemporaryDirectory(dir=trial) as tmp:
        work = Path(tmp)
        source = work / "input.m4a"
        with source.open("xb") as f:
            f.write(audio)
        info = runner["probe"](source)
        limit = 14400 if indexed else 118
        require(info["codec"] == "aac" and 1 <= info["duration"] <= limit)
        require(1 <= info["channels"] <= 2 and 8000 <= info["rate"] <= 96000)
        wav = work / "speech.wav"
        duration = runner["decode"](source, wav)
        require(
            1 <= duration <= limit
            and abs(duration - info["duration"]) <= max(0.25, info["duration"] * 0.01)
        )
        require(stamp <= clock() < end)
        day = when.date()
        if indexed and not fixture:
            cloud = indexed_cloud(wav, info["duration"], stamp, end)
            text, segments = cloud["text"], cloud["segments"]
            label, llm, doc = cloud["asr"], cloud["llm"], cloud["minutes"]
        else:
            text, segments = runner["transcribe"](wav, duration, recognize, {})
            doc, llm = rules(text, day), "none"
    runner["validate"](doc, day, text)
    meta = dict(
        source="sample.m4a",
        recorded_at=when.isoformat(),
        duration=duration,
        asr=label,
        llm=llm,
        segments=segments,
        device="unknown",
        collection=mode,
        closure_proven=False,
        scope="apple-voice-memos" if mode in ("snapshots", "indexed") else "strict",
        structure="bounded-local-rules",
        summary="first two excerpts",
        preview_only=True,
        sha256=digest,
    )
    if indexed and not fixture:
        meta.update(structure=llm, summary="generated")
    doc.update(_meta=meta, _transcript=text)
    md = f"> PREVIEW ONLY · {label} · local rules · device unknown\n\n"
    if mode == "indexed":
        md = ""
        doc["title"] = (
            "语音备忘录 · " + when.strftime("%Y-%m-%d %H:%M") + " · " + doc["title"]
        )
    md += runner["to_markdown"](doc, day, meta)
    if mode == "indexed":
        md = md.replace("## 逐字稿", "## 语音转写（待核对）", 1)
    calendar = runner["to_ics"](doc, digest)
    require(stamp <= clock() < end)
    preview = trial / "preview"
    preview.mkdir(mode=0o700)  # exclusive; never resume or merge a partial preview
    private(preview, 0o700, True)
    write = runner["write_file"]
    write(preview / "minutes.json", runner["encode_json"](doc))
    write(preview / "minutes.md", md)
    if calendar:
        # Passive text file, never opened/imported as a calendar.
        write(preview / "calendar.ics.txt", calendar)
    require(stamp <= clock() < end)
    write(preview / "COMPLETE", digest + "\n")
