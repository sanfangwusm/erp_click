"""受限的鍵盤操作工具；MVP 流程不會呼叫本模組。"""

from __future__ import annotations

import logging

import pyautogui


class KeyboardController:
    """僅提供明確列出的導覽鍵操作，並支援 Dry Run。"""

    ALLOWED_KEYS = {"enter", "tab", "esc", "up", "down", "left", "right"}

    def __init__(self) -> None:
        """初始化日誌並啟用 PyAutoGUI 緊急停止。"""
        self.logger = logging.getLogger(__name__)
        pyautogui.FAILSAFE = True

    def press_navigation_key(self, key: str, dry_run: bool = True) -> None:
        """按下白名單導覽鍵；其他按鍵一律拒絕。"""
        normalized_key = key.casefold()
        if normalized_key not in self.ALLOWED_KEYS:
            raise ValueError(f"不允許此按鍵操作：{key}")
        if dry_run:
            self.logger.info("Dry Run：略過鍵盤操作 %s。", normalized_key)
            return
        self.logger.info("執行鍵盤操作：%s。", normalized_key)
        pyautogui.press(normalized_key)
