"""Screen recording denial removes titles, so window lookup cannot precede consent."""
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import inline_app as ui


class PermissionTests(unittest.TestCase):
    def test_prompt_once_even_when_titles_are_hidden(self):
        controller = ui.InlineController.alloc().init()
        controller.paused = controller.calibrating = controller.asked = False
        controller.window = None
        controller.epoch = 0
        controller.panel = controller.status = controller.item = Mock()
        with patch.object(ui, "frontmost_app", return_value=SimpleNamespace(key="wechat")), \
             patch.object(ui.perception, "find_wechat_window", return_value=None) as find, \
             patch.object(ui.perception, "screen_capture_ok", return_value=False), \
             patch.object(ui.perception, "request_screen_capture") as prompt:
            controller.tick_(None)
            controller.tick_(None)
            prompt.assert_called_once_with()
            find.assert_not_called()
