"""Real signed pair, private synthetic database, no real catalog and no live job."""

import os
from pathlib import Path
import sys
import sqlite3
import subprocess
import tempfile
import time
import json

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import build_live, live


def main():
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir="/private/tmp", prefix="ovtest-") as d:
        base = Path(d) / "t"
        build_live.build(base, lab=True)
        src = base / "Recordings"
        src.mkdir()
        driver = base / "dispatch"
        state = base / ".live"
        path = state / "control.json"

        def run(op="tick", approved=None):
            return live.run(op, base, driver, approved)

        def elapse(seconds):
            cfg = json.loads(path.read_text())
            cfg["active"]["mono"] -= seconds
            cfg["active"]["seen"] -= seconds
            live.write(path, cfg)

        db = sqlite3.connect(src / "CloudRecordings.db")
        db.execute(
            "CREATE TABLE ZCLOUDRECORDING(Z_PK INTEGER PRIMARY KEY,ZDATE REAL,ZPATH TEXT,ZDURATION REAL,ZCUSTOMLABEL TEXT,ZENCRYPTEDTITLE TEXT)"
        )

        def insert(t, name, label):
            db.execute(
                "INSERT INTO ZCLOUDRECORDING VALUES(NULL,?,?,5,?,NULL)",
                (t - 978307200, name, label),
            )
            db.commit()

        insert(time.time() - 200, "never-open.m4a", "History")
        assert run() == "inactive"
        assert run("start") == "armed"
        assert run() == "idle"
        insert(time.time() - 600, "do-not-open.m4a", "Delayed")
        assert run() == "skip"
        import runner

        subprocess.run(
            [
                runner.FFMPEG,
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=3",
                "-c:a",
                "aac",
                src / "only.m4a",
            ],
            check=True,
        )
        time.sleep(1.1)
        # Use largesize framing on a trailing free box, as in native extended-size files.
        with (src / "only.m4a").open("ab") as f:
            f.write((1).to_bytes(4, "big") + b"free" + (16).to_bytes(8, "big"))
        stamp = int(time.time())
        insert(stamp, "only.m4a", "Synthetic")
        assert run() == "waiting"
        assert run() == "waiting"
        elapse(31)
        assert run() == "waiting"
        assert run() == "waiting"
        elapse(46)
        assert run() == "complete"
        assert run() == "idle"
        assert len(list(state.glob("*/preview/COMPLETE"))) == 1
        import shutil

        shutil.copyfile(src / "only.m4a", src / "duplicate.m4a")
        insert(stamp, "duplicate.m4a", "Synthetic duplicate")
        assert run() == "waiting"
        elapse(31)
        assert run() == "waiting"
        elapse(46)
        assert run() == "duplicate"
        insert(stamp, "pending.m4a", "Synthetic pending")
        assert run() == "waiting"
        cfg = json.loads(path.read_text())
        cfg["active"]["end"] = 0
        live.write(path, cfg)
        assert run() == "expired"
        assert run("stop") == "stopped"
        assert run() == "inactive"
        db.close()
        print("PASS signed pair, skip old, mock ASR, deduplication, stop and expiry")


if __name__ == "__main__":
    main()
