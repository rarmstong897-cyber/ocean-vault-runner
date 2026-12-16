#!/usr/bin/env python3
"""Media decoding, provider clients and Markdown generation."""

import base64
import datetime as dt
import json
import math
import os
from pathlib import Path
import re
import subprocess
import uuid
import wave
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parent
PRIVATE = ROOT / ".private"
FFMPEG = next(
    (
        p
        for p in ("/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg")
        if Path(p).is_file()
    ),
    "ffmpeg",
)
FFPROBE = str(Path(FFMPEG).with_name("ffprobe"))
AUDIO_EXT = {".m4a", ".qta", ".mp3", ".wav"}
WEEKDAY = "一二三四五六日"
ZONE = ZoneInfo("Asia/Shanghai")
DEEPSEEK = "https://api.deepseek.com"
DEEPSEEK_ASR = DEEPSEEK + "/v1/tools/asr"
MIMO = "https://api.xiaomimimo.com/v1"
MIMO_ASR = MIMO + "/chat/completions"
SHORT_SECONDS = 118


def write_file(path, data):
    with path.open("xb") as f:
        f.write(data.encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def encode_json(data):
    return json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def media(program, args, work):
    # No inherited report/log settings, URL inputs, playlists or shell.
    return subprocess.run(
        [
            program,
            "-protocol_whitelist",
            "file",
            "-format_whitelist",
            "mov,wav,mp3",
            *args,
        ],
        cwd=work,
        env={"HOME": str(work), "TMPDIR": str(work), "LC_ALL": "C"},
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=True,
        timeout=600,
    )


def probe(src):
    result = media(
        FFPROBE,
        [
            "-v",
            "error",
            "-select_streams",
            "a:0",
            "-show_entries",
            "stream=codec_name,sample_rate,channels,duration",
            "-of",
            "json",
            str(src),
        ],
        src.parent,
    )
    audio = json.loads(result.stdout)["streams"][0]
    seconds = float(audio["duration"])
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError("bad duration")
    return dict(
        codec=audio["codec_name"],
        rate=int(audio["sample_rate"]),
        channels=int(audio["channels"]),
        duration=seconds,
    )


def decode(src, wav):
    media(
        FFMPEG,
        [
            "-v",
            "error",
            "-nostdin",
            "-xerror",
            "-i",
            str(src),
            "-map",
            "0:a:0",
            "-map_metadata",
            "-1",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-c:a",
            "pcm_s16le",
            "-n",
            str(wav),
        ],
        wav.parent,
    )
    with wave.open(str(wav), "rb") as audio:
        if (
            audio.getframerate(),
            audio.getnchannels(),
            audio.getsampwidth(),
            audio.getcomptype(),
        ) != (16000, 1, 2, "NONE") or audio.getnframes() <= 0:
            raise ValueError("bad decoded audio")
        return audio.getnframes() / 16000


def silence_mids(wav):
    result = media(
        FFMPEG,
        [
            "-hide_banner",
            "-nostdin",
            "-i",
            str(wav),
            "-af",
            "silencedetect=noise=-30dB:d=0.3",
            "-f",
            "null",
            "-",
        ],
        wav.parent,
    )
    starts = re.findall(rb"silence_start: ([0-9.]+)", result.stderr)
    ends = re.findall(rb"silence_end: ([0-9.]+)", result.stderr)
    return [(float(a) + float(b)) / 2 for a, b in zip(starts, ends)]


def auto_route(duration, threshold=SHORT_SECONDS):
    if not (math.isfinite(duration) and duration > 0 and 1 <= threshold <= 120):
        raise ValueError("invalid duration or threshold")
    return "deepseek" if duration <= threshold else "mimo"


def plan_segments(total, limit, target, mids):
    if not (math.isfinite(total) and total > 0 and 0 < target <= limit < math.inf):
        raise ValueError("invalid segment parameters")
    cuts = [0.0]
    while total - cuts[-1] > limit:
        cur = cuts[-1]
        candidates = [m for m in mids if cur + 20 < m <= cur + limit]
        cuts.append(
            min(candidates, key=lambda m: abs(m - cur - target), default=cur + target)
        )
    return list(zip(cuts, cuts[1:] + [total]))


def transcribe(wav, total, recognize, settings):
    limit = float(settings.get("max_seconds", SHORT_SECONDS))
    target = min(float(settings.get("split_target_seconds", 110)), limit)
    if not 1 <= target <= limit < math.inf:
        raise ValueError("split target below one second")
    segments = plan_segments(
        total, limit, target, silence_mids(wav) if total > limit else []
    )
    texts, info = [], []
    with wave.open(str(wav), "rb") as source:
        for i, (start, end) in enumerate(segments, 1):
            part = wav
            if len(segments) > 1:
                part = wav.with_name(f"part{i}.wav")
                with wave.open(str(part), "wb") as clip:
                    clip.setparams(source.getparams())
                    clip.writeframes(
                        source.readframes(round(end * 16000) - round(start * 16000))
                    )
            text = recognize(part)
            if not isinstance(text, str) or not text.strip():
                raise ValueError("empty recognition")
            texts.append(text)
            info.append(dict(seg=i, start=start, end=end, chars=len(text)))
    return "".join(texts).strip(), info


SYSTEM = """你是会议记录助理。输入是语音识别产生的逐字稿，可能有错字或同音字。
规则：
1. 只根据逐字稿内容整理，不可补充逐字稿没提到的事情。
2. 待办的负责人（owner）只有两种来源可以填人名：逐字稿里明确点名由某人负责，或该条待办的说话人自己认领。
   其它情况一律写「未指定」，禁止根据上下文推测是谁。
3. due 一律 YYYY-MM-DD；没提期限就 null。「这周X」指会议当周，「下周X」指下一周。
   必须查用户给的三周日期对照表，不要自己推算。
4. evidence 放逐字稿中支持这一条的原句。
5. events 只放明确约定了具体时间的日程，start/end 为 HH:MM；只说了日期没说时间的 fill null。
6. 只输出一个 JSON 对象，不要任何解释文字。"""


def build_schema():
    return {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "summary": {"type": "array", "items": {"type": "string"}},
            "decisions": {"type": "array", "items": {"type": "string"}},
            "action_items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "task": {"type": "string"},
                        "owner": {"type": "string"},
                        "due": {"type": ["string", "null"]},
                        "evidence": {"type": "string"},
                    },
                    "required": ["task", "owner", "due", "evidence"],
                },
            },
            "events": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "title": {"type": "string"},
                        "date": {"type": ["string", "null"]},
                        "start": {"type": ["string", "null"]},
                        "end": {"type": ["string", "null"]},
                        "location": {"type": ["string", "null"]},
                        "evidence": {"type": "string"},
                    },
                    "required": [
                        "title",
                        "date",
                        "start",
                        "end",
                        "location",
                        "evidence",
                    ],
                },
            },
            "open_questions": {"type": "array", "items": {"type": "string"}},
        },
        "required": [
            "title",
            "summary",
            "decisions",
            "action_items",
            "events",
            "open_questions",
        ],
    }


