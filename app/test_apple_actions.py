"""No live mutations. Test the actual dispatcher with a fake Apple adapter."""

import datetime as dt
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import apple_actions as a
from intent import plan, ZONE

STAMP = int(dt.datetime(2030, 1, 2, 15, 8, tzinfo=ZONE).timestamp())
TEXT = "請把今天\n下午四點的读书分享會\n加入日曆和待辦清單"
DIGEST = "f" * 64


class Actions(unittest.TestCase):
    def setUp(self):
        self.lab = tempfile.TemporaryDirectory(dir=HERE, prefix=".lab-")
        self.addCleanup(self.lab.cleanup)
        self.base = Path(self.lab.name)
        self.state = self.base / ".live"
        self.trial = self.state / ("e" * 32)
        self.folder = self.trial / "preview"
        self.folder.mkdir(parents=True)
        self.calls = []
        self.item = plan(TEXT, STAMP)
        self.active = dict(
            trial=self.trial.name,
            single=False,
            stamp=STAMP,
            key=5,
            digest=DIGEST,
            end=STAMP + 900,
        )
        self.seed(TEXT)

    def seed(self, text):
        doc = dict(_meta=dict(collection="indexed", sha256=DIGEST), _transcript=text)
        (self.folder / "minutes.json").write_text(json.dumps(doc))
        (self.folder / "minutes.md").write_text(
            "# 纪要\n## 开头摘录\n嗯\n## 语音转写（待核对）\n" + text
        )
        (self.folder / "COMPLETE").write_text(DIGEST + "\n")

    def fake(self, op, kind, *rest):
        self.calls.append((op, kind))
        return "ready" if op == "check" else "verified"

    def test_meeting(self):
        self.assertEqual(
            self.item,
            dict(
                status="planned",
                title="读书分享会",
                start=STAMP + 52 * 60,
                end=STAMP + 82 * 60,
                default_duration=True,
                targets=["calendar", "reminder"],
            ),
        )

    def test_end_to_end(self):
        for _ in range(2):
            self.assertEqual(
                a.process(self.folder, STAMP, DIGEST, STAMP + 900, self.fake),
                "complete",
            )
        self.assertEqual(
            self.calls,
            [(x, y) for x in ("check", "commit") for y in ("calendar", "reminder")],
        )
        report = (self.folder / "delivery.md").read_text()
        self.assertIn("16:00 至 16:30", report)
        self.assertEqual(report.count("已创建并核对"), 2)

    def test_existing(self):
        def fake(op, kind, *args):
            return "existing" if kind == "calendar" else self.fake(op, kind)

        result = a.deliver(self.folder, self.item, STAMP + 900, fake)
        self.assertEqual(self.calls, [("check", "reminder"), ("commit", "reminder")])
        self.assertEqual(result["status"], "complete")

    def test_partial(self):
        def fail(op, kind, *args):
            if op == "commit" and kind == "reminder":
                raise TimeoutError
            return self.fake(op, kind)

        result = a.deliver(self.folder, self.item, STAMP + 900, fail)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(
            result["targets"], dict(calendar="verified", reminder="failed")
        )
        self.assertEqual(
            result, a.deliver(self.folder, self.item, STAMP + 900, self.fake)
        )
        self.assertEqual(self.calls.count(("commit", "calendar")), 1)

    def test_denied(self):
        def denied(op, kind, *args):
            if kind == "calendar":
                raise PermissionError()
            return self.fake(op, kind)

        result = a.deliver(self.folder, self.item, STAMP + 900, denied)
        self.assertEqual(result["status"], "review")
        self.assertEqual(self.calls, [("check", "reminder")])

    def test_past(self):
        self.assertEqual(
            a.deliver(
                self.folder, self.item, STAMP + 900, self.fake, lambda: STAMP + 5000
            )["status"],
            "review",
        )
        self.assertFalse(self.calls)

    def test_no_implicit_action(self):
        for text in (
            "今天下午四点有会议",
            "我明天上午十点参加日历上的产品会",
            "明天下午4点项目会不要加入日历",
            "帮我加入日历和待办",
            "如果明天上午9点有空，帮我把例会加入日历",
            "帮我把今天下午4点或者5点读书分享会加入日历",
            "帮我把明天3点会加入日历",
            "明天上午十点和下午三点的会议录入日历",
            "加入日历明天上午9点;do shell script 123",
        ):
            self.assertNotEqual(
                (plan(text, STAMP) or {}).get("status"), "planned", text
            )

    def test_only_requested_destinations(self):
        t = plan("明天上午九点提醒我发邮件", STAMP)
        self.assertEqual((t["targets"], t["title"]), (["reminder"], "发邮件"))
        t = plan("明天下午三点到四点的设计评审会加入日历", STAMP)
        self.assertEqual(
            (t["targets"], t["title"], t["end"] - t["start"]),
            (["calendar"], "设计评审会", 3600),
        )
        t = plan("请把明天上午10:30的项目复盘会加入日历和待办清单，持续45分钟", STAMP)
        self.assertEqual((t["title"], t["end"] - t["start"]), ("项目复盘会", 2700))

    def test_long_memo(self):
        background = "今天主要讨论了测试和发布计划。" * 30
        item = plan(
            background + "请把明天下午四点的版本评审会加入日历和待办清单。", STAMP
        )
        self.assertEqual(item["title"], "版本评审会")
        self.assertEqual(
            plan(background + "请把版本评审会加入日历。", STAMP)["status"], "review"
        )

    def test_activation(self):
        with patch.object(a, "HERE", self.base), patch.object(a, "process") as send:
            a.dispatch_new(self.state, self.trial, self.active)
            policy = self.state / "apple-enabled.json"
            policy.write_text(json.dumps(dict(after=STAMP, cursor=4)))
            a.dispatch_new(self.state, self.trial, self.active)
            policy.write_text(json.dumps(dict(after=STAMP - 1, cursor=5)))
            a.dispatch_new(self.state, self.trial, self.active)
            policy.write_text(json.dumps(dict(after=STAMP - 1, cursor=4, actions=True)))
            a.dispatch_new(self.state, self.trial, dict(self.active, single=True))
            send.assert_not_called()
            a.dispatch_new(self.state, self.trial, self.active)
            send.assert_called_once()

    def test_corrupt_digest(self):
        with self.assertRaises(ValueError):
            a.process(self.folder, STAMP, "d" * 64, STAMP + 900, self.fake)
        self.assertFalse(self.calls)


if __name__ == "__main__":
    os.umask(0o077)
    unittest.main(verbosity=2)
