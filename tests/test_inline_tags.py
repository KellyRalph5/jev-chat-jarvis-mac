import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import chat_context
import perception
from calibration import Calibration
from inline_tags import targets, place


def bubble(text, y, side="them"):
    return perception.Message(text, side, y, 1, x=.3, w=.2, h=.04)


class InlineTests(unittest.TestCase):
    def test_repeated_messages_have_separate_anchors_and_causal_context(self):
        ms = [bubble("好", .1), bubble("明天见", .2, "me"), bubble("好", .3),
              bubble("未确认", .4, "unknown")]
        records = [("之前", "them", "")] + list(map(chat_context.message_record, ms))
        keys = dict(targets("甲", ms, records, 1, 8))
        self.assertEqual(list(keys), [0, 2])
        self.assertIn("之前", keys[0][2])
        self.assertNotIn("明天见", keys[0][2])
        self.assertIn("明天见", keys[2][2])
        self.assertNotIn("未确认", keys[2][2])
        self.assertNotEqual(keys, dict(targets("乙", ms, records, 1, 8)))

    def test_scroll_and_fallback(self):
        ms = [bubble("好", .2), bubble("好", .4)]
        sizes = {0: (80,21), 1: (80,21)}
        before = list(place(ms, sizes, 500, 500))
        self.assertEqual(len(before), 2)
        ms[0].y += .1
        after = list(place(ms, sizes, 500, 500))
        self.assertAlmostEqual(after[0][2]-before[0][2], 50)
        ms[0].w = .68
        # The next bubble blocks the lower fallback, so use the upper one.
        self.assertLess(list(place(ms, sizes, 500, 500))[0][2]+21, 150)

    def test_calibrated_scroll_invalidates_before_ocr(self):
        win = perception.WindowInfo(10, 20, "模拟", 0, 0, 500, 500)
        region = Calibration(500, 500, 100, 60, 390, 300)
        events = []
        with patch.object(perception, "find_wechat_window", return_value=win), \
             patch.object(perception, "capture_window", return_value=True), \
             patch.object(perception, "_load_png_image", return_value=object()), \
             patch.object(perception, "_fingerprint", side_effect=[b"a", b"b"]), \
             patch.object(perception, "read_calibrated", side_effect=lambda *a, **k:
                          events.append("ocr") or {}):
            args = dict(calibration=region, prev_layout=(10,500,500,region.serialize()),
                        prev_fingerprint=b"a", on_change=lambda: events.append("hide"))
            self.assertTrue(perception.read_conversation(**args)["unchanged"])
            self.assertEqual(events, [])
            perception.read_conversation(**args)
            self.assertEqual(events, ["hide", "ocr"])
