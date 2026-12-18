"""Oracle EBS Java Forms 桌面自動化 MVP 的圖形介面。"""

from __future__ import annotations

import json
import logging
import queue
import threading
import tkinter as tk
from logging.handlers import RotatingFileHandler
from pathlib import Path
from tkinter import filedialog, messagebox, ttk
from typing import Any

import pyautogui

from erp_controller import ERPController
from recorder_ui import RecorderWindow
from workflow_engine import WorkflowEngine, WorkflowStopped


APP_DIR = Path(__file__).resolve().parent
DEFAULT_CONFIG = APP_DIR / "config.json"


class QueueLogHandler(logging.Handler):
    """將執行紀錄安全地送到 Tkinter 主執行緒顯示。"""

    def __init__(self, log_queue: queue.Queue[str]) -> None:
        """建立 GUI 日誌佇列處理器。"""
        super().__init__()
        self.log_queue = log_queue

    def emit(self, record: logging.LogRecord) -> None:
        """把格式化後的日誌訊息放入佇列。"""
        self.log_queue.put(self.format(record))


def configure_logging(log_queue: queue.Queue[str]) -> None:
    """設定輪替檔案日誌及 GUI 日誌。"""
    log_dir = APP_DIR / "logs"
    log_dir.mkdir(exist_ok=True)
    formatter = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root_logger = logging.getLogger()
    root_logger.setLevel(logging.INFO)

    file_handler = RotatingFileHandler(
        log_dir / "erp_automation.log",
        maxBytes=1_000_000,
        backupCount=3,
        encoding="utf-8",
    )
    file_handler.setFormatter(formatter)
    gui_handler = QueueLogHandler(log_queue)
    gui_handler.setFormatter(formatter)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(gui_handler)


