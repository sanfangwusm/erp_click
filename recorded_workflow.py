"""受信任白名單與帶畫面標記的錄製流程重播。"""

from __future__ import annotations

import hashlib
import json
import math
import os
import threading
import time
from pathlib import Path
from typing import Any

import pyautogui
from PIL import Image

from erp_controller import ERPController, visible_window_region
from operation_recorder import point_belongs_to_window, window_is_foreground, window_metadata


ALLOWED_KEYS = {"enter", "tab", "esc", "up", "down", "left", "right"}
ALLOWED_BUTTONS = {"left", "right", "middle"}


def _positive_integer(value: Any) -> bool:
    """判斷數值是否為非布林且大於零的整數。"""
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _anchor_digest(path: Path) -> str:
    """驗證本機 PNG 標記圖並計算內容雜湊。"""
    if not path.is_absolute() or path.suffix.casefold() != ".png":
        raise ValueError("畫面標記必須是本機絕對路徑的 PNG 檔案。")
    if path.drive.startswith("\\\\"):
        raise ValueError("畫面標記不可使用網路路徑。")
    with Image.open(path) as image:
        image.verify()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def validate_recording(recording: Any) -> None:
    """嚴格驗證錄製資料，拒絕文字、未知動作及額外欄位。"""
    if not isinstance(recording, dict) or set(recording) != {"version", "window", "steps"}:
        raise ValueError("錄製 JSON 格式無效或含不允許的欄位。")
    if type(recording["version"]) is not int or recording["version"] != 1:
        raise ValueError("不支援此錄製 JSON 版本。")
    window = recording["window"]
    window_keys = {
        "title", "width", "height", "screen_width", "screen_height", "scale_percent"
    }
    if not isinstance(window, dict) or set(window) != window_keys:
        raise ValueError("錄製 JSON 的視窗資訊無效。")
    if not isinstance(window["title"], str) or not window["title"].strip():
        raise ValueError("錄製視窗標題不可為空。")
    if not all(_positive_integer(window[key]) for key in window_keys - {"title"}):
        raise ValueError("錄製視窗大小、解析度及縮放設定必須為正整數。")
    steps = recording["steps"]
    if not isinstance(steps, list) or not steps or len(steps) > 10000:
        raise ValueError("錄製步驟必須介於 1 到 10000 個。")
    for index, step in enumerate(steps, 1):
        if not isinstance(step, dict):
            raise ValueError(f"第 {index} 步不是有效物件。")
        action = step.get("action")
        required = (
            {"action", "delay", "x", "y", "button"}
            if action == "click"
            else {"action", "delay", "key"} if action == "key" else set()
        )
        if not required or not required.issubset(step) or set(step) - required - {"anchor"}:
            raise ValueError(f"第 {index} 步含不允許的操作或欄位。")
        delay = step["delay"]
        if (
            isinstance(delay, bool)
            or not isinstance(delay, (int, float))
            or not math.isfinite(delay)
            or not 0 <= delay <= 3600
        ):
            raise ValueError(f"第 {index} 步的時間間隔必須介於 0 至 3600 秒。")
        if action == "click":
            if not isinstance(step["button"], str) or step["button"] not in ALLOWED_BUTTONS:
                raise ValueError(f"第 {index} 步的滑鼠按鍵不受支援。")
            for axis, dimension in (("x", "width"), ("y", "height")):
                value = step[axis]
                if type(value) is not int or not 0 <= value < window[dimension]:
                    raise ValueError(f"第 {index} 步的相對座標超出視窗範圍。")
        elif not isinstance(step["key"], str) or step["key"] not in ALLOWED_KEYS:
            raise ValueError(f"第 {index} 步的按鍵不受支援。")
        if "anchor" in step:
            anchor = step["anchor"]
            if (
                not isinstance(anchor, dict)
                or set(anchor) != {"path", "sha256"}
                or not isinstance(anchor["path"], str)
                or not isinstance(anchor["sha256"], str)
                or len(anchor["sha256"]) != 64
                or any(c not in "0123456789abcdef" for c in anchor["sha256"])
            ):
                raise ValueError(f"第 {index} 步的畫面標記格式無效。")


