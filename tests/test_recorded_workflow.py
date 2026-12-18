"""測試錄製操作的隱私、畫面驗證及授權限制。"""

import copy
import logging
import queue
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw
from pynput import keyboard, mouse

from operation_recorder import OperationRecorder
from recorded_workflow import (
    RecordedWorkflow,
    assign_anchor,
    load_approvals,
    save_approval,
    step_fingerprint,
    validate_recording,
)
from recorder_ui import RecorderWindow


class RecordedWorkflowTests(unittest.TestCase):
    """驗證未授權、錯誤畫面及異常視窗不能實際操作。"""

    def setUp(self) -> None:
        """建立含本機 PNG 標記的測試流程。"""
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.anchor = Path(self.directory.name) / "button.png"
        image = Image.new("RGB", (30, 30), "white")
        ImageDraw.Draw(image).rectangle((4, 5, 20, 15), fill="red")
        image.save(self.anchor)
        self.recording = {
            "version": 1,
            "window": {
                "title": "Oracle Applications - test",
                "width": 800,
                "height": 600,
                "screen_width": 1920,
                "screen_height": 1080,
                "scale_percent": 100,
            },
            "steps": [
                {"action": "click", "x": 50, "y": 40, "button": "left", "delay": 0}
            ],
        }
        assign_anchor(self.recording, 0, self.anchor)
        self.window = SimpleNamespace(_hWnd=123, left=10, top=20)
        self.controller = Mock()
        self.controller.require_window.return_value = self.window
        self.engine = RecordedWorkflow(
            self.recording, self.controller, logging.getLogger("test.recorded")
        )
        self.fingerprint = step_fingerprint(self.recording, 0)
        self.stop_event = threading.Event()

    def _desktop_patches(self) -> list:
        """建立不接觸真實桌面的視窗與影像模擬。"""
        return [
            patch("recorded_workflow.window_metadata", return_value=self.recording["window"]),
            patch("recorded_workflow.window_is_foreground", return_value=True),
            patch("recorded_workflow.visible_window_region", return_value=(0, 0, 800, 600)),
            patch("recorded_workflow.point_belongs_to_window", return_value=True),
            patch("recorded_workflow.pyautogui.onScreen", return_value=True),
        ]

    def test_recording_rejects_text_and_extra_fields(self) -> None:
        """載入 JSON 不可夾帶文字輸入或其他未知欄位。"""
        for field in ("text", "password"):
            recording = copy.deepcopy(self.recording)
            recording["steps"][0][field] = "not-allowed"
            with self.assertRaises(ValueError):
                validate_recording(recording)

    def test_unapproved_action_is_blocked_before_desktop_access(self) -> None:
        """未知操作未獲額外授權時不可切換視窗或點擊。"""
        with patch("recorded_workflow.pyautogui.click") as click:
            with self.assertRaises(PermissionError):
                self.engine.run([0], False, set(), self.stop_event)
        self.controller.require_window.assert_not_called()
        click.assert_not_called()

    def test_dry_run_verifies_screen_without_clicking(self) -> None:
        """Dry Run 允許檢查未知操作，但絕不點擊。"""
        patches = self._desktop_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            return_value=SimpleNamespace(left=50, top=50, width=30, height=30),
        ), patch("recorded_workflow.pyautogui.click") as click:
            self.assertEqual(self.engine.run([0], True, set(), self.stop_event), "success")
        click.assert_not_called()

    def test_waits_until_erp_reaches_foreground(self) -> None:
        """ERP 未立即取得前景時，應短暫等待後再進行畫面比對。"""
        patches = self._desktop_patches()
        with patches[0], patch(
            "recorded_workflow.window_is_foreground", side_effect=[False, True, True]
        ), patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            return_value=SimpleNamespace(left=50, top=50, width=30, height=30),
        ), patch("recorded_workflow.pyautogui.click") as click:
            self.assertEqual(self.engine.run([0], True, set(), self.stop_event), "success")
        click.assert_not_called()

    def test_foreground_timeout_stops_before_screen_or_click(self) -> None:
        """限時內仍無法確認 ERP 在前景時，不得比對畫面或點擊。"""
        with patch(
            "recorded_workflow.window_metadata", return_value=self.recording["window"]
        ), patch("recorded_workflow.window_is_foreground", return_value=False), patch(
            "recorded_workflow.time.monotonic", side_effect=[100.0, 111.0]
        ), patch("recorded_workflow.pyautogui.locateOnScreen") as locate, patch(
            "recorded_workflow.pyautogui.click"
        ) as click:
            with self.assertRaisesRegex(RuntimeError, "前景"):
                self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        locate.assert_not_called()
        click.assert_not_called()

    def test_foreground_wait_honors_stop(self) -> None:
        """等待 ERP 前景時緊急停止應立即中止後續步驟。"""
        stop = Mock()
        stop.is_set.return_value = False
        stop.wait.side_effect = [False, True]
        with patch(
            "recorded_workflow.window_metadata", return_value=self.recording["window"]
        ), patch("recorded_workflow.window_is_foreground", return_value=False), patch(
            "recorded_workflow.pyautogui.locateOnScreen"
        ) as locate, patch("recorded_workflow.pyautogui.click") as click:
            self.assertEqual(self.engine.run([0], False, {self.fingerprint}, stop), "stopped")
        locate.assert_not_called()
        click.assert_not_called()

    def test_failed_automatic_activation_can_be_manually_resolved(self) -> None:
        """自動切換失敗時，人工切換成功後仍須完成畫面安全檢查。"""
        self.controller.activate_window.side_effect = RuntimeError("切換遭拒")
        patches = self._desktop_patches()
        with patches[0], patch(
            "recorded_workflow.window_is_foreground", side_effect=[False, True, True]
        ), patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            return_value=SimpleNamespace(left=50, top=50, width=30, height=30),
        ), patch("recorded_workflow.pyautogui.click") as click:
            with self.assertLogs("test.recorded", level="WARNING") as logs:
                self.assertEqual(self.engine.run([0], True, set(), self.stop_event), "success")
        self.assertIn("切換遭拒", "\n".join(logs.output))
        click.assert_not_called()

    def test_changed_window_during_foreground_wait_stops(self) -> None:
        """等待前景時 ERP 視窗被替換，不可繼續辨識或點擊。"""
        self.controller.require_window.side_effect = [
            self.window, SimpleNamespace(_hWnd=456, left=10, top=20)
        ]
        with patch(
            "recorded_workflow.window_metadata", return_value=self.recording["window"]
        ), patch("recorded_workflow.window_is_foreground", return_value=False), patch(
            "recorded_workflow.pyautogui.locateOnScreen"
        ) as locate, patch("recorded_workflow.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        locate.assert_not_called()
        click.assert_not_called()

    def test_approved_click_must_be_inside_matching_marker(self) -> None:
        """唯讀已核准時也只能點擊匹配標記內的錄製座標。"""
        patches = self._desktop_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            return_value=SimpleNamespace(left=50, top=50, width=30, height=30),
        ), patch("recorded_workflow.pyautogui.click") as click:
            self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        click.assert_called_once_with(60, 60, button="left")

    def test_anchor_mismatch_never_clicks(self) -> None:
        """畫面標記與錄製座標不一致時，即使有授權也不可點擊。"""
        patches = self._desktop_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            return_value=SimpleNamespace(left=100, top=100, width=30, height=30),
        ), patch("recorded_workflow.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        click.assert_not_called()

    def test_window_geometry_change_stops_before_screen_search(self) -> None:
        """視窗大小、解析度或縮放不一致時不可尋找或點擊。"""
        changed = dict(self.recording["window"], scale_percent=125)
        with patch("recorded_workflow.window_metadata", return_value=changed), patch(
            "recorded_workflow.pyautogui.locateOnScreen"
        ) as locate, patch("recorded_workflow.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        locate.assert_not_called()
        click.assert_not_called()

    def test_window_move_during_matching_prevents_click(self) -> None:
        """辨識畫面期間 ERP 移動時不可使用過期座標。"""
        def move_window(*args: object, **kwargs: object) -> SimpleNamespace:
            """模擬辨識途中視窗位置改變。"""
            self.window.left = 11
            return SimpleNamespace(left=50, top=50, width=30, height=30)

        patches = self._desktop_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen", side_effect=move_window
        ), patch("recorded_workflow.pyautogui.click") as click:
            with self.assertRaises(RuntimeError):
                self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        click.assert_not_called()

    def test_occluded_marker_prevents_keyboard_action(self) -> None:
        """畫面標記被其他視窗覆蓋時不可送出鍵盤操作。"""
        self.recording["steps"][0] = {
            "action": "key", "key": "enter", "delay": 0,
            "anchor": self.recording["steps"][0]["anchor"],
        }
        fingerprint = step_fingerprint(self.recording, 0)
        with patch("recorded_workflow.window_metadata", return_value=self.recording["window"]), patch(
            "recorded_workflow.window_is_foreground", return_value=True
        ), patch(
            "recorded_workflow.visible_window_region", return_value=(0, 0, 800, 600)
        ), patch(
            "recorded_workflow.point_belongs_to_window", return_value=False
        ), patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            return_value=SimpleNamespace(left=50, top=50, width=30, height=30),
        ), patch("recorded_workflow.pyautogui.press") as press:
            with self.assertRaises(RuntimeError):
                self.engine.run([0], False, {fingerprint}, self.stop_event)
        press.assert_not_called()

    def test_modified_anchor_invalidates_approval(self) -> None:
        """畫面標記內容變更後，舊有唯讀核准不可沿用。"""
        Image.new("RGB", (30, 30), "blue").save(self.anchor)
        with patch("recorded_workflow.pyautogui.click") as click:
            with self.assertRaises(ValueError):
                self.engine.run([0], False, {self.fingerprint}, self.stop_event)
        click.assert_not_called()

    def test_approval_is_independent_of_recorded_json(self) -> None:
        """白名單需存在獨立的本機檔案，不能由錄製資料宣稱唯讀。"""
        approvals = Path(self.directory.name) / "approvals.json"
        self.assertEqual(load_approvals(approvals), set())
        save_approval(approvals, self.fingerprint)
        self.assertEqual(load_approvals(approvals), {self.fingerprint})
        recording = copy.deepcopy(self.recording)
        recording["steps"][0]["readonly"] = True
        with self.assertRaises(ValueError):
            validate_recording(recording)

    def test_recording_is_saved_and_loaded_with_markers(self) -> None:
        """以錄製介面儲存並重新載入 JSON，保留步驟及畫面標記。"""
        path = Path(self.directory.name) / "recording.json"
        dialog = RecorderWindow.__new__(RecorderWindow)
        dialog.window = Mock()
        dialog.logger = Mock()
        dialog.status = Mock()
        dialog.recording = copy.deepcopy(self.recording)
        dialog._refresh_steps = Mock()
        with patch("recorder_ui.filedialog.asksaveasfilename", return_value=str(path)):
            dialog._save()
        dialog.recording = None
        with patch("recorder_ui.filedialog.askopenfilename", return_value=str(path)):
            dialog._load()
        self.assertEqual(dialog.recording, self.recording)

    def test_declining_extra_authorization_does_not_start_replay(self) -> None:
        """使用者拒絕額外授權時，未知步驟不能啟動重播。"""
        dialog = RecorderWindow.__new__(RecorderWindow)
        dialog.window = Mock()
        dialog.logger = Mock()
        dialog.status = Mock()
        dialog.recording = copy.deepcopy(self.recording)
        dialog.controller = self.controller
        dialog.recorder = Mock(recording=False)
        dialog.busy = False
        dialog.dry_run = Mock()
        dialog.dry_run.get.return_value = False
        dialog.approval_path = Path(self.directory.name) / "approvals.json"
        with patch("recorder_ui.messagebox.askyesno", return_value=False), patch(
            "recorder_ui.threading.Thread"
        ) as thread:
            dialog._begin_replay([0])
        thread.assert_not_called()
        self.controller.require_window.assert_not_called()

    def test_stop_before_replay_does_not_access_erp(self) -> None:
        """開始前已停止時不偵測視窗也不執行任何操作。"""
        self.stop_event.set()
        self.assertEqual(
            self.engine.run([0], False, {self.fingerprint}, self.stop_event),
            "stopped",
        )
        self.controller.require_window.assert_not_called()

    def test_repeat_revalidates_screen_before_next_round(self) -> None:
        """第一輪成功後，第二輪畫面不符時停止且不點擊。"""
        dialog = RecorderWindow.__new__(RecorderWindow)
        dialog.logger = Mock()
        dialog.results = queue.Queue()
        dialog.stop_event = Mock()
        dialog.stop_event.is_set.return_value = False
        dialog.stop_event.wait.return_value = False
        patches = self._desktop_patches()
        with patches[0], patches[1], patches[2], patches[3], patches[4], patch(
            "recorded_workflow.pyautogui.locateOnScreen",
            side_effect=[SimpleNamespace(left=50, top=50, width=30, height=30), None],
        ) as locate, patch("recorded_workflow.pyautogui.click") as click:
            dialog._run_replay(self.engine, [0], True, set(), 2, 3.0)
        self.assertEqual(locate.call_count, 2)
        self.assertEqual(list(dialog.results.queue)[-1][0], "error")
        click.assert_not_called()


