from types import SimpleNamespace
from unittest import TestCase, main
from unittest.mock import Mock, patch

import win32con
import win32gui

from microsoft_pinyin import desktop


class DesktopChecks(TestCase):
    def test_snapshot_skips_window_destroyed_during_focus_lookup(self):
        hwnd = win32gui.CreateWindowEx(
            0, "Edit", "", win32con.WS_POPUP, 0, 0, 100, 30, 0, 0, 0, None
        )
        self.addCleanup(lambda: win32gui.IsWindow(hwnd) and win32gui.DestroyWindow(hwnd))
        _, pid = desktop.win32process.GetWindowThreadProcessId(hwnd)
        element = SimpleNamespace(
            CurrentProcessId=pid, CurrentIsPassword=False,
            CurrentIsEnabled=True, CurrentHasKeyboardFocus=True,
        )

        def closing_editor():
            win32gui.DestroyWindow(hwnd)
            return element

        desk = desktop.Desktop.__new__(desktop.Desktop)
        desk.only_pid = None
        desk.automation = Mock()
        desk.automation.GetFocusedElement.side_effect = closing_editor
        with patch.object(desktop, "os", SimpleNamespace(getpid=lambda: 0)), \
                patch.object(win32gui, "GetForegroundWindow", return_value=hwnd):
            self.assertIsNone(desk.snapshot(include_selection=True))
        desk.automation.GetFocusedElement.assert_called_once()


if __name__ == "__main__":
    main()
