"""Run with the Hermes virtualenv, using only its own cron API."""

import os
from pathlib import Path
import shlex
import sys

os.umask(0o077)
base = Path(__file__).resolve().parent
home = Path.home() / ".hermes"
os.environ["HERMES_HOME"] = str(home)
sys.path.insert(0, str(home / "hermes-agent"))
from cron.jobs import create_job, list_jobs, pause_job, resume_job, remove_job


def main(action):
    script = "oceanvault_memos.sh"
    entry = home / "scripts" / script
    body = (
        "#!/bin/sh\numask 077\nexec /usr/bin/python3 -IBS "
        + shlex.quote(str(base / "batch.py"))
        + "\n"
    )
    jobs = [j for j in list_jobs(include_disabled=True) if j.get("script") == script]
    if not jobs and action == "prepare":
        entry.parent.mkdir(mode=0o700, exist_ok=True)
        if not entry.exists():
            with entry.open("x") as f:
                f.write(body)
                os.fchmod(f.fileno(), 0o700)
        if entry.is_symlink() or entry.read_text() != body:
            raise RuntimeError("script conflict")
        jobs = [
            create_job(
                prompt=None,
                schedule="every 30m",
                name="OceanVault · Voice Memos",
                script=script,
                no_agent=True,
                deliver="local",
                failure_deliver="local",
                catch_up=False,
                paused=True,
                paused_reason="Awaiting activation",
            )
        ]
    if not jobs and action == "status":
        print("No OceanVault schedule")
        return
    if len(jobs) != 1 or entry.is_symlink() or entry.read_text() != body:
        raise RuntimeError("Missing job or script conflict")
    j = jobs[0]
    if not (
        j["no_agent"]
        and j["deliver"] == j["failure_deliver"] == "local"
        and j["schedule"].get("minutes") == 30
        and j.get("catch_up") is False
    ):
        raise RuntimeError("Unexpected job configuration")
    if action == "resume" and not j["enabled"]:
        j = resume_job(j["id"])
    if action in ("pause", "remove") and j["enabled"]:
        j = pause_job(j["id"])
    if action == "remove":
        if not remove_job(j["id"]):
            raise RuntimeError("Removal failed")
        entry.unlink()
        print("Schedule removed. Private data retained.")
        return
    print(
        {
            k: j.get(k)
            for k in (
                "id",
                "name",
                "enabled",
                "state",
                "last_run_at",
                "last_status",
                "next_run_at",
            )
        }
    )


if __name__ == "__main__":
    main(sys.argv[1])
