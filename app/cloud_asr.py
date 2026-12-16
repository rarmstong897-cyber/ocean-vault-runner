"""Explicit auto routing via reviewed OceanVault providers. Fail without switching models."""

import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import sys
import wave

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent / "private"
RUNNER_SHA = "7410aeb3ce9e18b7d16dcca458c28df9c0d438a224cb0df616a4b35cae76d6ef"


def checked(path, secret=False):
    info = path.lstat()
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.getuid()
        or info.st_mode & (0o077 if secret else 0o022)
        or info.st_nlink != 1
    ):
        raise PermissionError("unsafe configuration")
    return path.read_bytes()


def credential(name):
    path = {"DEEPSEEK_API_KEY": CONFIG / "env", "MIMO_API_KEY": CONFIG / "env"}[name]
    values = re.findall(
        r"(?m)^\s*(?:export[ \t]+)?" + name + r"[ \t]*=[ \t]*([^\r\n]+)",
        checked(path, True).decode(),
    )
    if len(values) != 1:
        raise ValueError("missing or ambiguous credential")
    value = values[0].strip()
    if value[:1] in ("'", '"') and value[:1] == value[-1:]:
        value = value[1:-1]
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]+", value):
        raise ValueError("invalid credential format")
    return value


def config():
    source = HERE.parent / "runner.py"
    if hashlib.sha256(checked(source)).hexdigest() != RUNNER_SHA:
        raise ValueError("runner changed")
    runner = runpy.run_path(str(source))
    cfg = json.loads(checked(CONFIG / "config.json"))
    deep = runner["DeepSeek"](cfg)
    mimo = runner["MiMo"](cfg)
    if deep.asr["max_seconds"] != 118 or deep.llm["model"] != "deepseek-flash":
        raise ValueError("provider settings changed")
    return runner, deep, mimo


def process(runner, deep, mimo, path, seconds, stamp):
    with wave.open(str(path)) as audio:
        if (audio.getframerate(), audio.getsampwidth(), audio.getnchannels()) != (
            16000,
            2,
            1,
        ):
            raise ValueError("unexpected PCM")
        total = audio.getnframes() / 16000
    if abs(total - seconds) > max(0.25, seconds * 0.01):
        raise ValueError("duration mismatch")
    route = runner["auto_route"](seconds, deep.asr["max_seconds"])
    provider = deep if route == "deepseek" else mimo
    transcript, segments = runner["transcribe"](
        path, total, provider.recognize, provider.asr
    )
    day = dt.datetime.fromtimestamp(stamp, runner["ZONE"]).date()
    # Structure suggestions are never used as executable instructions.
    minutes = deep.structure(transcript, day)
    runner["validate"](minutes, day, transcript)
    return dict(
        asr=route,
        llm=deep.llm["model"],
        text=transcript,
        segments=segments,
        minutes=minutes,
    )


def main():
    os.umask(0o077)
    if len(sys.argv) != 4:
        raise ValueError("expected WAV, duration and timestamp")
    path, seconds, stamp = Path(sys.argv[1]), float(sys.argv[2]), int(sys.argv[3])
    if path.name != "speech.wav" or path.parent != Path.cwd() or path.is_symlink():
        raise ValueError("unexpected input")
    runner, deep, mimo = config()
    os.environ["DEEPSEEK_API_KEY"] = credential("DEEPSEEK_API_KEY")
    if seconds > 118:
        os.environ["MIMO_API_KEY"] = credential("MIMO_API_KEY")
    result = process(runner, deep, mimo, path, seconds, stamp)
    with Path("cloud.json").open("x") as out:
        json.dump(result, out, ensure_ascii=False, allow_nan=False)


if __name__ == "__main__":
    main()
