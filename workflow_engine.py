"""驗證並依序執行受限制的 Oracle EBS MVP 流程。"""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Any

import pyautogui

from erp_controller import ERPController
from image_recognition import ImageRecognition


class WorkflowEngine:
    """執行僅包含 Refresh、等待及截圖的流程步驟。"""

    ALLOWED_ACTIONS = {"find_and_click", "wait", "screenshot"}

    def __init__(self, settings: dict[str, Any], logger: logging.Logger) -> None:
        """建立控制器並保留流程設定與日誌。"""
        self.settings = settings
        self.logger = logger
        self.controller = ERPController(settings["window_title_keywords"])
        self.recognizer = ImageRecognition()

    def validate_steps(self) -> None:
        """檢查流程僅含安全的 Refresh MVP 步驟。"""
        steps = self.settings.get("steps")
        if not isinstance(steps, list) or len(steps) != 3:
            raise ValueError(
                "MVP 流程必須依序包含 Refresh 點擊、等待及截圖三個步驟。"
            )

        click_count = 0
        expected_actions = ["find_and_click", "wait", "screenshot"]
        for index, step in enumerate(steps, start=1):
            if not isinstance(step, dict):
                raise ValueError(f"第 {index} 個步驟必須是 JSON 物件。")
            action = step.get("action")
            if action not in self.ALLOWED_ACTIONS:
                raise ValueError(f"第 {index} 個步驟使用不允許的操作：{action}")
            if action != expected_actions[index - 1]:
                raise ValueError(
                    "MVP 步驟順序必須是 Refresh 點擊、等待、截圖。"
                )
            if action == "find_and_click":
                click_count += 1
                image = step.get("image")
                if not isinstance(image, str) or Path(image).name.casefold() != "refresh.png":
                    raise ValueError(
                        "MVP 只允許使用檔名為 refresh.png 的 Refresh 按鈕範本。"
                    )
                confidence = step.get("confidence", 0.9)
                timeout = step.get("timeout", 15)
                if (
                    not isinstance(confidence, (int, float))
                    or isinstance(confidence, bool)
                    or not 0.5 <= confidence <= 1.0
                ):
                    raise ValueError(f"第 {index} 步 confidence 必須介於 0.5 到 1.0。")
                if (
                    not isinstance(timeout, (int, float))
                    or isinstance(timeout, bool)
                    or not 0 <= timeout <= 120
                ):
                    raise ValueError(f"第 {index} 步 timeout 必須介於 0 到 120 秒。")
            elif action == "wait":
                seconds = step.get("seconds")
                if (
                    not isinstance(seconds, (int, float))
                    or isinstance(seconds, bool)
                    or not 0 <= seconds <= 120
                ):
                    raise ValueError(f"第 {index} 步 seconds 必須介於 0 到 120 秒。")
            elif action == "screenshot":
                filename = step.get("filename", "erp_result.png")
                if not isinstance(filename, str) or not filename.strip():
                    raise ValueError(f"第 {index} 步 filename 必須是非空字串。")

        if click_count != 1:
            raise ValueError("MVP 流程必須且只能包含一個 Refresh 圖片點擊步驟。")

    def run(
        self,
        workflow_dir: Path,
        dry_run: bool,
        stop_event: threading.Event,
    ) -> str:
        """執行設定流程；錯誤即停止，成功回傳結果訊息。"""
        self.validate_steps()
        output_dir = Path(self.settings.get("screenshot_dir", "screenshots"))
        if not output_dir.is_absolute():
            output_dir = workflow_dir / output_dir
        found_window = self.controller.find_window()
        if found_window is None:
            raise RuntimeError("找不到 Oracle ERP 視窗；已停止，未執行滑鼠操作。")

        click_performed = False
        screenshot_path: Path | None = None
        for index, step in enumerate(self.settings["steps"], start=1):
            self._check_stop(stop_event)
            window = self.controller.require_window()
            self.logger.info("開始步驟 %d/%d：%s", index, len(self.settings["steps"]), step["action"])
            action = step["action"]

            if action == "find_and_click":
                self.controller.activate_window(window)
                window = self.controller.require_window()
                window_signature = self._window_signature(window)
                image_path = Path(step["image"])
                if not image_path.is_absolute():
                    image_path = workflow_dir / image_path
                center = self.recognizer.find_center(
                    image_path=image_path,
                    window=window,
                    confidence=float(step.get("confidence", 0.9)),
                    timeout=float(step.get("timeout", 15)),
                    stop_event=stop_event,
                )
                self._check_stop(stop_event)
                current_window = self.controller.require_window()
                if self._window_signature(current_window) != window_signature:
                    raise RuntimeError(
                        "ERP 視窗在圖片辨識期間發生移動或變更；已停止，請重新執行。"
                    )
                if center is None:
                    raise RuntimeError(
                        "找不到 Refresh Data 按鈕範本；已停止，未盲目點擊。"
                    )
                if dry_run:
                    self.logger.info(
                        "Dry Run：已找到 Refresh 按鈕 %s，但未點擊。", center
                    )
                else:
                    self.controller.activate_window(window)
                    self._check_stop(stop_event)
                    current_window = self.controller.require_window()
                    if self._window_signature(current_window) != window_signature:
                        raise RuntimeError(
                            "ERP 視窗在切換至前景時發生移動或變更；已停止，未點擊。"
                        )
                    pyautogui.click(center[0], center[1])
                    click_performed = True
                    self.logger.info("已點選 Refresh 按鈕：%s。", center)
            elif action == "wait":
                seconds = float(step["seconds"])
                self.logger.info("等待畫面更新 %.1f 秒。", seconds)
                if stop_event.wait(seconds):
                    return "stopped"
            elif action == "screenshot":
                self.controller.require_window()
                screenshot_path = self.controller.screenshot_window(
                    window,
                    output_dir,
                    step.get("filename", "erp_result.png"),
                )
            else:
                raise ValueError(f"不支援的操作：{action}")

            self.logger.info("步驟 %d/%d 完成。", index, len(self.settings["steps"]))

        if stop_event.is_set():
            return "stopped"
        if screenshot_path is None:
            raise RuntimeError("流程缺少 screenshot 步驟，未擷取執行結果。")
        if dry_run:
            return f"Dry Run 完成：未點擊 ERP；截圖已儲存至\n{screenshot_path}"
        if not click_performed:
            raise RuntimeError("流程未執行 Refresh 點擊。")
        return f"Refresh 操作完成；截圖已儲存至\n{screenshot_path}"

    def _check_stop(self, stop_event: threading.Event) -> None:
        """在每個步驟前檢查緊急停止與 PyAutoGUI 熱角中止。"""
        if stop_event.is_set():
            raise WorkflowStopped("使用者已要求停止流程。")

    def _window_signature(self, window: Any) -> tuple[str, int, int, int, int]:
        """建立視窗標題與幾何位置簽章，防止沿用過期點擊座標。"""
        info = self.controller.describe_window(window)
        return (
            info["title"],
            info["left"],
            info["top"],
            info["width"],
            info["height"],
        )


class WorkflowStopped(RuntimeError):
    """表示流程已收到緊急停止要求。"""
