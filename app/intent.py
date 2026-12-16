"""Convert one explicit, unambiguous Mandarin scheduling request to bounded data."""

import datetime as dt
import re
import unicodedata

ZONE = dt.timezone(dt.timedelta(hours=8))
TRAD = str.maketrans(
    {
        p[0]: p[1]
        for p in """
幫帮 議议 會会 預预 計计 點点 鐘钟 錄录 曆历 歷历 單单 這这 個个 產产 溝沟 後后 辦办 條条
進进 與与 時时 兩两 開开 約约 務务 項项 寫写 設设 置置 買买 發发 給给 郵邮 電电 話话 週周 報报
見见 準准 備备 總总 結结 劃划 專专 討讨 論论 線线 號号 調调 錯错 換换 別别 測测 試试 將将
請请 對对 齊齐 簡简 銷销 審审 長长 間间 導导 團团 隊队 彙汇 義义 確确 認认 過过 說说
現现 轉转 還还 軟软 經经 營营 運运 財财 輸输 簽签 業业 學学 員员 資资 訊讯 記记
""".split()
    }
)

NUM = r"(?:[0-9]{1,2}|[零〇一二三四五六七八九十两]{1,3})"
DAY = re.compile(
    r"今天|明天|后天|(?:本|这|下)?(?:周|星期)[一二三四五六日天]|[0-9]{1,2}月[0-9]{1,2}[日号]"
)
CLOCK = re.compile(
    rf"(凌晨|早上|上午|中午|下午|傍晚|晚上)?的?({NUM})(?:点钟?|:)(半|一刻|三刻|{NUM}分?)?"
)
DURATION = re.compile(rf"(?:时长|持续|预留|开)?(半|{NUM})(?:个)?(小时|分钟)")
TARGET = r"(?:(?:我的|默认|工作)?(?:日历|日程表|日程|待办清单|待办事项|待办|提醒事项清单|提醒事项|提醒清单))"
VERB = r"(?:添加|增加|安排|加到|加入|加进|加上|加一条|加一个|加一场|帮我加(?!入|到|进|上)|请加(?!入|到|进|上)|放到|放进|录入|记入|写入|记到|记在|建一个|创建|设置|设个|设为|定一个|提醒我)"
NO = r"不要|不必|不用|不想|不需要|不再|不加|不能|暂不|先不|别|取消|删除|改成|改到|推迟|如果|假如|是否|能否|可能|大概|左右|或者|还是|未定|待定|待确认|不确定|不录|不放|不记|不提醒|不写|不安排|不会|没让|没有要求|考虑|例如|比如|他说|她说|你说|转述|原话|示例|假设|[？?「」“”]|下下周|下下星期|[0-9]{4}年"


def number(raw):
    if raw.isdecimal():
        return int(raw)
    raw = raw.replace("两", "二").replace("〇", "零")
    if "十" in raw:
        a, b = raw.split("十")
        return (number(a) if a else 1) * 10 + (number(b) if b else 0)
    return int("".join(str("零一二三四五六七八九".index(c)) for c in raw))


def day_for(word, today):
    if word in ("今天", "明天", "后天"):
        return today + dt.timedelta(days=("今天", "明天", "后天").index(word))
    if "月" in word:
        m, d = map(int, re.findall(r"[0-9]+", word))
        return today.replace(month=m, day=d)
    weekday = "一二三四五六日".index(word[-1].replace("天", "日"))
    return today + dt.timedelta(
        days=weekday - today.weekday() + (7 if word.startswith("下") else 0)
    )


def clock_for(match, day, period=None):
    tag, h, m = match.groups()
    tag = tag or period
    h = number(h)
    if tag and not 1 <= h <= 12:
        raise ValueError
    if tag in ("下午", "晚上", "傍晚") and h < 12 or tag == "中午" and h < 4:
        h += 12
    if tag in ("凌晨", "上午", "早上") and h == 12:
        h = 0
    if not tag and 1 <= h <= 7 and ":" not in match[0]:
        raise ValueError
    minute = {None: 0, "半": 30, "一刻": 15, "三刻": 45}.get(m)
    if minute is None:
        minute = number(m.rstrip("分"))
    return dt.datetime.combine(day, dt.time(h, minute), ZONE)


