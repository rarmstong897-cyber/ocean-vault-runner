"""One local Hermes invocation. No transcript, path or catalog details in job output."""

from pathlib import Path
import fcntl
import os
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from live import run


def batch():
    limit = time.monotonic() + 850
    done = 0
    issue = None
    with (HERE / ".live/batch.lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        while time.monotonic() < limit:
            status = run("tick")
            if status in ("idle", "inactive", "busy"):
                return issue or ("complete" if done else status)
            if status in ("complete", "duplicate"):
                done += 1
                continue
            if status in ("oversize", "expired", "needs-review"):
                issue = status
                continue
            if status == "skip":
                continue
            if status == "pending":
                return "pending"
            if status != "waiting":
                return status
            time.sleep(15)
    return "bounded-stop"


if __name__ == "__main__":
    os.umask(0o077)
    try:
        status = batch()
    except BlockingIOError:
        status = "busy"
    except Exception:
        status = "blocked"
    print(status)
    sys.exit(
        int(
            status in ("expired", "oversize", "blocked", "bounded-stop", "needs-review")
        )
    )
