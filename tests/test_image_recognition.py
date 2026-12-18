"""測試 ERP 視窗搜尋區域與圖片範本的邊界。"""

import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from PIL import Image, ImageDraw

from image_recognition import ImageRecognition


class ImageRecognitionTests(unittest.TestCase):
    """驗證搜尋區域不超出主螢幕。"""

    def setUp(self) -> None:
        """建立暫存圖片及含有明顯圖案的按鈕範本。"""
        self.temporary_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary_dir.cleanup)
        self.image_path = Path(self.temporary_dir.name) / "refresh.png"
        image = Image.new("RGB", (60, 30), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((4, 4, 25, 16), fill="red")
        draw.ellipse((35, 8, 55, 25), fill="blue")
        image.save(self.image_path)
        self.screen = Image.new("RGB", (800, 600), "gray")
        self.screen.paste(image, (40, 60))

    def test_maximized_window_with_negative_origin_finds_button(self) -> None:
        """模擬最大化視窗的負座標，驗證真實 OpenCV 搜尋。"""
        window = SimpleNamespace(left=-12, top=-12, width=824, height=624)
        with patch("pyautogui.size", return_value=(800, 600)), patch(
            "pyscreeze.screenshot", return_value=self.screen
        ):
            center = ImageRecognition().find_center(
                self.image_path, window, 0.9999, 0, threading.Event()
            )
        self.assertEqual(center, (70, 75))

    def test_window_outside_primary_screen_is_rejected(self) -> None:
        """完全位於主螢幕外的視窗不可執行圖片搜尋。"""
        window = SimpleNamespace(left=810, top=0, width=200, height=200)
        with patch("pyautogui.size", return_value=(800, 600)), patch(
            "image_recognition.pyautogui.locateCenterOnScreen"
        ) as locate:
            with self.assertRaisesRegex(ValueError, "主螢幕"):
                ImageRecognition().find_center(
                    self.image_path, window, 0.9, 0, threading.Event()
                )
        locate.assert_not_called()

    def test_template_larger_than_visible_region_is_rejected(self) -> None:
        """範本大於可見區域時回報尺寸錯誤，不能嘗試點擊。"""
        window = SimpleNamespace(left=790, top=0, width=100, height=100)
        with patch("pyautogui.size", return_value=(800, 600)), patch(
            "image_recognition.pyautogui.locateCenterOnScreen"
        ) as locate:
            with self.assertRaisesRegex(ValueError, "範本"):
                ImageRecognition().find_center(
                    self.image_path, window, 0.9, 0, threading.Event()
                )
        locate.assert_not_called()


if __name__ == "__main__":
    unittest.main()
