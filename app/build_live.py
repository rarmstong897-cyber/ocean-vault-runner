"""Build two local signed roles and pin their CodeDirectory hashes."""

import os
from pathlib import Path
import plistlib
import re
import subprocess
import uuid

HERE = Path(__file__).resolve().parent
STORE = (
    Path.home()
    / "Library/Group Containers/group.com.apple.VoiceMemos.shared/Recordings"
)


def define(key, value):
    value = str(value)
    if any(c in value for c in '\n\r"\\'):
        raise ValueError("unsupported characters in installation path")
    return f'-D{key}="{value}"'


def build(out, lab=False):
    out.mkdir(mode=0o700, parents=True, exist_ok=False)
    base = out if lab else HERE
    state = base / ".live"
    state.mkdir(mode=0o700, exist_ok=True)
    tag = "local.oceanvault.memos" + (".test" + uuid.uuid4().hex if lab else "")
    app = out / "OceanVault.app"
    mac = app / "Contents/MacOS"
    mac.mkdir(parents=True)
    info = dict(
        CFBundleIdentifier=tag,
        CFBundleExecutable="OceanVault",
        CFBundleName="OceanVault",
        CFBundlePackageType="APPL",
        CFBundleVersion="1",
        LSUIElement=True,
    )
    (mac.parent / "Info.plist").write_bytes(plistlib.dumps(info))
    signer = "-" if lab else os.environ.get("OV_SIGN_IDENTITY", "-")
    for collector in (True, False):
        exe = mac / "OceanVault" if collector else out / "dispatch"
        ident = tag if collector else tag + ".dispatch"
        peer = tag + ".dispatch" if collector else tag
        args = [
            "/usr/bin/clang",
            "-O2",
            "-Wall",
            "-Wextra",
            "-Werror",
            "-fobjc-arc",
            "-D_DARWIN_C_SOURCE",
            "-DLAB" if lab else "-DREVIEWED_LIVE",
            define("PEER_ID", peer),
            define("BASE", base),
            define("APP_PATH", app),
            define("OV_STORE", STORE),
            "-framework",
            "Foundation",
            "-framework",
            "Security",
        ]
        if collector:
            args += ["-DCOLLECTOR", "-lsqlite3"]
        subprocess.run([*args, str(HERE / "live.m"), "-o", str(exe)], check=True)
        target = app if collector else exe
        subprocess.run(
            [
                "/usr/bin/codesign",
                "-f",
                "-s",
                signer,
                "--identifier",
                ident,
                "--options",
                "runtime",
                "--timestamp=none",
                target,
            ],
            check=True,
        )
        subprocess.run(
            ["/usr/bin/codesign", "--verify", "--strict", target], check=True
        )
        info = subprocess.check_output(
            ["/usr/bin/codesign", "-d", "--verbose=4", target], stderr=subprocess.STDOUT
        )
        digest = re.search(rb"(?m)^CDHash=([a-f0-9]{40})$", info)[1]
        with (state / (ident + ".pin")).open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.write(digest)
