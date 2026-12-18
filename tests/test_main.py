"""測試 GUI 流程結果的成功及停止狀態。"""

import unittest
from unittest.mock import Mock, patch

from main import ERPAutomationApp


class WorkflowResultTests(unittest.TestCase):
    """驗證背景流程結果正確送至介面。"""

    def test_success_is_reported_as_success(self) -> None:
        """成功訊息應顯示為成功，而不是失敗。"""
        app = ERPAutomationApp.__new__(ERPAutomationApp)
        app.root = Mock()
        app.stop_event = Mock()
        app.logger = Mock()
        workflow = Mock()
        workflow.run.return_value = "Dry Run 完成"

        app._run_workflow(workflow, Mock(), True)

        app.root.after.assert_called_once_with(
            0, app._finish_workflow, "success", "Dry Run 完成"
        )

    def test_stopped_is_reported_as_stopped(self) -> None:
        """等待步驟收到停止訊號時不應顯示成功。"""
        app = ERPAutomationApp.__new__(ERPAutomationApp)
        app.root = Mock()
        app.stop_event = Mock()
        app.logger = Mock()
        workflow = Mock()
        workflow.run.return_value = "stopped"

        app._run_workflow(workflow, Mock(), True)

        app.root.after.assert_called_once_with(
            0, app._finish_workflow, "stopped", "stopped"
        )


if __name__ == "__main__":
    unittest.main()
