"""Only called on the newly completed indexed path. No directory or preview polling."""

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from intent import plan, ZONE
from tick import snapshot, require

HERE = Path(__file__).resolve().parent
DEST = {"calendar": "目标日历", "reminder": "默认提醒事项清单"}
LABEL = {
    "verified": "已创建并核对",
    "existing": "已有同名同时间记录，未重复创建",
    "ready": "待写入",
    "failed": "写入或核对失败，需检查",
    "unavailable": "无法确认目标，未执行写入",
    "expired": "已过期，未写入",
    "pending": "未写入",
}


def call_apple(operation, target, item, marker, expires):
    require(operation in ("check", "commit") and target in DEST)
    timeout = min(45, int(expires - time.time()))
    require(timeout > 0)
    # Shell syntax, quotes or speech cannot become AppleScript code.
    settings = json.loads(snapshot(HERE.parent / "private/config.json", 8192))
    args = [
        "/usr/bin/osascript",
        str(HERE / "apple_actions.applescript"),
        operation,
        target,
        item["title"],
        str(item["start"]),
        str(item["end"]),
        marker,
        str(expires),
        settings["calendar"],
        settings["reminders"],
    ]
    proc = subprocess.run(
        args,
        check=True,
        timeout=timeout,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        env={"HOME": str(Path.home()), "PATH": "/usr/bin:/bin"},
    )
    result = proc.stdout.decode().strip()
    require(
        result
        in (("ready", "existing") if operation == "check" else ("verified", "existing"))
    )
    return result


def store(path, content):
    tmp = path.with_name(path.name + ".new")
    with tmp.open("xb") as out:
        os.fchmod(out.fileno(), 0o600)
        out.write(content.encode())
        out.flush()
        os.fsync(out.fileno())
    os.replace(tmp, path)


def deliver(folder, item, expires, adapter, clock=time.time):
    # A durable claim blocks repeated submissions, including ambiguous timeouts.
    ledger = folder / "apple.json"
    if ledger.exists():
        prior = json.loads(snapshot(ledger, 8192))
        require(prior["plan"] == item)
        return prior
    outcome = dict(
        plan=item, status="pending", targets={k: "pending" for k in item["targets"]}
    )

    def save():
        store(ledger, json.dumps(outcome, ensure_ascii=False))

    key = hashlib.sha256(
        (item["title"] + "|" + str(item["start"])).encode()
    ).hexdigest()
    marker = "OceanVault " + key[:24]
    save()
    for operation in ("check", "commit"):
        for kind in item["targets"]:
            if outcome["targets"][kind] == "existing":
                continue
            if clock() >= min(item["start"], expires):
                outcome["targets"][kind] = "expired"
            else:
                try:
                    result = adapter(operation, kind, item, marker, expires)
                    require(
                        result
                        in (
                            ("ready", "existing")
                            if operation == "check"
                            else ("verified", "existing")
                        )
                    )
                    outcome["targets"][kind] = result
                except Exception:
                    outcome["targets"][kind] = (
                        "unavailable" if operation == "check" else "failed"
                    )
            save()
        if operation == "check" and any(
            v not in ("ready", "existing") for v in outcome["targets"].values()
        ):
            break
    success = sum(v in ("verified", "existing") for v in outcome["targets"].values())
    outcome["status"] = (
        "complete"
        if success == len(item["targets"])
        else ("partial" if success else "review")
    )
    save()
    return outcome


def format_status(item, result):
    start = dt.datetime.fromtimestamp(item["start"], ZONE)
    end = dt.datetime.fromtimestamp(item["end"], ZONE)
    title = item["title"]
    when = start.strftime("%Y-%m-%d %H:%M")
    lines = [f"## {title}", "", f"上海时间 {when}"]
    if "calendar" in item["targets"]:
        lines[-1] += " 至 " + end.strftime(
            "%H:%M" if end.date() == start.date() else "%Y-%m-%d %H:%M"
        )
        if item["default_duration"]:
            lines[-1] += "（默认 30 分钟）"
    lines += [""] + [f"- {DEST[k]}　{LABEL[v]}" for k, v in result["targets"].items()]
    return "\n".join(lines)


def process(folder, stamp, digest, deadline, adapter=call_apple):
    doc = json.loads(snapshot(folder / "minutes.json", 1024 * 1024))
    require(
        doc["_meta"]["sha256"] == digest and doc["_meta"]["collection"] == "indexed"
    )
    require(snapshot(folder / "COMPLETE", 65) == (digest + "\n").encode())
    item = plan(doc["_transcript"], stamp)
    if item is None:
        return "complete"
    if item["status"] == "review":
        outcome = dict(status="review", targets={})
        section = (
            "## 待确认\n\n录音里的安排不够明确，未自动写入。请核对标题、日期和时间。"
        )
    else:
        outcome = deliver(folder, item, deadline, adapter)
        section = format_status(item, outcome)
    # Preserve the original ASR and COMPLETE proof. Publish a separate delivery report.
    original = snapshot(folder / "minutes.md", 1024 * 1024).decode()
    head, sep, transcript = original.partition("## 语音转写（待核对）")
    require(sep)
    head = head.split("## 开头摘录", 1)[0]
    head = head.replace("## 待办\n", "## 待办建议（以写入结果为准）\n").replace(
        "## 日程\n", "## 日程建议（以写入结果为准）\n"
    )
    report = head.rstrip() + "\n\n" + section + "\n\n" + sep + transcript
    store(folder / "delivery.md", report)
    return "complete" if outcome["status"] == "complete" else "needs-review"


def dispatch_new(state, trial, active):
    # No previous samples, manual single mode, synthetic labs or historical replay.
    policy = HERE / ".live/apple-enabled.json"
    if state != HERE / ".live" or active["single"] or not policy.exists():
        return "complete"
    cutoff = json.loads(snapshot(policy, 512))
    if not cutoff.get("actions", False):
        return "complete"
    if active["stamp"] <= cutoff["after"] or active["key"] <= cutoff["cursor"]:
        return "complete"
    require(trial == state / active["trial"])
    return process(trial / "preview", active["stamp"], active["digest"], active["end"])
