"""Explicit installation and consent steps. Never copy a user's profile."""

import argparse
import getpass
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

SRC = Path(__file__).resolve().parent
ROOT = Path.home() / ".ocean-vault"
APP = ROOT / "app"
PY = "/usr/bin/python3"
HERMES = Path.home() / ".hermes/hermes-agent/venv/bin/python"
FILES = """apple_actions.applescript apple_actions.py batch.py build_live.py catalog.h
cloud_asr.py intent.py jobs.py live.m live.py live_rpc.py live_sample.h
live_transport.h m4a.h tick.py""".split()


def check_tools(hermes=True):
    if sys.platform != "darwin" or os.getuid() == 0:
        raise SystemExit("Run as the signed-in macOS user.")
    if not all(
        any(
            (Path(prefix) / tool).is_file()
            for prefix in ("/opt/homebrew/bin", "/usr/local/bin")
        )
        for tool in ["ffmpeg", "ffprobe"]
    ):
        raise SystemExit("Install ffmpeg with Homebrew first.")
    subprocess.run(
        ["/usr/bin/xcrun", "--find", "clang"], check=True, stdout=subprocess.DEVNULL
    )
    if hermes and not HERMES.is_file():
        raise SystemExit("Install Hermes in ~/.hermes/hermes-agent first.")
    print("Prerequisites found.")


def install():
    check_tools()
    if ROOT.exists() or ROOT.is_symlink():
        raise SystemExit("Existing installation left untouched. Run ./ov status.")
    ROOT.mkdir(mode=0o700)
    APP.mkdir(mode=0o700)
    (ROOT / "private").mkdir(mode=0o700)
    for name in FILES:
        shutil.copyfile(SRC / "app" / name, APP / name)
    shutil.copyfile(SRC / "runner.py", ROOT / "runner.py")
    shutil.copyfile(SRC / "config.example.json", ROOT / "private/config.json")
    sys.path.insert(0, str(APP))
    import build_live

    build_live.build(APP / "signed")
    (APP / "signed/dispatch").rename(APP / ".live/dispatch")
    print("Built", APP / "signed/OceanVault.app")
    print("No schedule or data access yet. Next: ./ov keys")


def keys():
    values = {}
    if not sys.stdin.isatty():
        raise SystemExit("Use a private interactive terminal.")
    for name in ("DEEPSEEK_API_KEY", "MIMO_API_KEY"):
        value = getpass.getpass(name + " (hidden): ")
        if not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", value):
            raise SystemExit("Invalid key format. No change.")
        values[name] = value
    path = ROOT / "private/env"
    tmp = path.with_suffix(".new")
    with tmp.open("x") as f:
        for key, value in values.items():
            f.write(key + "=" + value + "\n")
    os.replace(tmp, path)
    print("Credentials saved privately.")


def jobs(action):
    subprocess.run([HERMES, "-IB", APP / "jobs.py", action], check=True)


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices="doctor test install keys enable status pause resume remove".split(),
    )
    parser.add_argument("--allow-cloud", action="store_true")
    parser.add_argument("--allow-apple-writes", action="store_true")
    parser.add_argument("--calendar")
    args = parser.parse_args()
    action = args.action
    if action == "doctor":
        return check_tools()
    if action == "test":
        check_tools(False)
        for file in ["test_apple_actions.py", "test_routes.py", "test_live.py"]:
            subprocess.run([PY, "-IBS", SRC / "app" / file], check=True)
        return
    if action == "install":
        return install()
    if not APP.is_dir() or ROOT.is_symlink() or APP.is_symlink():
        raise SystemExit("Run ./ov install first.")
    if action == "keys":
        return keys()
    sys.path.insert(0, str(APP))
    from live import run, write

    state = APP / ".live"
    policy = state / "apple-enabled.json"
    control = state / "control.json"
    if action == "status":
        jobs(action)
        if policy.exists():
            print("Apple writes:", json.loads(policy.read_text())["actions"])
        print("Minutes:", APP / "纪要")
        return
    if action in ("pause", "remove", "resume"):
        if action == "resume" and not (policy.exists() and control.exists()):
            raise SystemExit("Enable first.")
        jobs(action)
        return
    if not args.allow_cloud:
        raise SystemExit("Cloud uploads require --allow-cloud.")
    if control.exists() or policy.exists():
        raise SystemExit("Already initialized. Use status or resume.")
    from cloud_asr import config, credential

    config()
    for name in ("DEEPSEEK_API_KEY", "MIMO_API_KEY"):
        credential(name)
    if args.allow_apple_writes:
        if not args.calendar or time.strftime("%z") != "+0800":
            raise SystemExit("Provide --calendar and use Shanghai time.")
        target = ROOT / "private/config.json"
        cfg = json.loads(target.read_text())
        cfg["calendar"] = args.calendar
        cfg["reminders"] = subprocess.check_output(
            [
                "/usr/bin/osascript",
                "-e",
                'tell application "Reminders" to return name of default list',
            ],
            text=True,
        ).strip()
        write(target, cfg)
        from apple_actions import call_apple

        now = int(time.time())
        for kind in ("calendar", "reminder"):
            call_apple(
                "check",
                kind,
                dict(title="OceanVault probe", start=now + 3600, end=now + 5400),
                "OceanVault probe",
                int(time.time()) + 60,
            )
    jobs("prepare")
    if run("start") != "armed":
        raise SystemExit("Unable to initialize the source.")
    cfg = json.loads(control.read_text())
    write(
        policy,
        dict(after=cfg["start"], cursor=cfg["cursor"], actions=args.allow_apple_writes),
    )
    jobs("resume")


if __name__ == "__main__":
    main()