class ERPAutomationApp:
    """提供視窗偵測、Dry Run 與 Refresh MVP 操作介面。"""

    def __init__(self, root: tk.Tk) -> None:
        """初始化介面、工作佇列與緊急停止事件。"""
        self.root = root
        self.root.title("Oracle EBS Java Forms 自動化 MVP")
        self.root.geometry("760x560")
        self.root.minsize(640, 440)
        self.log_queue: queue.Queue[str] = queue.Queue()
        configure_logging(self.log_queue)

        self.config_path = tk.StringVar(value=str(DEFAULT_CONFIG))
        self.dry_run = tk.BooleanVar(value=True)
        self.window_status = tk.StringVar(value="尚未偵測 ERP 視窗")
        self.mouse_status = tk.StringVar(value="滑鼠座標：—")
        self.stop_event = threading.Event()
        self.running = False
        self.recorder_window: RecorderWindow | None = None
        self.logger = logging.getLogger(__name__)

        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self._close_app)
        self.root.after(150, self._drain_log_queue)
        self.root.after(200, self._update_mouse_position)
        pyautogui.FAILSAFE = True
        pyautogui.PAUSE = 0.15

    def _build_ui(self) -> None:
        """建立操作流程、ERP 狀態與執行紀錄元件。"""
        container = ttk.Frame(self.root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        ttk.Label(container, text="操作流程 JSON：").grid(
            row=0, column=0, sticky=tk.W, pady=(0, 8)
        )
        ttk.Entry(container, textvariable=self.config_path).grid(
            row=0, column=1, sticky=tk.EW, pady=(0, 8)
        )
        ttk.Button(container, text="選擇…", command=self._choose_config).grid(
            row=0, column=2, padx=(8, 0), pady=(0, 8)
        )

        controls = ttk.Frame(container)
        controls.grid(row=1, column=0, columnspan=3, sticky=tk.W, pady=4)
        self.detect_button = ttk.Button(
            controls, text="偵測 ERP 視窗", command=self._detect_window
        )
        self.detect_button.pack(side=tk.LEFT, padx=(0, 8))
        self.start_button = ttk.Button(
            controls, text="開始執行", command=self._start_workflow
        )
        self.start_button.pack(side=tk.LEFT, padx=(0, 8))
        self.stop_button = ttk.Button(
            controls, text="緊急停止", command=self._request_stop, state=tk.DISABLED
        )
        self.stop_button.pack(side=tk.LEFT, padx=(0, 12))
        self.recorder_button = ttk.Button(
            controls, text="操作錄製與重播", command=self._open_recorder
        )
        self.recorder_button.pack(side=tk.LEFT, padx=(0, 8))
        self.dry_run_checkbox = ttk.Checkbutton(
            controls,
            text="Dry Run（預設開啟；不點擊 ERP）",
            variable=self.dry_run,
        )
        self.dry_run_checkbox.pack(side=tk.LEFT)

        ttk.Label(container, textvariable=self.window_status, wraplength=700).grid(
            row=2, column=0, columnspan=3, sticky=tk.W, pady=(8, 3)
        )
        ttk.Label(container, textvariable=self.mouse_status).grid(
            row=3, column=0, columnspan=3, sticky=tk.W, pady=(0, 8)
        )

        ttk.Label(container, text="執行紀錄：").grid(
            row=4, column=0, columnspan=3, sticky=tk.W
        )
        self.log_text = tk.Text(container, height=20, wrap=tk.WORD, state=tk.DISABLED)
        self.log_text.grid(row=5, column=0, columnspan=3, sticky=tk.NSEW)
        scrollbar = ttk.Scrollbar(
            container, orient=tk.VERTICAL, command=self.log_text.yview
        )
        scrollbar.grid(row=5, column=3, sticky=tk.NS)
        self.log_text.configure(yscrollcommand=scrollbar.set)
        container.columnconfigure(1, weight=1)
        container.rowconfigure(5, weight=1)

    def _choose_config(self) -> None:
        """選擇包含 MVP 步驟的 JSON 設定檔。"""
        selected = filedialog.askopenfilename(
            title="選擇操作流程 JSON",
            initialdir=str(APP_DIR),
            filetypes=[("JSON 檔案", "*.json"), ("所有檔案", "*.*")],
        )
        if selected:
            self.config_path.set(selected)

    def _detect_window(self) -> None:
        """偵測並顯示 Oracle EBS 視窗資訊。"""
        try:
            settings = self._load_settings()
            controller = ERPController(settings["window_title_keywords"])
            window = controller.find_window()
            if window is None:
                self.window_status.set("找不到符合條件的 Oracle ERP 視窗。")
                self.logger.error("視窗偵測失敗：找不到 Oracle ERP 視窗。")
                messagebox.showerror(
                    "找不到 ERP 視窗",
                    "請先登入 Oracle EBS Java Forms，並確認視窗標題關鍵字設定。",
                )
                return

            info = controller.describe_window(window)
            self.window_status.set(
                f"ERP 視窗：{info['title']} | 位置：({info['left']}, {info['top']}) "
                f"| 大小：{info['width']} × {info['height']}"
            )
            self.logger.info("已偵測 ERP 視窗：%s", info["title"])
            if messagebox.askyesno("ERP 視窗已找到", "要將 ERP 視窗切換至前景嗎？"):
                controller.activate_window(window)
                self.logger.info("已將 ERP 視窗切換至前景。")
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            self.logger.exception("無法偵測 ERP 視窗：%s", exc)
            messagebox.showerror("設定錯誤", str(exc))
        except Exception as exc:
            self.logger.exception("ERP 視窗偵測發生錯誤：%s", exc)
            messagebox.showerror("偵測失敗", str(exc))

    def _start_workflow(self) -> None:
        """驗證設定後，以背景執行緒開始單一 MVP 流程。"""
        if self.running:
            return
        try:
            settings = self._load_settings()
            controller = ERPController(settings["window_title_keywords"])
            if controller.find_window() is None:
                raise RuntimeError("找不到 Oracle ERP 視窗；已取消操作。")
            workflow = WorkflowEngine(settings, self.logger)
            workflow.validate_steps()
        except (OSError, ValueError, KeyError, json.JSONDecodeError, RuntimeError) as exc:
            self.logger.error("流程未啟動：%s", exc)
            messagebox.showerror("無法開始", str(exc))
            return

        workflow_dir = Path(self.config_path.get()).expanduser().resolve().parent
        is_dry_run = self.dry_run.get()
        self.stop_event.clear()
        self.running = True
        self.start_button.configure(state=tk.DISABLED)
        self.detect_button.configure(state=tk.DISABLED)
        self.recorder_button.configure(state=tk.DISABLED)
        self.dry_run_checkbox.configure(state=tk.DISABLED)
        self.stop_button.configure(state=tk.NORMAL)
        threading.Thread(
            target=self._run_workflow,
            args=(workflow, workflow_dir, is_dry_run),
            daemon=True,
        ).start()

    def _run_workflow(
        self, workflow: WorkflowEngine, workflow_dir: Path, is_dry_run: bool
    ) -> None:
        """執行流程並將最終結果交由 GUI 主執行緒顯示。"""
        result = "失敗"
        detail = ""
        try:
            detail = workflow.run(
                workflow_dir,
                dry_run=is_dry_run,
                stop_event=self.stop_event,
            )
            result = "stopped" if detail == "stopped" else "success"
        except WorkflowStopped as exc:
            result = "stopped"
            detail = str(exc)
            self.logger.warning("流程已停止：%s", exc)
        except Exception as exc:
            self.logger.exception("流程失敗並已停止：%s", exc)
            detail = str(exc)
        finally:
            self.root.after(0, self._finish_workflow, result, detail)

    def _finish_workflow(self, result: str, detail: str) -> None:
        """恢復介面並顯示流程成功、停止或失敗狀態。"""
        self.running = False
        self.start_button.configure(state=tk.NORMAL)
        self.detect_button.configure(state=tk.NORMAL)
        self.recorder_button.configure(state=tk.NORMAL)
        self.dry_run_checkbox.configure(state=tk.NORMAL)
        self.stop_button.configure(state=tk.DISABLED)
        if result == "success":
            messagebox.showinfo("執行完成", detail)
        elif result == "stopped":
            messagebox.showwarning("已停止", detail)
        else:
            messagebox.showerror("執行失敗", detail)

    def _request_stop(self) -> None:
        """送出緊急停止訊號，讓流程在目前步驟結束後停止。"""
        self.stop_event.set()
        self.logger.warning("收到緊急停止要求。")

    def _open_recorder(self) -> None:
        """開啟獨立的錄製介面，避免與原有流程同時執行。"""
        if self.running or self.recorder_window is not None:
            return
        try:
            settings = self._load_settings()
            self.recorder_window = RecorderWindow(
                self.root,
                settings["window_title_keywords"],
                APP_DIR / "read_only_allowlist.json",
                self.dry_run,
                self._recorder_closed,
            )
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
            self.logger.error("無法開啟錄製介面：%s", exc)
            messagebox.showerror("無法開啟錄製介面", str(exc))
            return
        self.start_button.configure(state=tk.DISABLED)
        self.detect_button.configure(state=tk.DISABLED)
        self.recorder_button.configure(state=tk.DISABLED)
        self.dry_run_checkbox.configure(state=tk.DISABLED)

    def _recorder_closed(self) -> None:
        """錄製視窗關閉後重新啟用原本的操作介面。"""
        self.recorder_window = None
        self.start_button.configure(state=tk.NORMAL)
        self.detect_button.configure(state=tk.NORMAL)
        self.recorder_button.configure(state=tk.NORMAL)
        self.dry_run_checkbox.configure(state=tk.NORMAL)

    def _close_app(self) -> None:
        """在關閉應用程式前停止錄製或等待流程停止。"""
        if self.running:
            self._request_stop()
            messagebox.showwarning("正在停止", "請等待流程停止後再關閉程式。")
            return
        if self.recorder_window is not None and not self.recorder_window.close():
            return
        self.root.destroy()

    def _load_settings(self) -> dict[str, Any]:
        """讀取並檢查 JSON 設定檔的基本欄位。"""
        path = Path(self.config_path.get()).expanduser().resolve()
        with path.open("r", encoding="utf-8") as config_file:
            settings = json.load(config_file)
        if not isinstance(settings, dict):
            raise ValueError("JSON 最上層必須是物件。")
        keywords = settings.get("window_title_keywords")
        if not isinstance(keywords, list) or not keywords or not all(
            isinstance(item, str) and item.strip() for item in keywords
        ):
            raise ValueError("window_title_keywords 必須是非空字串陣列。")
        if not isinstance(settings.get("steps"), list):
            raise ValueError("steps 必須是 JSON 陣列。")
        return settings

    def _drain_log_queue(self) -> None:
        """定期將背景日誌訊息安全地寫入文字區。"""
        while True:
            try:
                line = self.log_queue.get_nowait()
            except queue.Empty:
                break
            self.log_text.configure(state=tk.NORMAL)
            self.log_text.insert(tk.END, line + "\n")
            self.log_text.see(tk.END)
            self.log_text.configure(state=tk.DISABLED)
        self.root.after(150, self._drain_log_queue)

    def _update_mouse_position(self) -> None:
        """顯示滑鼠目前螢幕座標，供使用者確認相對位置。"""
        try:
            x, y = pyautogui.position()
            self.mouse_status.set(f"滑鼠座標：({x}, {y})")
        except Exception as exc:
            self.logger.warning("無法讀取滑鼠座標：%s", exc)
        self.root.after(200, self._update_mouse_position)


def main() -> None:
    """啟動 Oracle EBS 自動化圖形介面。"""
    root = tk.Tk()
    ERPAutomationApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()
