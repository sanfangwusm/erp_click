"""於 ERP 視窗範圍內尋找指定按鈕圖片。"""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Any, Optional

import pyautogui
from PIL import Image

from erp_controller import visible_window_region


class ImageRecognition:
    """以 PyAutoGUI/OpenCV 在 ERP 視窗內定位圖片。"""

    def __init__(self, poll_interval: float = 0.25) -> None:
        """設定短間隔輪詢並啟用 PyAutoGUI 緊急停止。"""
        self.poll_interval = poll_interval
        self.logger = logging.getLogger(__name__)
        pyautogui.FAILSAFE = True

    def find_center(
        self,
        image_path: Path,
        window: Any,
        confidence: float,
        timeout: float,
        stop_event: threading.Event,
    ) -> Optional[tuple[int, int]]:
        """在指定視窗區域尋找圖片，超時或停止時不回傳座標。"""
        if not image_path.is_file():
            raise FileNotFoundError(f"找不到按鈕範本圖片：{image_path}")
        if not 0.5 <= confidence <= 1.0:
            raise ValueError("confidence 必須介於 0.5 到 1.0。")
        if not 0 <= timeout <= 120:
            raise ValueError("timeout 必須介於 0 到 120 秒。")

        region = visible_window_region(window)
        with Image.open(image_path) as template:
            template_width, template_height = template.size
        if template_width > region[2] or template_height > region[3]:
            raise ValueError(
                f"按鈕範本大小為 {template_width}×{template_height}，"
                f"大於 ERP 視窗在主螢幕上的可見區域 {region[2]}×{region[3]}；"
                "請還原視窗並確認按鈕完整可見。"
            )
        self.logger.info("ERP 視窗主螢幕搜尋區域：%s。", region)
        deadline = time.monotonic() + timeout
        while True:
            if stop_event.is_set():
                return None
            try:
                location = pyautogui.locateCenterOnScreen(
                    str(image_path),
                    confidence=confidence,
                    region=region,
                )
            except pyautogui.ImageNotFoundException:
                location = None

            if location is not None:
                center = (int(location.x), int(location.y))
                self.logger.info("已辨識按鈕圖片 %s，中心座標：%s", image_path.name, center)
                return center
            if time.monotonic() >= deadline:
                self.logger.error(
                    "在 %.1f 秒內找不到圖片：%s；未執行點擊。",
                    timeout,
                    image_path,
                )
                return None
            stop_event.wait(min(self.poll_interval, max(0, deadline - time.monotonic())))
