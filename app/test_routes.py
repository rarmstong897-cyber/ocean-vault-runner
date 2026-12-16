"""Exercise both cloud routes without credentials, HTTP or personal data."""

from pathlib import Path
import json
import sys
import tempfile
import unittest
import wave

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parent))
import runner
import cloud_asr


class Routing(unittest.TestCase):
    def check(self, length, which):
        config = json.loads((HERE.parent / "config.example.json").read_text())
        d, m = runner.DeepSeek(config), runner.MiMo(config)
        calls = []

        def recognize(name, path):
            calls.append(name)
            return "Example."

        d.recognize = lambda p: recognize("deepseek", p)
        m.recognize = lambda p: recognize("mimo", p)

        def structure(text, day):
            calls.append("summary")
            return dict(
                title="Example",
                summary=[text],
                decisions=[],
                action_items=[],
                events=[],
                open_questions=[],
            )

        d.structure = structure
        with tempfile.TemporaryDirectory() as tmp:
            audio = Path(tmp).resolve() / "test.wav"
            with wave.open(str(audio), "wb") as f:
                f.setparams((1, 2, 16000, 0, "NONE", "NONE"))
                f.writeframes(bytes(32000 * length))
            result = cloud_asr.process(vars(runner), d, m, audio, length, 1900000000)
        self.assertEqual(result["asr"], which)
        self.assertEqual(calls, [which] * (2 if length > 210 else 1) + ["summary"])

    def test_threshold(self):
        for length in (8, 118, 119, 220):
            self.check(length, "deepseek" if length <= 118 else "mimo")

    def test_pinned_workers(self):
        import hashlib

        for path in (HERE / "cloud_asr.py", HERE.parent / "runner.py"):
            self.assertIn(
                hashlib.sha256(path.read_bytes()).hexdigest(),
                (HERE / "tick.py").read_text(),
            )
        self.assertEqual(
            cloud_asr.RUNNER_SHA,
            hashlib.sha256((HERE.parent / "runner.py").read_bytes()).hexdigest(),
        )


if __name__ == "__main__":
    unittest.main()