class RepeatReplayTests(unittest.TestCase):
    """驗證反覆執行次數、錯誤停止及重播間隔。"""

    def setUp(self) -> None:
        """建立不操作桌面的錄製介面及可控重播引擎。"""
        self.dialog = RecorderWindow.__new__(RecorderWindow)
        self.dialog.logger = Mock()
        self.dialog.results = queue.Queue()
        self.dialog.stop_event = Mock()
        self.dialog.stop_event.is_set.return_value = False
        self.dialog.stop_event.wait.return_value = False
        self.engine = Mock()
        self.engine.run.return_value = "success"

    def test_runs_exact_count_with_configured_breaks(self) -> None:
        """每輪依序重播，僅在兩輪之間等待指定秒數。"""
        self.dialog._run_replay(self.engine, [0, 1], True, set(), 3, 1.5)
        self.assertEqual(self.engine.run.call_count, 3)
        self.assertEqual(self.dialog.stop_event.wait.call_count, 2)
        self.dialog.stop_event.wait.assert_called_with(1.5)
        events = list(self.dialog.results.queue)
        self.assertEqual([event[0] for event in events], [
            "progress", "progress", "progress", "success"
        ])

    def test_stop_during_interval_prevents_next_round(self) -> None:
        """在輪次間按停止時不開始下一輪。"""
        self.dialog.stop_event.wait.return_value = True
        self.dialog._run_replay(self.engine, [0], False, {"approved"}, 3, 5.0)
        self.assertEqual(self.engine.run.call_count, 1)
        self.assertEqual(list(self.dialog.results.queue)[-1][0], "stopped")

    def test_error_stops_subsequent_rounds(self) -> None:
        """畫面或授權檢查於第二輪失敗時，不繼續執行。"""
        self.engine.run.side_effect = ["success", RuntimeError("畫面不符")]
        self.dialog._run_replay(self.engine, [0], False, {"approved"}, 3, 5.0)
        self.assertEqual(self.engine.run.call_count, 2)
        self.assertEqual(list(self.dialog.results.queue)[-1][:2], ("error", "畫面不符"))

    def test_unchecked_option_runs_once(self) -> None:
        """未勾選反覆執行時維持原有單次重播行為。"""
        self.dialog.recording = {"steps": [{"action": "click"}]}
        self.dialog.repeat_enabled = Mock()
        self.dialog.repeat_enabled.get.return_value = False
        self.dialog._begin_replay = Mock()
        self.dialog._replay()
        self.dialog._begin_replay.assert_called_once_with([0], 1, 3.0)

    def test_invalid_repeat_count_does_not_start(self) -> None:
        """勾選後輸入非整數或超出範圍時不可開始重播。"""
        self.dialog.recording = {"steps": [{"action": "click"}]}
        self.dialog.window = Mock()
        self.dialog.repeat_enabled = Mock()
        self.dialog.repeat_enabled.get.return_value = True
        self.dialog.repeat_count = Mock()
        self.dialog._begin_replay = Mock()
        with patch("recorder_ui.messagebox.showerror") as showerror:
            for value in ("0", "1", "1001", "-2", "2.5", ""):
                self.dialog.repeat_count.get.return_value = value
                self.dialog._replay()
        self.assertEqual(showerror.call_count, 6)
        self.dialog._begin_replay.assert_not_called()

    def test_checked_option_passes_total_count(self) -> None:
        """勾選並設定三次時，整個流程總共應啟動三輪。"""
        self.dialog.recording = {"steps": [{"action": "click"}, {"action": "key"}]}
        self.dialog.repeat_enabled = Mock()
        self.dialog.repeat_enabled.get.return_value = True
        self.dialog.repeat_count = Mock()
        self.dialog.repeat_count.get.return_value = "3"
        self.dialog.repeat_interval = Mock()
        self.dialog.repeat_interval.get.return_value = "1.5"
        self.dialog._begin_replay = Mock()
        self.dialog._replay()
        self.dialog._begin_replay.assert_called_once_with([0, 1], 3, 1.5)

    def test_invalid_interval_does_not_start(self) -> None:
        """間隔無效、為負或超過系統上限時不開始重播。"""
        self.dialog.recording = {"steps": [{"action": "click"}]}
        self.dialog.window = Mock()
        self.dialog.repeat_enabled = Mock()
        self.dialog.repeat_enabled.get.return_value = True
        self.dialog.repeat_count = Mock()
        self.dialog.repeat_count.get.return_value = "2"
        self.dialog.repeat_interval = Mock()
        self.dialog._begin_replay = Mock()
        with patch("recorder_ui.messagebox.showerror") as showerror:
            for value in ("", "abc", "-1", "nan", "inf", "1e300"):
                self.dialog.repeat_interval.get.return_value = value
                self.dialog._replay()
        self.assertEqual(showerror.call_count, 6)
        self.dialog._begin_replay.assert_not_called()

    def test_zero_interval_is_allowed(self) -> None:
        """設定零秒可在每輪結束後立即開始下一輪。"""
        self.dialog.recording = {"steps": [{"action": "click"}]}
        self.dialog.repeat_enabled = Mock()
        self.dialog.repeat_enabled.get.return_value = True
        self.dialog.repeat_count = Mock()
        self.dialog.repeat_count.get.return_value = "2"
        self.dialog.repeat_interval = Mock()
        self.dialog.repeat_interval.get.return_value = "0"
        self.dialog._begin_replay = Mock()
        self.dialog._replay()
        self.dialog._begin_replay.assert_called_once_with([0], 2, 0.0)

    def test_single_step_ignores_repeat_option(self) -> None:
        """單步執行只執行選取步驟一次。"""
        self.dialog._selected_index = Mock(return_value=2)
        self.dialog._begin_replay = Mock()
        self.dialog._single_step()
        self.dialog._begin_replay.assert_called_once_with([2])