def calendar_table(d):
    monday = d - dt.timedelta(days=d.weekday())
    rows = []
    for week, label in ((0, "这周"), (1, "下周"), (2, "下下周")):
        days = [monday + dt.timedelta(days=week * 7 + i) for i in range(7)]
        rows.append(
            label
            + "："
            + "、".join(f"周{WEEKDAY[x.weekday()]}={x.isoformat()}" for x in days)
        )
    return "\n".join(rows)


def api_key(name):
    key = os.environ[name]
    if not key:
        raise ValueError("missing provider key")
    return key


def post(url, body, content_type):
    """Only called by the explicitly enabled provider branch. Never follow redirects."""
    import http.client
    from urllib.parse import urlsplit

    if url == MIMO_ASR:
        headers = {"api-key": api_key("MIMO_API_KEY")}
    elif url in (
        DEEPSEEK_ASR,
        DEEPSEEK + "/chat/completions",
        DEEPSEEK + "/v1/chat/completions",
    ):
        headers = {"Authorization": "Bearer " + api_key("DEEPSEEK_API_KEY")}
    else:
        raise ValueError("unsupported endpoint")
    target = urlsplit(url)
    conn = http.client.HTTPSConnection(target.hostname, timeout=300)
    try:
        conn.request(
            "POST", target.path, body, {**headers, "Content-Type": content_type}
        )
        response = conn.getresponse()
        if response.status != 200:
            raise RuntimeError("provider request failed")
        return json.load(response)
    finally:
        conn.close()