def assign_anchor(recording: dict[str, Any], index: int, path: Path) -> None:
    """為指定步驟設定使用者選擇的本機畫面標記圖。"""
    validate_recording(recording)
    if not 0 <= index < len(recording["steps"]):
        raise IndexError("未選擇有效步驟。")
    if path.drive.startswith("\\\\"):
        raise ValueError("畫面標記不可使用網路路徑。")
    path = path.resolve()
    recording["steps"][index]["anchor"] = {
        "path": str(path),
        "sha256": _anchor_digest(path),
    }


def step_fingerprint(recording: dict[str, Any], index: int) -> str:
    """計算包含視窗、動作及標記圖片雜湊的唯讀核准識別碼。"""
    validate_recording(recording)
    if type(index) is not int or not 0 <= index < len(recording["steps"]):
        raise IndexError("未選擇有效步驟。")
    step = recording["steps"][index]
    if "anchor" not in step:
        raise ValueError(f"第 {index + 1} 步尚未設定畫面標記圖。")
    anchor = step["anchor"]
    if _anchor_digest(Path(anchor["path"])) != anchor["sha256"]:
        raise ValueError(f"第 {index + 1} 步畫面標記已變更；請重新選取並審核。")
    identity = {key: value for key, value in step.items() if key not in {"delay", "anchor"}}
    identity["anchor_sha256"] = anchor["sha256"]
    payload = {"window": recording["window"], "step": identity}
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def load_approvals(path: Path) -> set[str]:
    """讀取獨立的本機唯讀白名單；不存在時不允許任何步驟。"""
    if not path.exists():
        return set()
    with path.open(encoding="utf-8") as file:
        data = json.load(file)
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "approvals"}
        or type(data["version"]) is not int
        or data["version"] != 1
        or not isinstance(data["approvals"], list)
        or any(
            not isinstance(item, str)
            or len(item) != 64
            or any(c not in "0123456789abcdef" for c in item)
            for item in data["approvals"]
        )
    ):
        raise ValueError("本機唯讀白名單格式無效；已停止執行。")
    return set(data["approvals"])


def save_approval(path: Path, fingerprint: str) -> None:
    """將使用者明確審核的步驟加入獨立本機白名單。"""
    if (
        not isinstance(fingerprint, str)
        or len(fingerprint) != 64
        or any(c not in "0123456789abcdef" for c in fingerprint)
    ):
        raise ValueError("唯讀核准識別碼無效。")
    approvals = load_approvals(path)
    approvals.add(fingerprint)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump({"version": 1, "approvals": sorted(approvals)}, file, indent=2)
    os.replace(temporary, path)


