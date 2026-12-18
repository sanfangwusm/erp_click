"""Oracle EBS Java Forms 視窗偵測與螢幕擷取。"""

from __future__ import annotations

import ctypes
import logging
import os
from ctypes import wintypes
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

import pyautogui
import pygetwindow


def _is_current_process_window(window: Any) -> bool:
    """判斷視窗是否屬於本工具的程序，避免誤認為 ERP。"""
    process_id = wintypes.DWORD()
    thread_id = ctypes.windll.user32.GetWindowThreadProcessId(
        wintypes.HWND(window._hWnd), ctypes.byref(process_id)
    )
    if not thread_id:
        raise ctypes.WinError()
    return process_id.value == os.getpid()


def visible_window_region(window: Any) -> tuple[int, int, int, int]:
    """取得 ERP 視窗與主螢幕相交的可見區域。"""
    left = int(window.left)
    top = int(window.top)
    right = left + int(window.width)
    bottom = top + int(window.height)
    screen_width, screen_height = pyautogui.size()
    visible_left = max(0, left)
    visible_top = max(0, top)
    visible_right = min(screen_width, right)
    visible_bottom = min(screen_height, bottom)
    if visible_right <= visible_left or visible_bottom <= visible_top:
        raise ValueError(
            "ERP 視窗不在主螢幕可見範圍內，或已最小化；請移至主螢幕並還原視窗。"
        )
    return (
        visible_left,
        visible_top,
        visible_right - visible_left,
        visible_bottom - visible_top,
    )


class ERPController:
    """以視窗標題關鍵字定位並操作 ERP 視窗。"""

    def __init__(self, title_keywords: list[str]) -> None:
        """儲存 ERP 視窗標題關鍵字並啟用 PyAutoGUI 安全機制。"""
        self.title_keywords = [keyword.casefold() for keyword in title_keywords]
        self.logger = logging.getLogger(__name__)
        pyautogui.FAILSAFE = True

    def find_window(self) -> Optional[Any]:
        """回傳唯一符合標題的外部視窗；多個相符時停止。"""
        if not self.title_keywords:
            raise ValueError("ERP 視窗標題關鍵字不可為空。")
        matches = []
        for window in pygetwindow.getAllWindows():
            title = (window.title or "").strip()
            if title and any(keyword in title.casefold() for keyword in self.title_keywords):
                if (
                    window.width > 0
                    and window.height > 0
                    and not _is_current_process_window(window)
                ):
                    matches.append(window)
        if len(matches) > 1:
            raise RuntimeError(
                "找到多個符合條件的 ERP 視窗；請在設定中使用更精確的標題關鍵字。"
            )
        return matches[0] if matches else None

    def describe_window(self, window: Any) -> dict[str, Any]:
        """取得 ERP 視窗標題、位置及大小。"""
        return {
            "title": window.title,
            "left": int(window.left),
            "top": int(window.top),
            "width": int(window.width),
            "height": int(window.height),
        }

    def activate_window(self, window: Any) -> None:
        """將 ERP 視窗切換至前景，並回報啟用失敗。"""
        try:
            window.activate()
        except Exception as exc:
            self.logger.exception("無法切換 ERP 視窗至前景。")
            raise RuntimeError(f"無法切換 ERP 視窗至前景：{exc}") from exc

    def require_window(self) -> Any:
        """重新偵測視窗；找不到時以錯誤停止目前流程。"""
        window = self.find_window()
        if window is None:
            raise RuntimeError("找不到 Oracle ERP 視窗；已停止，未執行滑鼠操作。")
        return window

    def screenshot_window(
        self, window: Any, output_dir: Path, filename: str
    ) -> Path:
        """擷取 ERP 視窗在主螢幕上的可見區域並儲存 PNG。"""
        current = self.require_window()
        if current != window:
            window = current
        region = visible_window_region(window)
        output_dir.mkdir(parents=True, exist_ok=True)
        safe_name = Path(filename).name
        if not safe_name:
            safe_name = "erp_result.png"
        stem = Path(safe_name).stem or "erp_result"
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
        output_path = output_dir / f"{stem}_{timestamp}.png"
        pyautogui.screenshot(region=region).save(output_path)
        self.logger.info("已儲存 ERP 視窗截圖：%s", output_path)
        return output_path
