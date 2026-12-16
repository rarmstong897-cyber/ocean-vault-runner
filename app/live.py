"""One serialized local tick. Cron cannot arm, reset a trial or choose a recording."""

import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from live_rpc import rpc, lock
from tick import private, snapshot, require, preview_sample

STORE = str(
    Path.home()
    / "Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings"
)
DRIVER = HERE / ".live/dispatch"


def write(path, obj):
    tmp = path.with_name(path.name + ".part")
    with tmp.open("x") as f:
        json.dump(obj, f, sort_keys=True)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def begin(key, stamp, single):
    return dict(
        trial=secrets.token_hex(16),
        key=key,
        stamp=stamp,
        single=single,
        end=int(time.time()) + 900,
        phase="observe",
    )


def link_preview(state, trial, stamp, digest):
    folder = state.parent / "纪要"
    folder.mkdir(mode=0o700, exist_ok=True)
    private(folder, 0o700, True)
    zone = datetime.timezone(datetime.timedelta(hours=8))
    name = datetime.datetime.fromtimestamp(stamp, zone).strftime("%Y-%m-%d %H.%M.%S")
    target = trial / "preview/delivery.md"
    if not target.exists():
        target = trial / "preview/minutes.md"
    private(target, 0o600)
    link = folder / (name + " " + digest[:12] + ".md")
    link.symlink_to(os.path.relpath(target, folder))


def preview(state, active, receipt_hash, scope):
    trial = state / active["trial"]
    private(trial, 0o700, True)
    receipt = snapshot(trial / "receipt", 2048)
    require(hashlib.sha256(receipt).hexdigest() == receipt_hash)
    fields = {k: active[k] for k in ("trial", "key", "stamp", "digest", "end")}
    require(json.loads(receipt) == dict(fields, scope="ov2:" + scope))
    require(active["stamp"] <= time.time() < active["end"])
    digest = active["digest"]
    require(re.fullmatch("[0-9a-f]{64}", digest))
    marker = state / ("sha-" + digest)
    if marker.exists():
        previous = snapshot(marker, 32).decode("ascii")
        require(re.fullmatch("[0-9a-f]{32}", previous))
        require(
            snapshot(state / previous / "preview/COMPLETE", 65)
            == (digest + "\n").encode()
        )
        return "duplicate"
    if state == HERE / ".live":
        # Only publish new indexed recordings. Historical/single runs cannot upload.
        policy = json.loads(snapshot(state / "apple-enabled.json", 512))
        require(
            not active["single"]
            and active["key"] > policy["cursor"]
            and active["stamp"] > policy["after"]
        )
    preview_sample(
        trial,
        time.time,
        receipt_hash,
        active["stamp"],
        active["end"],
        digest,
        state != HERE / ".live",
        "indexed",
    )
    require(snapshot(trial / "preview/COMPLETE", 65) == (digest + "\n").encode())
    from apple_actions import dispatch_new

    result = dispatch_new(state, trial, active)
    link_preview(state, trial, active["stamp"], digest)
    with marker.open("x") as f:
        f.write(active["trial"])
    return result


def advance(state, driver, cfg, scope):
    a = cfg["active"]
    require(re.fullmatch("[0-9a-f]{32}", a["trial"]))
    now = time.time()
    if now >= a["end"]:
        return "expired"
    require(now >= a.get("last", a["end"] - 900))
    a["last"] = now
    phase = a["phase"]
    if phase != "observe":
        gap = {"hash": 30, "publish": 45}[phase]
        if (
            now - a["seen"] < gap
            or time.clock_gettime(time.CLOCK_MONOTONIC) - a["mono"] < gap
        ):
            return "waiting"
    trial = state / a["trial"]
    if phase == "publish":
        trial.mkdir(mode=0o700)
    params = {
        k: a[k]
        for k in ("trial", "key", "stamp", "end", "single", "sig", "digest")
        if k in a
    }
    reply = rpc(
        state,
        driver,
        phase,
        catalog=cfg["catalog"],
        start=cfg.get("start", 0),
        cursor=cfg.get("cursor", 0),
        **params,
    )
    status = reply["status"]
    if status == "pending" and phase == "observe":
        return "waiting"
    if status == "oversize":
        return status
    if phase == "publish":
        require(status == "collected")
        return preview(state, a, reply["receipt"], scope)
    if phase == "observe":
        require(status == "observed")
        a.update(sig=reply["sig"], phase="hash")
    else:
        require(status == "hashed")
        a.update(digest=reply["digest"], phase="publish")
    a.update(seen=time.time(), mono=time.clock_gettime(time.CLOCK_MONOTONIC))
    return "waiting"


def run(action, base=HERE, driver=DRIVER, approved=None):
    os.umask(0o077)
    scope = STORE if base == HERE else str(base / "Recordings")
    with lock(base) as state:
        path = state / "control.json"
        if action == "stop":
            if path.exists():
                path.rename(state / ("stopped-" + secrets.token_hex(16)))
            return "stopped"
        if action == "start":
            require(not path.exists())
            if base == HERE:
                from cloud_asr import config

                config()
            info = rpc(state, driver, "start")
            require(info.pop("status") == "armed")
            cfg = dict(info, mode=action)
            write(path, cfg)
            return "armed"
        require(action == "tick")
        if not path.exists():
            return "inactive"
        cfg = json.loads(snapshot(path, 8192))
        if cfg.get("result"):
            return "inactive"
        if cfg.get("running"):
            return "blocked"
        cfg["running"] = True
        write(path, cfg)  # Interrupted work stays latched. No automatic retry.
        if "active" not in cfg:
            require(cfg["mode"] == "start")
            reply = rpc(
                state,
                driver,
                "next",
                **{k: cfg[k] for k in ("catalog", "cursor", "start")},
            )
            status = reply["status"]
            require(status in ("idle", "new", "skip", "pending"))
            if status == "skip":
                cfg["cursor"] = reply["key"]
            if status == "new":
                if base == HERE:
                    policy = json.loads(snapshot(state / "apple-enabled.json", 512))
                    if (
                        reply["stamp"] <= policy["after"]
                        or reply["key"] <= policy["cursor"]
                    ):
                        status = "skip"
                        cfg["cursor"] = reply["key"]
                if status == "new":
                    cfg["active"] = begin(reply["key"], reply["stamp"], False)
        if "active" in cfg:
            status = advance(state, driver, cfg, scope)
            if status != "waiting":
                a = cfg.pop("active")
                write(
                    state / ("result-" + a["trial"] + ".json"), dict(a, result=status)
                )
                cfg["cursor"] = a["key"]
        cfg["running"] = False
        write(path, cfg)
        return status