class MiMo:
    def __init__(self, config):
        settings = config["asr"]
        conf = settings["providers"]["mimo"]
        self.language = conf.get("language", "auto")
        if (
            conf["base"].rstrip("/") != MIMO
            or conf.get("kind", "chat_audio") != "chat_audio"
            or conf.get("model", "mimo-v2.5-asr") != "mimo-v2.5-asr"
            or self.language not in ("auto", "zh", "en")
        ):
            raise ValueError("unsupported MiMo settings")
        mb = float(conf.get("max_base64_mb", 9))
        if not 0 < mb <= 10:
            raise ValueError("invalid Base64 limit")
        # Decimal MB, four characters per three bytes. Reserve room for WAV headers.
        self.budget = int(mb * 1_000_000)
        self.asr = dict(
            max_seconds=(self.budget // 4 * 3 - 1024) // 32000,
            split_target_seconds=settings.get("split_target_seconds", 110),
        )

    def recognize(self, wav):
        if 4 * ((wav.stat().st_size + 2) // 3) > self.budget:
            raise ValueError("oversized MiMo upload")
        audio = base64.b64encode(wav.read_bytes()).decode("ascii")
        if len(audio) > self.budget:
            raise ValueError("oversized MiMo upload")
        part = {
            "type": "input_audio",
            "input_audio": {"data": "data:audio/wav;base64," + audio},
        }
        body = {
            "model": "mimo-v2.5-asr",
            "asr_options": {"language": self.language},
            "messages": [{"role": "user", "content": [part]}],
        }
        response = post(MIMO_ASR, json.dumps(body).encode(), "application/json")
        choice = response["choices"][0]
        if choice.get("finish_reason", "stop") != "stop":
            raise ValueError("incomplete MiMo response")
        return choice["message"]["content"]


class DeepSeek:
    def __init__(self, config):
        settings, llm = config["asr"], config["llm"]
        # Accept either the original flat config or a named provider map.
        asr = dict(settings.get("providers", {}).get("deepseek", settings))
        if "split_target_seconds" in settings:
            asr["split_target_seconds"] = settings["split_target_seconds"]
        asr["max_seconds"] = float(asr.get("max_seconds", SHORT_SECONDS))
        if (
            not 1 <= asr["max_seconds"] <= 120
            or asr.get("kind", "multipart") != "multipart"
            or asr["endpoint"] != DEEPSEEK_ASR
            or not llm["model"]
            or llm["base"].rstrip("/") not in (DEEPSEEK, DEEPSEEK + "/v1")
        ):
            raise ValueError("unsupported DeepSeek settings")
        self.asr, self.llm = asr, llm

    def recognize(self, wav):
        with wave.open(str(wav), "rb") as audio:
            if (
                audio.getnframes() > 120 * audio.getframerate()
                or wav.stat().st_size > 8 * 1024 * 1024
            ):
                raise ValueError("oversized DeepSeek upload")
        boundary = uuid.uuid4().hex
        head = (
            f'--{boundary}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\n'
            "Content-Type: audio/wav\r\n\r\n"
        ).encode()
        body = head + wav.read_bytes() + f"\r\n--{boundary}--\r\n".encode()
        return post(
            self.asr["endpoint"], body, f"multipart/form-data; boundary={boundary}"
        )["text"]

    def structure(self, text, day):
        user = (
            f"会议日期：{day.isoformat()}\n{calendar_table(day)}\n"
            f"JSON Schema：{encode_json(build_schema())}\n逐字稿：\n{text}"
        )
        body = {
            "model": self.llm["model"],
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": user},
            ],
        }
        url = self.llm["base"].rstrip("/") + "/chat/completions"
        for attempt in range(3):
            reply = post(url, json.dumps(body).encode(), "application/json")
            try:
                value = json.loads(reply["choices"][0]["message"]["content"])
                check_schema(value, build_schema())
                return value
            except (KeyError, IndexError, TypeError, ValueError):
                if attempt == 2:
                    raise
                body["messages"].append(
                    {"role": "user", "content": "请严格按给定的 JSON Schema 输出。"}
                )


def check_schema(value, schema):
    kind = schema["type"]
    if kind == "object":
        if not isinstance(value, dict) or set(value) != set(schema["required"]):
            raise ValueError("unexpected fields")
        for key, child in schema["properties"].items():
            check_schema(value[key], child)
    elif kind == "array":
        if not isinstance(value, list):
            raise ValueError("array required")
        for item in value:
            check_schema(item, schema["items"])
    elif not isinstance(value, str) and not (value is None and "null" in kind):
        raise ValueError("invalid field type")


def resolve_relative(text, base):
    """相对日期用代码算，不信模型。"""
    m = re.search(r"(下下|下|这|本)?(?:周|星期|礼拜)([一二三四五六日天])", text)
    if m:
        prefix, wd = m.group(1) or "", m.group(2)
        idx = WEEKDAY.index("日" if wd == "天" else wd)
        monday = base - dt.timedelta(days=base.weekday())
        return monday + dt.timedelta(
            days={"下下": 14, "下": 7}.get(prefix, 0) + idx
        ), m.group(0)
    m = re.search(r"(\d{1,2})\s*月\s*(\d{1,2})\s*[日号]", text)
    if m:
        try:
            return dt.date(base.year, int(m.group(1)), int(m.group(2))), m.group(0)
        except ValueError:
            return None, None
    for word, delta in (("今天", 0), ("明天", 1), ("后天", 2)):
        if word in text:
            return base + dt.timedelta(days=delta), word
    return None, None


def validate(minutes, day, text):
    check_schema(minutes, build_schema())
    for collection, label, date_key in (
        ("action_items", "task", "due"),
        ("events", "title", "date"),
    ):
        for entry in minutes[collection]:
            evidence = entry["evidence"].strip()
            if not evidence or evidence not in text or not entry[label].strip():
                raise ValueError("missing supporting evidence")
            relative, _ = resolve_relative(evidence, day)
            if relative:
                entry[date_key] = relative.isoformat()
            elif entry[date_key] is not None:
                dt.date.fromisoformat(entry[date_key])
    for task in minutes["action_items"]:
        if not task["owner"].strip() or task["owner"] not in task["evidence"]:
            task["owner"] = "未指定"
    for event in minutes["events"]:
        for field in ("start", "end"):
            if event[field] is not None:
                if not re.fullmatch(r"\d{2}:\d{2}", event[field]):
                    raise ValueError("invalid time")
                dt.time.fromisoformat(event[field])
        if event["end"] and (not event["start"] or event["end"] <= event["start"]):
            raise ValueError("invalid time range")


def ics_text(s):
    return (
        s.replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\n", "\\n")
    )


def fold(line):
    out, cur = [], ""
    for ch in line:
        limit = 75 if not out else 74
        if len((cur + ch).encode()) > limit:
            out.append(cur)
            cur = ""
        cur += ch
    out.append(cur)
    return [out[0]] + [" " + x for x in out[1:]]


def to_ics(m, key):
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = []

    def begin(kind, index, title):
        uid = uuid.uuid5(uuid.NAMESPACE_URL, f"ocean-vault:{key}:{kind}:{index}")
        lines.extend(
            [
                f"BEGIN:{kind}",
                f"UID:{uid}",
                f"DTSTAMP:{stamp}",
                "SUMMARY:" + ics_text(title),
            ]
        )

    for i, task in enumerate(m["action_items"]):
        begin("VTODO", i, f"{task['task']}（{task['owner']}）")
        lines.append("DESCRIPTION:" + ics_text(task["evidence"]))
        if task["due"]:
            lines.append("DUE;VALUE=DATE:" + task["due"].replace("-", ""))
        lines.append("END:VTODO")
    for i, event in enumerate(m["events"]):
        if not event["date"]:
            continue
        begin("VEVENT", i, event["title"])
        if event["start"]:
            for field, prop in (("start", "DTSTART"), ("end", "DTEND")):
                if event[field]:
                    local = dt.datetime.fromisoformat(
                        event["date"] + "T" + event[field]
                    )
                    utc = local.replace(tzinfo=ZONE).astimezone(dt.timezone.utc)
                    lines.append(prop + utc.strftime(":%Y%m%dT%H%M%SZ"))
        else:
            lines.append("DTSTART;VALUE=DATE:" + event["date"].replace("-", ""))
        if event["location"]:
            lines.append("LOCATION:" + ics_text(event["location"]))
        lines.append("END:VEVENT")
    if not lines:
        return None
    header = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//ocean-vault//EN"]
    return (
        "\r\n".join(
            s for line in header + lines + ["END:VCALENDAR"] for s in fold(line)
        )
        + "\r\n"
    )


def to_markdown(m, day, meta):
    lines = [
        "---",
        f"date: {day.isoformat()}",
        "type: voicememo",
        f"source: {json.dumps(meta['source'], ensure_ascii=False)}",
        f"duration_s: {meta['duration']:.1f}",
        f"asr: {meta['asr']}",
        f"segments: {len(meta['segments'])}",
        f"recorded_at: {meta['recorded_at']}",
        f"llm: {meta['llm']}",
        "tags: [voicememo, auto]",
        "---",
        f"# {m['title']}",
        "",
        "## 摘要",
    ]
    lines += [f"- {s}" for s in m["summary"]]
    if m.get("decisions"):
        lines += ["", "## 决议"] + [f"- {d}" for d in m["decisions"]]
    if m.get("action_items"):
        lines += ["", "## 待办"]
        for a in m["action_items"]:
            due = f" [due:: {a['due']}]" if a.get("due") else ""
            lines.append(f"- [ ] {a['task']} [owner:: {a['owner']}]{due}")
    if m.get("events"):
        lines += ["", "## 日程"]
        for e in m["events"]:
            when = " ".join(x for x in (e.get("date"), e.get("start")) if x)
            loc = f" @ {e['location']}" if e.get("location") else ""
            lines.append(f"- {when} {e['title']}{loc}")
    if m.get("open_questions"):
        lines += ["", "## 待讨论"] + [f"- {q}" for q in m["open_questions"]]
    lines += ["", "## 逐字稿", "", m.get("_transcript", ""), ""]
    return "\n".join(lines)


def deny_network(event, args):
    if event in {
        "socket.connect",
        "socket.getaddrinfo",
        "socket.gethostbyname",
        "socket.sendto",
    }:
        raise PermissionError("offline")