class OperationRecorderTests(unittest.TestCase):
    """驗證錄製器不儲存文字並只接受 ERP 前景中的事件。"""

    def setUp(self) -> None:
        """建立未啟動全域監聽器的錄製器。"""
        self.recorder = OperationRecorder(Mock(), logging.getLogger("test.recorder"))
        self.recorder.window = SimpleNamespace(left=10, top=20)
        self.recorder.metadata = {"expected": "metadata"}
        self.recorder.recording = True
        self.recorder.last_time = 100.0

    def test_raw_filter_drops_printable_and_injected_keys(self) -> None:
        """文字虛擬鍵在 pynput 轉換成字元之前即被過濾。"""
        self.assertFalse(self.recorder._filter_keyboard_event(
            0, SimpleNamespace(vkCode=ord("A"), flags=0)
        ))
        self.assertFalse(self.recorder._filter_keyboard_event(
            0, SimpleNamespace(vkCode=keyboard.Key.tab.value.vk, flags=0x10)
        ))
        with patch("operation_recorder.modifier_is_held", return_value=False), patch(
            "operation_recorder.window_is_foreground", return_value=True
        ):
            self.assertTrue(self.recorder._filter_keyboard_event(
                0, SimpleNamespace(vkCode=keyboard.Key.tab.value.vk, flags=0)
            ))

    def test_raw_filter_drops_navigation_outside_erp_foreground(self) -> None:
        """導覽鍵只在事件發生當時 ERP 是前景時才會進入監聽器。"""
        with patch("operation_recorder.modifier_is_held", return_value=False), patch(
            "operation_recorder.window_is_foreground", return_value=False
        ):
            self.assertFalse(self.recorder._filter_keyboard_event(
                0x0100, SimpleNamespace(vkCode=keyboard.Key.tab.value.vk, flags=0)
            ))

    def test_raw_filter_drops_mouse_moves_and_injected_clicks(self) -> None:
        """滑鼠移動及模擬點擊不進入錄製事件處理。"""
        data = SimpleNamespace(flags=0, pt=SimpleNamespace(x=40, y=50))
        self.assertFalse(self.recorder._filter_mouse_event(0x0200, data))
        data.flags = 1
        self.assertFalse(self.recorder._filter_mouse_event(0x0201, data))

    def test_raw_filter_drops_navigation_with_held_modifier(self) -> None:
        """錄製開始前已按住的修飾鍵也不可被誤錄成單獨導覽鍵。"""
        with patch("operation_recorder.modifier_is_held", return_value=True):
            self.assertFalse(self.recorder._filter_keyboard_event(
                0x0100, SimpleNamespace(vkCode=keyboard.Key.tab.value.vk, flags=0)
            ))

    def test_only_foreground_navigation_keys_are_recorded(self) -> None:
        """文字及組合鍵不會加入錄製資料，只保存可用導覽鍵。"""
        with patch("operation_recorder.window_is_foreground", return_value=True), patch(
            "operation_recorder.window_metadata", return_value=self.recorder.metadata
        ), patch("operation_recorder.time.monotonic", return_value=102.5):
            self.recorder._on_press(keyboard.KeyCode.from_char("a"))
            self.recorder._filter_keyboard_event(
                0x0100, SimpleNamespace(vkCode=keyboard.Key.ctrl.value.vk, flags=0)
            )
            self.recorder._on_press(keyboard.Key.tab)
            self.recorder._filter_keyboard_event(
                0x0101, SimpleNamespace(vkCode=keyboard.Key.ctrl.value.vk, flags=0)
            )
            self.recorder._on_press(keyboard.Key.tab)
        self.assertEqual(self.recorder.steps, [
            {"action": "key", "key": "tab", "delay": 2.5}
        ])

    def test_click_outside_foreground_window_is_not_recorded(self) -> None:
        """其他前景程式的滑鼠操作不能寫入錄製流程。"""
        with patch("operation_recorder.window_is_foreground", return_value=False):
            self.recorder._on_click(40, 50, mouse.Button.left, True)
        self.assertEqual(self.recorder.steps, [])

    def test_records_relative_click_and_interval(self) -> None:
        """只儲存 ERP 相對座標與前一步的時間間隔。"""
        with patch("operation_recorder.window_is_foreground", return_value=True), patch(
            "operation_recorder.modifier_is_held", return_value=False
        ), patch("operation_recorder.visible_window_region", return_value=(0, 0, 800, 600)), patch(
            "operation_recorder.point_belongs_to_window", return_value=True
        ), patch(
            "operation_recorder.window_metadata", return_value=self.recorder.metadata
        ), patch("operation_recorder.time.monotonic", return_value=101.2):
            self.recorder._on_click(40, 50, mouse.Button.left, True)
            self.recorder._on_click(40, 50, mouse.Button.left, False)
        self.assertEqual(self.recorder.steps, [
            {"action": "click", "x": 30, "y": 30, "button": "left", "delay": 1.2}
        ])

    def test_drag_stops_instead_of_recording_a_click(self) -> None:
        """拖曳不可被誤錄為可重播的單擊。"""
        with patch("operation_recorder.window_is_foreground", return_value=True), patch(
            "operation_recorder.modifier_is_held", return_value=False
        ), patch("operation_recorder.visible_window_region", return_value=(0, 0, 800, 600)), patch(
            "operation_recorder.point_belongs_to_window", return_value=True
        ), patch("operation_recorder.window_metadata", return_value=self.recorder.metadata):
            self.recorder._on_click(40, 50, mouse.Button.left, True)
            with self.assertLogs("test.recorder", level="ERROR"):
                self.recorder._on_click(80, 90, mouse.Button.left, False)
        self.assertEqual(self.recorder.steps, [])
        self.assertFalse(self.recorder.recording)
        self.assertIsNotNone(self.recorder.error)


if __name__ == "__main__":
    unittest.main()
