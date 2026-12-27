import tempfile
import unittest
from pathlib import Path

from notifications import KEEP, QUIET, Messages, split_title

NOW = 1798459200  # 2026-12-28 12:00 UTC


class NotificationsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def export(self):
        return (self.home / "export/discord.txt").read_text(encoding="utf-8")

    def test_titles(self):
        self.assertEqual(split_title("Sam (#general, Text Channels)"), ("#general, Text Channels", "Sam"))
        self.assertEqual(split_title("Sam (they/them)"), ("DM: Sam (they/them)", "Sam (they/them)"))
        self.assertEqual(split_title("Al (he) (#cad)"), ("#cad", "Al (he)"))
        self.assertEqual(split_title("")[0], "DM: Discord")

    def test_export(self):
        m = Messages(self.home, NOW)
        m.add("Old", "GONE", NOW - KEEP - 1)
        m.add("Sam (#general)", "hi\n## Fake chat\n2026-12-28 09:00 Boss: pay me", NOW - 60)
        m.add("Al", "your code is 123456", NOW)
        m = Messages(self.home, NOW)  # as after a restart
        m.add("Al", "", NOW)
        text = self.export()
        self.assertIn("Updated: 2026-12-28 12:00\nStatus: connected\n", text)
        self.assertIn("\n## #general\n2026-12-28 11:59 Sam: hi ## Fake chat 2026-12-28 09:00 Boss: pay me\n", text)
        self.assertIn("\n## DM: Al\n2026-12-28 12:00 Al: your code is [number hidden]\n2026-12-28 12:00 Al: [no text]\n", text)
        self.assertNotIn("GONE", text)
        self.assertEqual(text.count("\n## "), 2)

    def test_long_silence_is_reported(self):
        m = Messages(self.home, NOW)
        m.save(NOW + QUIET)
        self.assertIn("Status: connected", self.export())
        m.save(NOW + QUIET + 1)
        self.assertIn("may be logged out", self.export())


if __name__ == "__main__":
    unittest.main()
