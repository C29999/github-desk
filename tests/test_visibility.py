import unittest
from unittest.mock import Mock, patch

from PyQt5.QtCore import Qt
from PyQt5.QtTest import QTest
from PyQt5.QtWidgets import QDialog

from test_manager_ui import APP, repo
from github_manager import MainWindow, RepoDialog
from repo_visibility import VisibilityDialog, visibility_of


def managed(name="project", private=False):
    return dict(repo(name), private=private, visibility="private" if private else "public",
                permissions={"admin": True}, fork=False)


class VisibilityDialogTests(unittest.TestCase):
    def test_explicit_target_required_for_confirmation(self):
        dialog = VisibilityDialog(None, managed())
        try:
            self.assertFalse(dialog.apply_button.isEnabled())
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.Rejected)
            dialog.combo.setCurrentIndex(1)
            self.assertEqual(dialog.target_visibility(), "private")
            self.assertTrue(dialog.apply_button.isEnabled())
            self.assertIn("确认切换为私有", dialog.apply_button.text())
            self.assertIn("owner/project", dialog.repo_label.text())
            dialog.accept()
            self.assertEqual(dialog.result(), QDialog.Accepted)
        finally:
            dialog.deleteLater()
            APP.processEvents()

    def test_private_to_public_names_exposure(self):
        dialog = VisibilityDialog(None, managed(private=True))
        try:
            self.assertFalse(dialog.apply_button.isEnabled())
            dialog.combo.setCurrentIndex(0)
            self.assertEqual(dialog.target_visibility(), "public")
            self.assertIn("任何人", dialog.explanation.text())
            self.assertIn("提交历史", dialog.explanation.text())
        finally:
            dialog.deleteLater()
            APP.processEvents()

    def test_edit_description_does_not_send_visibility(self):
        dialog = RepoDialog(repo=managed())
        dialog.desc_edit.setPlainText("New description")
        self.assertEqual(dialog.get_data(), {"description": "New description"})
        dialog.deleteLater()
        APP.processEvents()


