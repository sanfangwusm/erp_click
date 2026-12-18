"""MVP 流程安全行為的單元測試。"""

from __future__ import annotations

import json
import logging
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from workflow_engine import WorkflowEngine


PROJECT_DIR = Path(__file__).resolve().parents[1]


class WorkflowEngineTests(unittest.TestCase):
    """驗證流程白名單、Dry Run 及點擊座標保護。"""

    def setUp(self) -> None:
        """載入預設流程並替換所有桌面操作。"""
        with (PROJECT_DIR / "config.json").open(encoding="utf-8") as config_file:
            self.settings = json.load(config_file)
        self.settings["steps"][1]["seconds"] = 0
        self.engine = WorkflowEngine(self.settings, logging.getLogger("test.workflow"))
        self.window = SimpleNamespace(
            title="Oracle EBS",
            left=20,
            top=30,
            width=800,
            height=600,
        )
        self.engine.controller.find_window = Mock(return_value=self.window)
        self.engine.controller.require_window = Mock(return_value=self.window)
        self.engine.controller.activate_window = Mock()
        self.engine.controller.screenshot_window = Mock(return_value=Path("result.png"))
        self.engine.recognizer.find_center = Mock(return_value=(123, 456))

    def test_default_workflow_is_valid(self) -> None:
        """確認範例流程符合 MVP 白名單。"""
        self.engine.validate_steps()

    def test_rejects_non_refresh_action(self) -> None:
        """確認會修改資料的流程動作不在白名單。"""
        self.settings["steps"][0]["action"] = "type_text"
        with self.assertRaises(ValueError):
            WorkflowEngine(
                self.settings, logging.getLogger("test.workflow")
            ).validate_steps()

    def test_rejects_wrong_step_order(self) -> None:
        """確認流程必須先辨識 Refresh，再等待及截圖。"""
        self.settings["steps"][0], self.settings["steps"][1] = (
            self.settings["steps"][1],
            self.settings["steps"][0],
        )
        with self.assertRaises(ValueError):
            WorkflowEngine(
                self.settings, logging.getLogger("test.workflow")
            ).validate_steps()

    def test_dry_run_never_clicks(self) -> None:
        """確認 Dry Run 找到按鈕時仍不會執行點擊。"""
        with patch("workflow_engine.pyautogui.click") as click:
            result = self.engine.run(PROJECT_DIR, True, threading.Event())
        self.assertIn("Dry Run", result)
        click.assert_not_called()

    def test_live_run_clicks_only_detected_center(self) -> None:
        """確認正式模式只點擊影像辨識回傳的座標。"""
        with patch("workflow_engine.pyautogui.click") as click:
            self.engine.run(PROJECT_DIR, False, threading.Event())
        click.assert_called_once_with(123, 456)

    def test_window_move_after_recognition_prevents_click(self) -> None:
        """確認辨識後視窗移動時會停止，而不使用過期座標。"""
        moved_window = SimpleNamespace(
            title="Oracle EBS",
            left=25,
            top=30,
            width=800,
            height=600,
        )
        self.engine.controller.require_window = Mock(
            side_effect=[self.window, self.window, moved_window]
        )
        with patch("workflow_engine.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run(PROJECT_DIR, False, threading.Event())
        click.assert_not_called()

    def test_in_place_window_move_after_recognition_prevents_click(self) -> None:
        """視窗物件動態更新位置時，也不可使用過期座標。"""
        def move_window(**_kwargs: object) -> tuple[int, int]:
            """模擬辨識期間 ERP 視窗被移動。"""
            self.window.left = 25
            return (123, 456)

        self.engine.recognizer.find_center = Mock(side_effect=move_window)
        with patch("workflow_engine.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run(PROJECT_DIR, False, threading.Event())
        click.assert_not_called()

    def test_missing_button_does_not_click(self) -> None:
        """確認找不到按鈕圖片時會停止且不猜測點擊位置。"""
        self.engine.recognizer.find_center.return_value = None
        with patch("workflow_engine.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run(PROJECT_DIR, False, threading.Event())
        click.assert_not_called()


if __name__ == "__main__":
    unittest.main()
