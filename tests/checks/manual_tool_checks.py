import sys
from pathlib import Path
from unittest import TestCase, main
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from microsoft_pinyin import manual_tools as manual
from microsoft_pinyin.desktop import Desktop, ManualTarget


class ManualChecks(TestCase):
    def test_query(self):
        book = {"云母": {"code": "yunmu"}, "云母层": {"code": "ymc"},
                "忽略": {"code": "yunmu", "state": "blocked"}}
        self.assertEqual(manual.term_matches(book, "YUN"), [("云母", "yunmu")])
        self.assertEqual(len(manual.term_matches(book, "云母")), 2)

    def test_clipboard_must_be_new_and_from_same_process(self):
        target = ManualTarget(123, 567, (2,))
        with patch.object(manual, "user32") as os, patch.object(manual, "clipboard") as clip, \
                patch.object(manual.win32process, "GetWindowThreadProcessId", return_value=(1, 777)):
            os.GetClipboardSequenceNumber.return_value = 42
            self.assertIsNone(manual.copied_selection(target, 42))
            clip.OpenClipboard.assert_not_called()
            clip.GetClipboardOwner.return_value = 123
            self.assertEqual(manual.copied_selection(target, 41), "")
            clip.GetClipboardData.assert_not_called()

    def test_cancel_capture_on_focus_change(self):
        ui = manual.ManualTools(Mock())
        ui.request(ManualTarget(123, 567, (2,)), (2, 191))
        ui.app.desktop.manual_target.return_value = ManualTarget(123, 567, (3,))
        with patch.object(manual, "send_keys") as send:
            ui.capture()
        send.assert_not_called()
        self.assertIsNone(ui.pending)

    def test_verified_selection_and_empty_selection_do_not_copy(self):
        target = ManualTarget(123, 567, (2,))
        for value in ("新选区", ""):
            with self.subTest(value=value):
                ui = manual.ManualTools(Mock(disabled_here=set()))
                ui.app.desktop.manual_target.return_value = target
                ui.app.desktop.manual_selection.return_value = value
                ui.app.native.find.return_value = False
                ui.open = Mock()
                ui.request(target, (2, 191))
                with patch.object(manual.win32api, "GetAsyncKeyState", return_value=0), patch.object(manual, "send_keys") as send:
                    ui.capture()
                ui.open.assert_called_once_with(value, set())
                send.assert_not_called()

    def test_copy_without_update_times_out_blank(self):
        target = ManualTarget(123, 567, (2,))
        ui = manual.ManualTools(Mock(disabled_here=set()))
        ui.open = Mock()
        ui.app.native.find.return_value = False
        ui.app.desktop.manual_target.return_value = target
        ui.app.desktop.manual_selection.return_value = None
        with patch.object(manual.time, "monotonic", side_effect=[1, 1.1, 2]), \
                patch.object(manual.win32api, "GetAsyncKeyState", return_value=0), \
                patch.object(manual, "send_keys", return_value=True) as send, \
                patch.object(manual, "user32") as os, patch.object(manual, "clipboard") as clip:
            os.GetClipboardSequenceNumber.return_value = 84
            ui.request(target)
            ui.capture()
            ui.capture()
        send.assert_called_once()
        clip.GetClipboardData.assert_not_called()
        ui.open.assert_called_once_with("", set())

    def test_fresh_copy_from_source_is_accepted_even_if_text_repeats(self):
        with patch.object(manual, "user32") as os, patch.object(manual, "clipboard") as clip, \
                patch.object(manual.win32process, "GetWindowThreadProcessId", return_value=(1, 567)):
            os.GetClipboardSequenceNumber.return_value = 85
            clip.GetClipboardOwner.return_value = 123
            clip.GetClipboardData.return_value = "同一段"
            self.assertEqual(manual.copied_selection(ManualTarget(123, 567, (2,)), 84), "同一段")

    def test_no_uia_uses_only_a_verified_native_focus(self):
        desk = Desktop.__new__(Desktop)
        for hwnd, cls, expected in ((17, "CustomEditor", None), (None, "CustomEditor", ""),
                                    (17, "ConsoleWindowClass", "")):
            target = ManualTarget(123, 567, None, hwnd)
            with patch.object(desk, "manual_target", return_value=target), \
                    patch.object(manual.win32gui, "GetClassName", return_value=cls):
                self.assertEqual(desk.manual_selection(target), expected)


if __name__ == "__main__":
    main()
