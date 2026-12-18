"""僅在 ERP 前景視窗內錄製滑鼠及非文字導覽鍵。"""

from __future__ import annotations

import ctypes
import logging
import threading
import time
from ctypes import wintypes
from typing import Any

import pyautogui
from pynput import keyboard, mouse

from erp_controller import ERPController, visible_window_region


NAVIGATION_KEYS = {
    keyboard.Key.enter: "enter",
    keyboard.Key.tab: "tab",
    keyboard.Key.esc: "esc",
    keyboard.Key.up: "up",
    keyboard.Key.down: "down",
    keyboard.Key.left: "left",
    keyboard.Key.right: "right",
}
MODIFIER_KEYS = {
    keyboard.Key.alt,
    keyboard.Key.alt_l,
    keyboard.Key.alt_r,
    keyboard.Key.alt_gr,
    keyboard.Key.ctrl,
    keyboard.Key.ctrl_l,
    keyboard.Key.ctrl_r,
    keyboard.Key.shift,
    keyboard.Key.shift_l,
    keyboard.Key.shift_r,
    keyboard.Key.cmd,
    keyboard.Key.cmd_l,
    keyboard.Key.cmd_r,
}
NAVIGATION_VIRTUAL_KEYS = {key.value.vk for key in NAVIGATION_KEYS}
MODIFIER_VIRTUAL_KEYS = {key.value.vk for key in MODIFIER_KEYS} | {0x10, 0x11, 0x12}
MOUSE_BUTTONS = {
    mouse.Button.left: "left",
    mouse.Button.right: "right",
    mouse.Button.middle: "middle",
}


def screen_scale_percent(window: Any) -> int:
    """取得 ERP 視窗所在螢幕的 Windows 縮放百分比。"""
    user32 = ctypes.windll.user32
    user32.MonitorFromWindow.argtypes = [wintypes.HWND, wintypes.DWORD]
    user32.MonitorFromWindow.restype = wintypes.HANDLE
    monitor = user32.MonitorFromWindow(wintypes.HWND(window._hWnd), 2)
    if not monitor:
        raise ctypes.WinError()
    scale = ctypes.c_int()
    get_scale = ctypes.windll.shcore.GetScaleFactorForMonitor
    get_scale.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_int)]
    get_scale.restype = ctypes.c_long
    result = get_scale(monitor, ctypes.byref(scale))
    if result != 0:
        raise OSError(f"無法取得螢幕縮放比例，HRESULT：0x{result & 0xFFFFFFFF:08X}")
    return scale.value


def window_is_foreground(window: Any) -> bool:
    """確認 Windows 前景視窗正是所選 ERP 視窗。"""
    get_foreground = ctypes.windll.user32.GetForegroundWindow
    get_foreground.restype = wintypes.HWND
    return get_foreground() == window._hWnd


def modifier_is_held() -> bool:
    """檢查目前是否有 Shift、Ctrl、Alt 或 Windows 鍵被按住。"""
    get_state = ctypes.windll.user32.GetAsyncKeyState
    return any(get_state(vk) & 0x8000 for vk in (0x10, 0x11, 0x12, 0x5B, 0x5C))


def point_belongs_to_window(window: Any, x: int, y: int) -> bool:
    """確認座標最上層的視窗屬於指定 ERP，而不是遮擋視窗。"""
    user32 = ctypes.windll.user32
    user32.WindowFromPoint.argtypes = [wintypes.POINT]
    user32.WindowFromPoint.restype = wintypes.HWND
    user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
    user32.GetAncestor.restype = wintypes.HWND
    handle = user32.WindowFromPoint(wintypes.POINT(x, y))
    return bool(handle) and user32.GetAncestor(handle, 2) == window._hWnd


def window_metadata(window: Any) -> dict[str, Any]:
    """記錄視窗大小、標題、主螢幕解析度及縮放設定。"""
    visible_window_region(window)
    width, height = pyautogui.size()
    return {
        "title": window.title,
        "width": int(window.width),
        "height": int(window.height),
        "screen_width": width,
        "screen_height": height,
        "scale_percent": screen_scale_percent(window),
    }