def extract_title(raw):
    subject = re.search(
        r"(?:这个会议|会议名称|会议主题|会议名|会名|主题|名字|标题|内容)(?:叫做|叫|是|为|:)([^,。;!]+)",
        raw,
    )
    if subject:
        raw = subject[1]
    raw = re.sub(
        rf"{TARGET}(?:(?:和|以及|还有|跟|、|与){TARGET})*(?:里面|里|上|中)?", "", raw
    )
    raw = re.sub(r"(?:帮我|请|给我)?" + VERB, "", raw)
    raw = re.sub(
        r"(?:时间是|时间为|时间定在|时间在|请|麻烦|帮我|帮忙|给我|为我|我想要|我想|我要|然后|同时|再|这个会议是|预计|并且|并|一条|一个|一下|一场|会议的安排)",
        "",
        raw,
    )
    raw = (
        re.sub(r"[,。;!、:：]", "", raw)
        .lstrip("在的把将到为嗯啊吧了 ")
        .rstrip("在的把将到为和与嗯啊吧了 ")
    )
    raw = re.sub(r"^(?:参加|召开|开个|开一次|开一场|开|有个|有|关于)", "", raw)
    raw = raw.strip("的 ")
    if not re.fullmatch(r"[\u4e00-\u9fffA-Za-z0-9· +\-]{2,48}", raw):
        raise ValueError
    if raw in ("会议", "开会", "事项", "安排", "有会", "待办", "一个会") or re.search(
        r"然后|以及|还有|和.+会|会.+会|再帮", raw
    ):
        raise ValueError
    return raw


def plan(text, stamp):
    raw = unicodedata.normalize("NFKC", text).translate(TRAD)
    raw = re.sub(r"[\s,。!;]*[嗯呃啊]+(?=[\s,。!;]|$)", "", raw)
    raw = re.sub(r"\s+", "", raw).replace("代办清单", "待办清单")
    if not re.search(VERB, raw):
        return None
    cal = bool(re.search(r"日历|日程", raw))
    task = bool(re.search(r"待办|提醒事项|提醒清单|提醒我", raw))
    if not (cal or task):
        return None
    review = {"status": "review"}
    if re.search(r"[;<>\x00-\x1f]|[a-z]+://|其他日历|个人日历|家庭日历|私人日历", raw):
        return review
    if len(raw) > 200:
        # A long memo must contain one self-contained instruction, not a date
        # borrowed from an unrelated passage or a suggestion in the summary.
        pieces = re.split(r"[。!！]", raw)
        requests = [s for s in pieces if re.search(TARGET + r"|提醒我", s)]
        if len(requests) != 1 or not re.search(
            r"^(?:请|帮我|麻烦|给我|提醒我)", requests[0]
        ):
            return review
        raw = requests[0]
    if (
        len(raw) > 200
        or re.search(NO, raw)
        or not re.search(
            rf"{VERB}.{{0,60}}{TARGET}|(?:帮我|请|给我|我要).{{0,8}}{TARGET}.{{0,8}}{VERB}|提醒我",
            raw,
        )
    ):
        return review
    try:
        days = list(DAY.finditer(raw))
        if len(days) != 1:
            return review
        day = day_for(days[0][0], dt.datetime.fromtimestamp(stamp, ZONE).date())
        body = DAY.sub("", raw)
        durations = list(DURATION.finditer(body))
        if len(durations) > 1:
            return review
        body = DURATION.sub("", body)
        times = list(CLOCK.finditer(body))
        if not 1 <= len(times) <= 2:
            return review
        start = clock_for(times[0], day)
        if len(times) == 2:
            if durations or body[times[0].end() : times[1].start()] not in (
                "到",
                "至",
                "-",
            ):
                return review
            end = clock_for(times[1], day, times[0][1])
            body = body[: times[0].start()] + body[times[1].end() :]
        else:
            minutes = 30
            if durations:
                length, unit = durations[0].groups()
                minutes = (
                    30
                    if length == "半" and unit == "小时"
                    else number(length) * (60 if unit == "小时" else 1)
                )
            end = start + dt.timedelta(minutes=minutes)
            body = CLOCK.sub("", body)
        if not 0 < (end - start).total_seconds() <= 8 * 3600:
            return review
        title = extract_title(body)
        return dict(
            status="planned",
            title=title,
            start=int(start.timestamp()),
            end=int(end.timestamp()),
            default_duration=len(times) == 1 and not durations,
            targets=[k for k, v in (("calendar", cal), ("reminder", task)) if v],
        )
    except (ValueError, OverflowError):
        return review