class RecordedWorkflow:
    """檢查視窗、畫面標記及使用者授權後重播錄製操作。"""

    def __init__(
        self, recording: dict[str, Any], controller: ERPController, logger: Any
    ) -> None:
        """保存驗證過的錄製資料及 ERP 控制器。"""
        validate_recording(recording)
        self.recording = recording
        self.controller = controller
        self.logger = logger

    def fingerprints(self, indices: list[int]) -> list[str]:
        """驗證指定步驟的標記檔案，回傳逐步核准識別碼。"""
        return [step_fingerprint(self.recording, index) for index in indices]

    def run(
        self,
        indices: list[int],
        dry_run: bool,
        allowed_fingerprints: set[str],
        stop_event: threading.Event,
    ) -> str:
        """依序執行經授權步驟；任何檢查失敗時立即停止。"""
        if not indices:
            raise ValueError("未選擇任何重播步驟。")
        for index in indices:
            if stop_event.is_set():
                return "stopped"
            fingerprint = step_fingerprint(self.recording, index)
            step = self.recording["steps"][index]
            self.logger.info(
                "開始錄製重播步驟 %d/%d：%s%s",
                index + 1,
                len(self.recording["steps"]),
                step["action"],
                "（Dry Run）" if dry_run else "",
            )
            if not dry_run and fingerprint not in allowed_fingerprints:
                raise PermissionError(f"第 {index + 1} 步尚未獲得執行授權。")
            if stop_event.wait(step["delay"]):
                return "stopped"
            window = self.controller.require_window()
            if window_metadata(window) != self.recording["window"]:
                raise RuntimeError("ERP 視窗標題、大小、解析度或縮放不符錄製設定。")
            try:
                self.controller.activate_window(window)
            except RuntimeError as exc:
                self.logger.warning("自動切換 ERP 視窗失敗，等待手動切換：%s", exc)
            deadline = time.monotonic() + 10.0
            if not window_is_foreground(window):
                self.logger.warning("等待 ERP 視窗切換至前景，請在 10 秒內點選 ERP 標題列。")
                while True:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise RuntimeError(
                            "10 秒內無法確認 ERP 視窗在前景；已停止重播。"
                            "請關閉 ERP 對話框或點選 ERP 標題列後重試。"
                        )
                    if stop_event.wait(min(0.1, remaining)):
                        return "stopped"
                    current = self.controller.require_window()
                    if (
                        current._hWnd != window._hWnd
                        or window_metadata(current) != self.recording["window"]
                    ):
                        raise RuntimeError("等待前景時 ERP 視窗或設定已變更；已停止重播。")
                    if window_is_foreground(current):
                        window = current
                        break
            if stop_event.is_set():
                return "stopped"
            region = visible_window_region(window)
            position = (int(window.left), int(window.top))
            anchor = step["anchor"]
            with Image.open(anchor["path"]) as image:
                if image.width > region[2] or image.height > region[3]:
                    raise ValueError(f"第 {index + 1} 步畫面標記大於 ERP 可見區域。")
            try:
                match = pyautogui.locateOnScreen(
                    anchor["path"], region=region, confidence=0.9
                )
            except pyautogui.ImageNotFoundException:
                match = None
            if match is None:
                raise RuntimeError(f"第 {index + 1} 步畫面標記不符；已停止重播。")
            anchor_x = int(match.left + match.width // 2)
            anchor_y = int(match.top + match.height // 2)
            if not point_belongs_to_window(window, anchor_x, anchor_y):
                raise RuntimeError(f"第 {index + 1} 步畫面標記被其他視窗遮擋；已停止重播。")
            if step_fingerprint(self.recording, index) != fingerprint:
                raise RuntimeError("畫面標記或步驟在執行期間變更；已停止重播。")
            current = self.controller.require_window()
            if (
                current._hWnd != window._hWnd
                or window_metadata(current) != self.recording["window"]
                or not window_is_foreground(current)
                or (int(current.left), int(current.top)) != position
            ):
                raise RuntimeError("ERP 視窗在執行期間變更；已停止重播。")
            if stop_event.is_set():
                return "stopped"
            if step["action"] == "click":
                x, y = position[0] + step["x"], position[1] + step["y"]
                if not (
                    match.left <= x < match.left + match.width
                    and match.top <= y < match.top + match.height
                    and pyautogui.onScreen(x, y)
                    and point_belongs_to_window(window, x, y)
                ):
                    raise RuntimeError(
                        f"第 {index + 1} 步點擊位置不在標記圖內或被遮擋；已停止重播。"
                    )
                if not dry_run:
                    pyautogui.click(x, y, button=step["button"])
            elif not dry_run:
                pyautogui.press(step["key"])
            self.logger.info(
                "%s錄製步驟 %d/%d：%s",
                "Dry Run：" if dry_run else "已執行",
                index + 1,
                len(self.recording["steps"]),
                step["action"],
            )
        return "success"
