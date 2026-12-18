"""錄製、審核及安全重播 ERP 操作的 Tkinter 視窗。"""

from __future__ import annotations

import json
import logging
import math
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from erp_controller import ERPController
from operation_recorder import OperationRecorder
from recorded_workflow import (
    RecordedWorkflow,
    assign_anchor,
    load_approvals,
    save_approval,
    step_fingerprint,
    validate_recording,
)


class RecorderWindow:
    """管理錄製結果、逐步畫面標記、唯讀核准及重播。"""

    def __init__(
        self,
        parent: tk.Tk,
        keywords: list[str],
        approval_path: Path,
        dry_run: tk.BooleanVar,
        on_close: Callable[[], None],
    ) -> None:
        """建立錄製視窗；保留原本 Refresh 操作介面的獨立性。"""
        self.window = tk.Toplevel(parent)
        self.window.title("ERP 操作錄製與重播")
        self.window.geometry("900x540")
        self.window.protocol("WM_DELETE_WINDOW", self.close)
        self.controller = ERPController(keywords)
        self.logger = logging.getLogger(__name__)
        self.recorder = OperationRecorder(self.controller, self.logger)
        self.approval_path = approval_path
        self.dry_run = dry_run
        self.on_close = on_close
        self.recording: dict[str, Any] | None = None
        self.busy = False
        self.stop_event = threading.Event()
        self.results: queue.Queue[tuple[str, str, int]] = queue.Queue()
        self.status = tk.StringVar(value="尚無錄製流程。")
        self.repeat_enabled = tk.BooleanVar(value=False)
        self.repeat_count = tk.StringVar(value="2")
        self.repeat_interval = tk.StringVar(value="3")
        self._build_ui()
        self.window.after(200, self._poll)

    def _build_ui(self) -> None:
        """建立錄製、白名單、畫面標記及重播操作元件。"""
        container = ttk.Frame(self.window, padding=12)
        container.pack(fill=tk.BOTH, expand=True)
        ttk.Label(
            container,
            text="只錄製 ERP 內的滑鼠點擊及導覽鍵；文字、剪貼簿與組合鍵不會記錄。",
            wraplength=850,
        ).pack(anchor=tk.W)
        self.mode_label = ttk.Label(container, textvariable=self.status, wraplength=850)
        self.mode_label.pack(anchor=tk.W, pady=6)

        controls = ttk.Frame(container)
        controls.pack(fill=tk.X, pady=4)
        self.start_button = ttk.Button(controls, text="開始錄製", command=self._start)
        self.start_button.pack(side=tk.LEFT, padx=(0, 4))
        self.stop_record_button = ttk.Button(
            controls, text="停止錄製", command=self._stop_record, state=tk.DISABLED
        )
        self.stop_record_button.pack(side=tk.LEFT, padx=4)
        self.save_button = ttk.Button(controls, text="儲存 JSON", command=self._save)
        self.save_button.pack(side=tk.LEFT, padx=4)
        self.load_button = ttk.Button(controls, text="載入 JSON", command=self._load)
        self.load_button.pack(side=tk.LEFT, padx=4)
        self.anchor_button = ttk.Button(
            controls, text="設定步驟畫面標記", command=self._assign_anchor
        )
        self.anchor_button.pack(side=tk.LEFT, padx=4)
        self.approve_button = ttk.Button(
            controls, text="審核加入唯讀白名單", command=self._approve
        )
        self.approve_button.pack(side=tk.LEFT, padx=4)

        self.steps = tk.Listbox(container, selectmode=tk.SINGLE, exportselection=False)
        self.steps.pack(fill=tk.BOTH, expand=True, pady=6)
        actions = ttk.Frame(container)
        actions.pack(fill=tk.X)
        self.single_button = ttk.Button(
            actions, text="單步執行選取步驟", command=self._single_step
        )
        self.single_button.pack(side=tk.LEFT, padx=(0, 4))
        self.replay_button = ttk.Button(actions, text="從頭重播", command=self._replay)
        self.replay_button.pack(side=tk.LEFT, padx=4)
        self.stop_button = ttk.Button(
            actions, text="緊急停止重播", command=self._stop_replay, state=tk.DISABLED
        )
        self.stop_button.pack(side=tk.LEFT, padx=4)
        self.dry_run_checkbox = ttk.Checkbutton(
            actions, text="Dry Run（預設開啟，不實際操作）", variable=self.dry_run
        )
        self.dry_run_checkbox.pack(side=tk.LEFT, padx=12)
        repeat_controls = ttk.Frame(container)
        repeat_controls.pack(fill=tk.X, pady=(4, 0))
        self.repeat_checkbox = ttk.Checkbutton(
            repeat_controls,
            text="反覆執行整個流程",
            variable=self.repeat_enabled,
            command=self._update_repeat_controls,
        )
        self.repeat_checkbox.pack(side=tk.LEFT)
        ttk.Label(repeat_controls, text="總執行次數：").pack(side=tk.LEFT, padx=(12, 0))
        self.repeat_entry = ttk.Spinbox(
            repeat_controls, from_=2, to=1000, width=6, textvariable=self.repeat_count
        )
        self.repeat_entry.pack(side=tk.LEFT)
        ttk.Label(repeat_controls, text="（2–1000 次）").pack(side=tk.LEFT, padx=4)
        ttk.Label(repeat_controls, text="每輪間隔（秒）：").pack(
            side=tk.LEFT, padx=(12, 0)
        )
        self.interval_entry = ttk.Entry(
            repeat_controls, width=8, textvariable=self.repeat_interval
        )
        self.interval_entry.pack(side=tk.LEFT)
        self.repeat_entry.configure(state=tk.DISABLED)
        self.interval_entry.configure(state=tk.DISABLED)
        ttk.Label(
            container,
            text="每個步驟都需先選擇不含敏感資料的 PNG 畫面標記；"
            "滑鼠點擊位置必須位於標記圖片內。",
            wraplength=850,
        ).pack(anchor=tk.W, pady=(8, 0))
        self.edit_buttons = [
            self.start_button, self.save_button, self.load_button, self.anchor_button,
            self.approve_button, self.single_button, self.replay_button,
        ]

    def _start(self) -> None:
        """確認隱私限制後開始錄製，不保存任何文字按鍵。"""
        if self.busy or self.recorder.recording:
            return
        if self.recording and not messagebox.askyesno(
            "開始新錄製", "目前流程尚在記憶體中；開始新錄製會取代它。繼續嗎？",
            parent=self.window,
        ):
            return
        if not messagebox.askyesno(
            "錄製限制",
            "僅記錄 ERP 視窗內的滑鼠點擊及導覽鍵；文字、組合鍵與剪貼簿不會記錄，"
            "因此含文字輸入的流程無法完整重播。\n\n開始後請在 ERP 操作，"
            "完成時回到本視窗按「停止錄製」。",
            parent=self.window,
        ):
            return
        try:
            self.recorder.start()
        except Exception as exc:
            self.logger.exception("無法開始錄製：%s", exc)
            messagebox.showerror("錄製失敗", str(exc), parent=self.window)
            return
        self.recording = None
        self.steps.delete(0, tk.END)
        self.status.set("錄製中：請操作 ERP；文字輸入不會記錄。")
        self._set_controls(recording=True, busy=False)

    def _stop_record(self) -> None:
        """停止錄製並顯示已記錄的非文字步驟。"""
        if not self.recorder.recording and not self.recorder.error:
            return
        self.recording = self.recorder.stop()
        self._set_controls(recording=False, busy=False)
        self._refresh_steps()
        self.status.set(f"錄製已停止，共 {len(self.recording['steps'])} 步。")

    def _save(self) -> None:
        """將嚴格驗證的錄製步驟存成 JSON。"""
        try:
            recording = self._require_recording()
            validate_recording(recording)
            path = filedialog.asksaveasfilename(
                parent=self.window, title="儲存錄製流程",
                defaultextension=".json", filetypes=[("JSON 檔案", "*.json")],
            )
            if not path:
                return
            with open(path, "w", encoding="utf-8") as file:
                json.dump(recording, file, ensure_ascii=False, indent=2)
            self.logger.info("已儲存錄製流程，共 %d 步。", len(recording["steps"]))
            self.status.set(f"已儲存：{path}")
        except (OSError, ValueError, TypeError) as exc:
            self.logger.exception("無法儲存錄製流程：%s", exc)
            messagebox.showerror("儲存失敗", str(exc), parent=self.window)

    def _load(self) -> None:
        """載入錄製 JSON，拒絕文字及未支援的操作欄位。"""
        path = filedialog.askopenfilename(
            parent=self.window, title="載入錄製流程",
            filetypes=[("JSON 檔案", "*.json")],
        )
        if not path:
            return
        try:
            with open(path, encoding="utf-8") as file:
                recording = json.load(file)
            validate_recording(recording)
            self.recording = recording
            self._refresh_steps()
            self.status.set(f"已載入：{path}；請核對每一步的畫面標記。")
            self.logger.info("已載入錄製流程，共 %d 步。", len(recording["steps"]))
        except (OSError, ValueError, TypeError) as exc:
            self.logger.exception("無法載入錄製流程：%s", exc)
            messagebox.showerror("載入失敗", str(exc), parent=self.window)

    def _assign_anchor(self) -> None:
        """為選取的步驟指定不含敏感資料的 PNG 畫面標記。"""
        try:
            recording = self._require_recording()
            index = self._selected_index()
            path = filedialog.askopenfilename(
                parent=self.window, title="選擇此步驟的畫面標記 PNG",
                filetypes=[("PNG 圖片", "*.png")],
            )
            if not path:
                return
            assign_anchor(recording, index, Path(path))
            self._refresh_steps(index)
            self.status.set(f"第 {index + 1} 步畫面標記已設定；請儲存 JSON。")
        except (OSError, ValueError, TypeError, IndexError) as exc:
            self.logger.exception("無法設定畫面標記：%s", exc)
            messagebox.showerror("設定失敗", str(exc), parent=self.window)

    def _approve(self) -> None:
        """僅在使用者明確核對後，將單一步驟加入本機唯讀白名單。"""
        try:
            recording = self._require_recording()
            index = self._selected_index()
            fingerprint = step_fingerprint(recording, index)
            description = self._step_description(index, recording["steps"][index])
            if not messagebox.askyesno(
                "確認唯讀操作",
                f"請確認此步驟在該 ERP 畫面中確實只讀取資料，"
                f"不會儲存、提交、刪除或修改資料：\n\n{description}\n"
                f"畫面標記：{recording['steps'][index]['anchor']['path']}\n\n"
                "程式無法自行判斷 ERP 動作是否唯讀。"
                "核准後，此步驟及目前標記圖可於未來重播。",
                parent=self.window,
            ):
                return
            save_approval(self.approval_path, fingerprint)
            self.logger.warning("使用者已將第 %d 步加入本機唯讀白名單。", index + 1)
            self.status.set(f"第 {index + 1} 步已加入本機唯讀白名單。")
        except (OSError, ValueError, TypeError, IndexError) as exc:
            self.logger.exception("無法核准唯讀步驟：%s", exc)
            messagebox.showerror("核准失敗", str(exc), parent=self.window)

    def _single_step(self) -> None:
        """僅重播目前選取的步驟。"""
        try:
            self._begin_replay([self._selected_index()])
        except (ValueError, IndexError) as exc:
            messagebox.showerror("無法單步執行", str(exc), parent=self.window)

    def _replay(self) -> None:
        """從第一步開始依序重播整個錄製流程。"""
        try:
            recording = self._require_recording()
            count = 1
            interval = 3.0
            if self.repeat_enabled.get():
                value = self.repeat_count.get().strip()
                if not value.isascii() or not value.isdecimal() or len(value) > 4:
                    raise ValueError("反覆執行總次數必須是 2 到 1000 的整數。")
                count = int(value)
                if not 2 <= count <= 1000:
                    raise ValueError("反覆執行總次數必須是 2 到 1000 的整數。")
                try:
                    interval = float(self.repeat_interval.get().strip())
                except ValueError:
                    raise ValueError("每輪間隔必須是有效的非負秒數。") from None
                if not math.isfinite(interval) or not 0 <= interval <= threading.TIMEOUT_MAX:
                    raise ValueError("每輪間隔必須是有效的非負秒數，且不可超過系統等待時間上限。")
            self._begin_replay(list(range(len(recording["steps"]))), count, interval)
        except (ValueError, IndexError) as exc:
            messagebox.showerror("無法重播", str(exc), parent=self.window)

    def _begin_replay(
        self, indices: list[int], repeat_count: int = 1, interval: float = 3.0,
    ) -> None:
        """核對標記與白名單；對未核准的實際操作要求額外授權。"""
        if self.busy or self.recorder.recording:
            return
        try:
            recording = self._require_recording()
            engine = RecordedWorkflow(recording, self.controller, self.logger)
            fingerprints = engine.fingerprints(indices)
            approved = load_approvals(self.approval_path)
            dry_run = self.dry_run.get()
            unapproved = [
                index for index, fingerprint in zip(indices, fingerprints)
                if fingerprint not in approved
            ]
            allowed = approved
            if unapproved and not dry_run:
                descriptions = "\n".join(
                    self._step_description(index, recording["steps"][index])
                    for index in unapproved
                )
                if not messagebox.askyesno(
                    "額外授權：可能修改 ERP 資料",
                    "下列步驟未加入唯讀白名單，可能會修改或提交 ERP 資料：\n\n"
                    f"{descriptions}\n\n"
                    f"本次將執行 {repeat_count} 輪。"
                    "確認已逐項審核，並明確授權本次實際執行這些步驟？",
                    parent=self.window,
                ):
                    self.logger.warning("使用者未授權未核准的步驟；重播未開始。")
                    return
                allowed = approved | {
                    fingerprint for index, fingerprint in zip(indices, fingerprints)
                    if index in unapproved
                }
                self.logger.warning("使用者已額外授權 %d 個步驟，本次有效。", len(unapproved))
            self.logger.info(
                "錄製流程將執行 %d 輪，每輪間隔 %s 秒%s。",
                repeat_count, interval, "（Dry Run）" if dry_run else "",
            )
            self.stop_event.clear()
            self.busy = True
            self._set_controls(recording=False, busy=True)
            mode = "Dry Run" if dry_run else "重播"
            self.status.set(
                f"{mode} 執行中；若 ERP 未切到前景，請在等待時點選 ERP 標題列。"
            )
            threading.Thread(
                target=self._run_replay,
                args=(engine, indices, dry_run, allowed, repeat_count, interval),
                daemon=True,
            ).start()
        except (OSError, ValueError, TypeError, IndexError) as exc:
            self.logger.exception("重播未開始：%s", exc)
            messagebox.showerror("無法重播", str(exc), parent=self.window)

    def _run_replay(
        self, engine: RecordedWorkflow, indices: list[int], dry_run: bool,
        allowed: set[str], repeat_count: int, interval: float,
    ) -> None:
        """在背景執行緒執行流程，並以佇列通知 GUI。"""
        try:
            for cycle in range(1, repeat_count + 1):
                if self.stop_event.is_set():
                    self.results.put(("stopped", "已停止。", indices[0]))
                    return
                progress = f"執行第 {cycle}/{repeat_count} 輪。"
                self.logger.info(progress)
                self.results.put((
                    "progress",
                    f"{progress}若 ERP 未切到前景，請在等待時點選 ERP 標題列。",
                    indices[0],
                ))
                result = engine.run(indices, dry_run, allowed, self.stop_event)
                if result == "stopped" or self.stop_event.is_set():
                    self.results.put(("stopped", f"已停止（第 {cycle}/{repeat_count} 輪）。", indices[0]))
                    return
                if result != "success":
                    raise RuntimeError(f"重播回傳未預期的結果：{result}")
                self.logger.info("已完成第 %d/%d 輪。", cycle, repeat_count)
                if cycle < repeat_count and self.stop_event.wait(interval):
                    self.results.put(("stopped", f"已停止（完成 {cycle}/{repeat_count} 輪）。", indices[0]))
                    return
            detail = (
                f"Dry Run 完成，共 {repeat_count} 輪；未實際操作 ERP。"
                if dry_run else f"錄製流程已執行 {repeat_count} 輪。"
            )
            self.results.put(("success", detail, indices[-1]))
        except Exception as exc:
            self.logger.exception("重播失敗並已停止：%s", exc)
            self.results.put(("error", str(exc), indices[0]))

    def _stop_replay(self) -> None:
        """送出重播停止訊號。"""
        self.stop_event.set()
        self.logger.warning("收到錄製流程緊急停止要求。")

    def _poll(self) -> None:
        """在主執行緒檢查錄製器狀態及背景重播結果。"""
        if self.recorder.recording or self.recorder.error:
            try:
                self.recorder.check_status()
            except RuntimeError as exc:
                self.recorder.error = None
                self.recording = self.recorder.stop()
                self._refresh_steps()
                self._set_controls(recording=False, busy=False)
                self.status.set("錄製已因錯誤停止；請檢查已錄製步驟。")
                messagebox.showerror("錄製已停止", str(exc), parent=self.window)
        while True:
            try:
                result, detail, index = self.results.get_nowait()
            except queue.Empty:
                break
            if result == "progress":
                self.status.set(detail)
                continue
            self.busy = False
            self._set_controls(recording=False, busy=False)
            self.status.set(detail)
            if result == "success":
                self._refresh_steps(min(index + 1, self.steps.size() - 1))
                messagebox.showinfo("重播完成", detail, parent=self.window)
            elif result == "stopped":
                messagebox.showwarning("已停止", detail, parent=self.window)
            else:
                messagebox.showerror("重播失敗", detail, parent=self.window)
        self.window.after(200, self._poll)

    def _refresh_steps(self, select: int = 0) -> None:
        """更新步驟清單，僅顯示動作、座標、間隔及標記檔名。"""
        self.steps.delete(0, tk.END)
        if not self.recording:
            return
        for index, step in enumerate(self.recording["steps"]):
            self.steps.insert(tk.END, self._step_description(index, step))
        if self.steps.size() and 0 <= select < self.steps.size():
            self.steps.selection_set(select)
            self.steps.see(select)

    def _step_description(self, index: int, step: dict[str, Any]) -> str:
        """格式化供人工審核的單一步驟資訊。"""
        action = (
            f"點擊 ({step['x']}, {step['y']}) / {step['button']}"
            if step["action"] == "click" else f"導覽鍵 {step['key']}"
        )
        anchor = Path(step["anchor"]["path"]).name if "anchor" in step else "未設定"
        return f"第 {index + 1} 步：{action}，間隔 {step['delay']:.3f} 秒，標記：{anchor}"

    def _selected_index(self) -> int:
        """取得使用者選取的步驟索引。"""
        selected = self.steps.curselection()
        if not selected:
            raise ValueError("請先選取一個步驟。")
        return int(selected[0])

    def _require_recording(self) -> dict[str, Any]:
        """確認已有非空的錄製資料。"""
        if not self.recording or not self.recording.get("steps"):
            raise ValueError("目前沒有錄製步驟。")
        return self.recording

    def _set_controls(self, recording: bool, busy: bool) -> None:
        """依錄製或重播狀態切換操作按鈕。"""
        for button in self.edit_buttons:
            button.configure(state=tk.DISABLED if recording or busy else tk.NORMAL)
        self.stop_record_button.configure(state=tk.NORMAL if recording else tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL if busy else tk.DISABLED)
        self.dry_run_checkbox.configure(state=tk.DISABLED if busy else tk.NORMAL)
        self.repeat_checkbox.configure(state=tk.DISABLED if recording or busy else tk.NORMAL)
        self._update_repeat_controls()

    def _update_repeat_controls(self) -> None:
        """只在反覆執行已勾選且沒有其他工作時開放修改次數及間隔。"""
        enabled = self.repeat_enabled.get() and not self.busy and not self.recorder.recording
        self.repeat_entry.configure(state=tk.NORMAL if enabled else tk.DISABLED)
        self.interval_entry.configure(state=tk.NORMAL if enabled else tk.DISABLED)

    def close(self) -> bool:
        """停止錄製；重播未結束時先要求使用者停止。"""
        if self.busy:
            self.stop_event.set()
            messagebox.showwarning(
                "正在停止", "已要求停止重播；請等待目前步驟結束後再關閉。",
                parent=self.window,
            )
            return False
        if self.recorder.recording or self.recorder.error:
            self._stop_record()
        if self.recording and self.recording.get("steps") and not messagebox.askyesno(
            "關閉錄製視窗",
            "請確認已儲存需要保留的錄製結果。確定要關閉嗎？",
            parent=self.window,
        ):
            return False
        self.window.destroy()
        self.on_close()
        return True