class VisibilityFlowTests(unittest.TestCase):
    def setUp(self):
        self.window = MainWindow(auto_connect=False)
        self.window.run_job = Mock(return_value=Mock())
        self.window.api = Mock()
        self.window.repos = [managed("one"), managed("two", True)]
        self.window.fill_list()
        self.warning = patch("github_manager.QMessageBox.warning").start()
        self.information = patch("github_manager.QMessageBox.information").start()
        self.dialog_type = patch("github_manager.VisibilityDialog").start()
        self.dialog = self.dialog_type.return_value
        self.dialog.exec_.return_value = QDialog.Accepted
        self.dialog.target_visibility.return_value = "private"

    def tearDown(self):
        patch.stopall()
        self.window.close()
        self.window.deleteLater()
        APP.processEvents()

    def respond(self, data, error=None):
        callback = self.window.api.call_args.kwargs["callback"]
        callback(data, error)

    def start_write(self):
        self.window.change_visibility()
        self.assertEqual(self.window.api.call_args.args[0], "GET")
        self.respond(managed("one"))
        self.assertEqual(self.window.api.call_args.args[0], "PATCH")
        self.assertEqual(self.window.api.call_args.kwargs["json_data"], {"private": True})

    def test_public_to_private_confirm_readback_and_update(self):
        self.start_write()
        self.assertFalse(self.window.current_repo()["private"])
        self.respond(managed("one", True))
        self.assertEqual(self.window.api.call_args.args[0], "GET")
        self.respond(managed("one", True))
        self.assertTrue(self.window.current_repo()["private"])
        self.assertEqual(self.window.visibility_button.text(), "可见性：私有")
        self.assertEqual(self.window.chips[0].text(), "私有仓库")
        self.assertIn("可见性: 私有", self.window.detail_text.toPlainText())
        self.assertTrue(self.window.repo_list.currentItem().data(Qt.UserRole)["private"])
        self.assertEqual([c.args[0] for c in self.window.api.call_args_list], ["GET", "PATCH", "GET"])

    def test_private_to_public(self):
        self.window.repo_list.setCurrentRow(1)
        self.dialog.target_visibility.return_value = "public"
        self.window.change_visibility()
        self.respond(managed("two", True))
        self.assertEqual(self.window.api.call_args.kwargs["json_data"], {"private": False})
        self.respond(managed("two", False))
        self.respond(managed("two", False))
        self.assertFalse(self.window.current_repo()["private"])
        self.assertIn("公开", self.window.visibility_button.text())

    def test_cancel_never_writes(self):
        self.dialog.exec_.return_value = QDialog.Rejected
        self.window.change_visibility()
        self.respond(managed("one"))
        self.assertEqual(self.window.api.call_count, 1)
        self.assertTrue(self.window.visibility_button.isEnabled())

    def test_same_visibility_never_writes(self):
        self.dialog.target_visibility.return_value = "public"
        self.window.change_visibility()
        self.respond(managed("one"))
        self.assertEqual(self.window.api.call_count, 1)

    def test_preflight_uses_fresh_state(self):
        self.window.change_visibility()
        self.respond(managed("one", True))
        self.assertEqual(self.dialog_type.call_args.args[1]["private"], True)
        self.assertEqual(self.window.api.call_count, 1)  # desired state already reached
        self.assertTrue(self.window.current_repo()["private"])

    def test_double_click_does_not_duplicate_request(self):
        self.window.change_visibility()
        self.window.change_visibility()
        self.assertEqual(self.window.api.call_count, 1)
        self.assertFalse(self.window.visibility_button.isEnabled())

    def test_switch_repo_during_preflight_drops_dialog(self):
        self.window.change_visibility()
        callback = self.window.api.call_args.kwargs["callback"]
        self.window.repo_list.setCurrentRow(1)
        callback(managed("one"), None)
        self.dialog_type.assert_not_called()
        self.assertEqual(self.window.api.call_count, 1)
        self.assertEqual(self.window.current_repo()["name"], "two")

    def test_switch_repo_during_write_updates_original_only(self):
        self.start_write()
        self.window.repo_list.setCurrentRow(1)
        self.respond(managed("one", True))
        self.respond(managed("one", True))
        self.assertEqual(self.window.current_repo()["name"], "two")
        self.assertTrue(self.window.repos[0]["private"])

    def test_forbidden_error_preserves_public_state_and_explains_permission(self):
        self.start_write()
        self.respond(None, "HTTP 403: Resource not accessible by personal access token")
        self.respond(managed("one"))
        self.assertFalse(self.window.current_repo()["private"])
        self.assertTrue(self.window.visibility_button.isEnabled())
        self.assertIn("Administration: Read and write", self.warning.call_args.args[2])

    def test_timeout_reconciles_without_replaying_write(self):
        self.start_write()
        self.respond(None, "Timed out")
        self.respond(managed("one", True))
        self.assertTrue(self.window.current_repo()["private"])
        self.assertEqual(sum(c.args[0] == "PATCH" for c in self.window.api.call_args_list), 1)
        self.warning.assert_not_called()

    def test_unknown_result_requires_refresh_before_another_write(self):
        self.start_write()
        stale_list_generation = self.window._repos_generation
        self.respond(None, "Timed out")
        self.respond(None, "Network unavailable")
        self.assertIn("one", self.window._visibility_uncertain)
        self.assertFalse(self.window.visibility_button.isEnabled())
        self.assertFalse(self.window.current_repo()["private"])
        self.window.change_visibility()
        self.assertEqual(self.window.api.call_count, 3)
        self.window._on_repos(stale_list_generation, [managed("one", False)], None)
        self.assertFalse(self.window.visibility_button.isEnabled())
        self.window._on_repos(self.window._repos_generation, [managed("one", True)], None)
        self.assertTrue(self.window.visibility_button.isEnabled())
        self.assertTrue(self.window.current_repo()["private"])

    def test_successful_write_response_survives_failed_readback(self):
        self.start_write()
        self.respond(managed("one", True))
        self.respond(None, "Network unavailable")
        self.assertTrue(self.window.current_repo()["private"])
        self.warning.assert_not_called()

    def test_old_list_response_cannot_revert_verified_state(self):
        self.start_write()
        old_generation = self.window._repos_generation
        self.respond(managed("one", True))
        self.respond(managed("one", True))
        self.window._on_repos(old_generation, [managed("one", False)], None)
        self.assertTrue(self.window.current_repo()["private"])

    def test_preflight_identity_mismatch_never_writes(self):
        self.window.change_visibility()
        self.respond(managed("unrelated"))
        self.dialog_type.assert_not_called()
        self.assertEqual(self.window.api.call_count, 1)
        self.assertFalse(self.window.current_repo()["private"])

    def test_non_admin_and_fork_have_disabled_controls(self):
        for changes in ({"permissions": {"admin": False}}, {"fork": True}):
            self.window.repos = [dict(managed(), **changes)]
            self.window.fill_list()
            self.assertFalse(self.window.visibility_button.isEnabled())
            self.assertFalse(self.window.visibility_action.isEnabled())


if __name__ == "__main__":
    unittest.main()