class OperationRecorder:
    """記錄 ERP 前景視窗內的滑鼠點擊及白名單導覽鍵。"""

    def __init__(self, controller: ERPController, logger: logging.Logger) -> None:
        """建立錄製器，尚不啟動系統輸入監聽。"""
        self.controller = controller
        self.logger = logger
        self.lock = threading.Lock()
        self.window: Any = None
        self.metadata: dict[str, Any] | None = None
        self.steps: list[dict[str, Any]] = []
        self.last_time = 0.0
        self.modifiers: set[int] = set()
        self.mouse_listener: mouse.Listener | None = None
        self.keyboard_listener: keyboard.Listener | None = None
        self.error: str | None = None
        self.recording = False
        self.pending_click: tuple[int, int, Any, int, int] | None = None

    def start(self) -> None:
        """檢查 ERP 視窗後啟動滑鼠及鍵盤監聽器。"""
        if self.recording:
            raise RuntimeError("錄製已在進行中。")
        window = self.controller.require_window()
        self.controller.activate_window(window)
        current = self.controller.require_window()
        if current._hWnd != window._hWnd:
            raise RuntimeError("ERP 視窗在開始錄製時變更。")
        window = current
        if not window_is_foreground(window):
            raise RuntimeError("無法確認 ERP 視窗位於前景，未開始錄製。")
        metadata = window_metadata(window)
        with self.lock:
            self.window = window
            self.metadata = metadata
            self.steps = []
            self.error = None
            self.modifiers.clear()
            self.pending_click = None
            self.last_time = time.monotonic()
            self.recording = True
        self.mouse_listener = mouse.Listener(
            on_click=self._on_click,
            win32_event_filter=self._filter_mouse_event,
        )
        self.keyboard_listener = keyboard.Listener(
            on_press=self._on_press,
            win32_event_filter=self._filter_keyboard_event,
        )
        try:
            self.mouse_listener.start()
            self.keyboard_listener.start()
            self.mouse_listener.wait()
            self.keyboard_listener.wait()
        except Exception:
            self.stop()
            raise
        self.logger.info("已開始錄製 ERP 操作；文字及剪貼簿內容不會記錄。")

    def _filter_keyboard_event(self, message: int, data: Any) -> bool:
        """在文字轉換前排除非導覽鍵、非修飾鍵與模擬輸入。"""
        try:
            if data.flags & 0x12:
                return False
            vk = data.vkCode
            if vk in MODIFIER_VIRTUAL_KEYS:
                with self.lock:
                    if message in (0x0100, 0x0104):
                        self.modifiers.add(vk)
                    elif message in (0x0101, 0x0105):
                        self.modifiers.discard(vk)
                return False
            with self.lock:
                allowed = self.recording and not self.modifiers and vk in NAVIGATION_VIRTUAL_KEYS
            return (
                allowed
                and not modifier_is_held()
                and window_is_foreground(self.window)
            )
        except Exception as exc:
            self._fail(exc)
            return False

    def _filter_mouse_event(self, message: int, data: Any) -> bool:
        """只將 ERP 前景的實體滑鼠按下事件傳給錄製器。"""
        try:
            if data.flags & 0x03:
                return False
            if message in (0x0202, 0x0205, 0x0208):
                with self.lock:
                    return self.recording and self.pending_click is not None
            if message not in (0x0201, 0x0204, 0x0207):
                return False
            if not self.recording or not window_is_foreground(self.window):
                return False
            return point_belongs_to_window(self.window, data.pt.x, data.pt.y)
        except Exception as exc:
            self._fail(exc)
            return False

    def stop(self) -> dict[str, Any]:
        """停止監聽並回傳不含文字內容的錄製結果。"""
        with self.lock:
            self.recording = False
            unfinished_click = self.pending_click is not None
            self.pending_click = None
            result = {
                "version": 1,
                "window": dict(self.metadata) if self.metadata else {},
                "steps": [dict(step) for step in self.steps],
            }
        for listener in (self.mouse_listener, self.keyboard_listener):
            if listener is not None:
                listener.stop()
        if unfinished_click:
            self.logger.warning("停止時有尚未完成的滑鼠點擊，該點擊未錄製。")
        self.logger.info("已停止錄製，共記錄 %d 個步驟。", len(result["steps"]))
        return result

    def check_status(self) -> None:
        """檢查背景監聽器及錄製事件處理是否發生錯誤。"""
        with self.lock:
            error = self.error
            recording = self.recording
        if error:
            raise RuntimeError(error)
        if recording and any(
            listener is None or not listener.is_alive()
            for listener in (self.mouse_listener, self.keyboard_listener)
        ):
            raise RuntimeError("錄製監聽器已意外停止。")

    def _record(self, step: dict[str, Any]) -> None:
        """記錄允許的操作及與前一個已錄製操作的間隔。"""
        with self.lock:
            if not self.recording:
                return
            now = time.monotonic()
            delay = round(now - self.last_time, 3)
            if delay > 3600:
                raise RuntimeError("操作間隔超過一小時，已停止錄製。")
            step["delay"] = delay
            self.steps.append(step)
            self.last_time = now
            number = len(self.steps)
        self.logger.info("已錄製第 %d 步：%s，間隔 %.3f 秒。", number, step["action"], delay)

    def _on_click(self, x: int, y: int, button: Any, pressed: bool) -> None:
        """只記錄 ERP 內完整的點擊，不將拖曳誤記為點擊。"""
        if button not in MOUSE_BUTTONS:
            return
        try:
            if not pressed:
                with self.lock:
                    pending = self.pending_click
                    self.pending_click = None
                if pending is None:
                    return
                start_x, start_y, start_button, start_left, start_top = pending
                if button != start_button or abs(x - start_x) > 3 or abs(y - start_y) > 3:
                    raise RuntimeError("偵測到拖曳或未完成點擊；錄製已停止。")
                if (
                    not self.recording
                    or not window_is_foreground(self.window)
                    or not point_belongs_to_window(self.window, x, y)
                    or modifier_is_held()
                    or (int(self.window.left), int(self.window.top)) != (start_left, start_top)
                ):
                    raise RuntimeError("點擊完成前 ERP 焦點或修飾鍵已變更；錄製已停止。")
                if window_metadata(self.window) != self.metadata:
                    raise RuntimeError("ERP 視窗大小或螢幕設定變更，已停止錄製。")
                self._record({
                    "action": "click",
                    "x": int(start_x - start_left),
                    "y": int(start_y - start_top),
                    "button": MOUSE_BUTTONS[button],
                })
                return
            window = self.window
            if not self.recording or not window_is_foreground(window):
                return
            with self.lock:
                modified = bool(self.modifiers)
            if modified or modifier_is_held():
                return
            left, top, width, height = visible_window_region(window)
            if not (left <= x < left + width and top <= y < top + height):
                return
            if not point_belongs_to_window(window, x, y):
                return
            if window_metadata(window) != self.metadata:
                raise RuntimeError("ERP 視窗大小或螢幕設定變更，已停止錄製。")
            with self.lock:
                if self.pending_click is not None:
                    raise RuntimeError("偵測到重疊的滑鼠點擊；錄製已停止。")
                self.pending_click = (
                    int(x), int(y), button, int(window.left), int(window.top)
                )
        except Exception as exc:
            self._fail(exc)

    def _on_press(self, key: Any) -> None:
        """忽略所有文字與組合鍵，只記錄 ERP 前景的導覽鍵。"""
        try:
            if key not in NAVIGATION_KEYS:
                return
            with self.lock:
                modified = bool(self.modifiers)
                pending = self.pending_click is not None
            if pending:
                raise RuntimeError("滑鼠點擊未完成時收到按鍵；錄製已停止。")
            if modified or not self.recording or not window_is_foreground(self.window):
                return
            if window_metadata(self.window) != self.metadata:
                raise RuntimeError("ERP 視窗大小或螢幕設定變更，已停止錄製。")
            self._record({"action": "key", "key": NAVIGATION_KEYS[key]})
        except Exception as exc:
            self._fail(exc)

    def _fail(self, exc: Exception) -> None:
        """保存錄製錯誤並阻止後續事件繼續寫入。"""
        with self.lock:
            self.error = f"錄製失敗：{exc}"
            self.recording = False
        self.logger.exception("錄製發生錯誤，已停止接收事件。")
