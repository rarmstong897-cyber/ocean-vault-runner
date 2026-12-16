"""Issue a single short-lived, local request, serialized across cron and manual callers."""

import contextlib, fcntl, json, os, secrets, stat, subprocess, time
from pathlib import Path

HERE = Path(__file__).resolve().parent


@contextlib.contextmanager
def lock(base):
    state = base / ".live"
    state.mkdir(mode=0o700, exist_ok=True)
    s = state.lstat()
    assert_private = (
        s.st_uid == os.getuid()
        and stat.S_ISDIR(s.st_mode)
        and stat.S_IMODE(s.st_mode) == 0o700
    )
    if not assert_private:
        raise PermissionError("private directory required")
    with (state / "lock").open("a") as f:
        fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield state


def rpc(state, driver, op, trial=None, **params):
    req = state / "request"
    ticket = dict(
        params, trial=trial or secrets.token_hex(16), op=op, until=int(time.time()) + 25
    )
    with req.open("x") as f:
        os.fchmod(f.fileno(), 0o600)
        json.dump(ticket, f)
    try:
        result = subprocess.run(
            [driver],
            capture_output=True,
            timeout=23,
            check=True,
            env={"PATH": "/usr/bin:/bin", "HOME": str(Path.home())},
        )
        return json.loads(result.stdout)
    finally:
        req.unlink()
