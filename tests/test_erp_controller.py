"""測試 ERP 視窗偵測不會誤認自動化工具本身。"""

import ctypes
import os
import tempfile
import unittest
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from erp_controller import ERPController, _is_current_process_window


class ERPControllerTests(unittest.TestCase):
    """驗證視窗偵測的安全條件。"""

    def test_identifies_window_by_owning_process(self) -> None:
        """以 Windows 回傳的程序識別碼排除自身視窗。"""
        def get_window_process_id(_handle: object, process_id: object) -> int:
            """模擬 Windows 寫入所屬程序識別碼。"""
            pointer = ctypes.cast(process_id, ctypes.POINTER(wintypes.DWORD))
            pointer.contents.value = os.getpid()
            return 1

        with patch(
            "erp_controller.ctypes.windll.user32.GetWindowThreadProcessId",
            side_effect=get_window_process_id,
        ):
            self.assertTrue(_is_current_process_window(SimpleNamespace(_hWnd=123)))

    def test_ignores_this_process_window(self) -> None:
        """自動化介面雖符合關鍵字，也不能被視為 ERP。"""
        own_window = SimpleNamespace(
            title="Oracle EBS Java Forms 自動化 MVP", width=782, height=616
        )
        erp_window = SimpleNamespace(
            title="Oracle Applications - test", width=1920, height=1200
        )
        with patch("erp_controller.pygetwindow.getAllWindows", return_value=[
            own_window, erp_window
        ]), patch(
            "erp_controller._is_current_process_window",
            side_effect=lambda window: window is own_window,
        ):
            self.assertIs(
                ERPController(["Oracle EBS", "Oracle Applications"]).find_window(),
                erp_window,
            )

    def test_multiple_matching_erp_windows_are_rejected(self) -> None:
        """有多個相符視窗時停止，避免選錯 ERP 視窗。"""
        windows = [
            SimpleNamespace(title="Oracle Applications - test", width=800, height=600),
            SimpleNamespace(title="Oracle Applications - prod", width=800, height=600),
        ]
        with patch("erp_controller.pygetwindow.getAllWindows", return_value=windows), patch(
            "erp_controller._is_current_process_window", return_value=False
        ):
            with self.assertRaises(RuntimeError):
                ERPController(["Oracle Applications"]).find_window()

    def test_screenshot_is_clipped_to_primary_screen(self) -> None:
        """截圖時最大化視窗的負座標不可超出主螢幕。"""
        window = SimpleNamespace(left=-12, top=-12, width=824, height=624)
        controller = ERPController(["Oracle Applications"])
        controller.require_window = Mock(return_value=window)
        with tempfile.TemporaryDirectory() as output_dir, patch(
            "pyautogui.size", return_value=(800, 600)
        ), patch("pyautogui.screenshot") as screenshot:
            path = controller.screenshot_window(window, Path(output_dir), "result.png")
        screenshot.assert_called_once_with(region=(0, 0, 800, 600))
        screenshot.return_value.save.assert_called_once_with(path)


if __name__ == "__main__":
    unittest.main()
