"""Visibility choices and explicit confirmation for one GitHub repository."""

from PyQt5.QtCore import Qt
from PyQt5.QtWidgets import QComboBox, QDialog, QDialogButtonBox, QVBoxLayout

from commit_graph import label

VISIBILITY_NAMES = {"public": "公开", "private": "私有", "internal": "内部"}


def visibility_of(repo):
    value = repo.get("visibility")
    if value in VISIBILITY_NAMES:
        return value
    return "private" if repo.get("private") else "public"


def visibility_block_reason(repo):
    if repo.get("fork"):
        return "Fork 仓库不能单独切换可见性。"
    if (repo.get("permissions") or {}).get("admin") is False:
        return "当前账号没有这个仓库的管理权限。"
    if visibility_of(repo) == "internal":
        return "内部仓库请在 GitHub 的仓库设置中调整可见性。"
    return ""


def visibility_error_hint(error):
    text = str(error or "GitHub 返回的可见性与目标不一致")
    if "HTTP 403" in text:
        return (text + "\n请检查 Token 是否包含此仓库，并具有 Administration: Read and write 权限；"
                "组织策略也可能限制可见性修改。")
    if "HTTP 422" in text:
        return text + "\n请检查组织的可见性策略，或仓库是否为无法单独修改可见性的 Fork。"
    if "HTTP 404" in text:
        return text + "\n仓库可能已移动，或当前 Token 无权访问。请刷新仓库列表核对。"
    return text


class VisibilityDialog(QDialog):
    """The dialog is the confirmation step; opening it never performs a write."""

    def __init__(self, parent, repo):
        super().__init__(parent)
        self.initial = visibility_of(repo)
        self.setWindowTitle("切换仓库可见性")
        self.setMinimumWidth(520)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 24, 24, 24)
        layout.setSpacing(16)
        layout.addWidget(label("切换公开 / 私有", "emptyTitle"))
        self.repo_label = label(repo["full_name"], "detailTitle", True)
        self.repo_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        layout.addWidget(self.repo_label)
        layout.addWidget(label("当前可见性：" + VISIBILITY_NAMES[self.initial], "muted"))
        self.combo = QComboBox()
        self.combo.addItem("公开（Public）", "public")
        self.combo.addItem("私有（Private）", "private")
        self.combo.setCurrentIndex(max(0, self.combo.findData(self.initial)))
        layout.addWidget(self.combo)
        self.explanation = label("", None, True)
        self.explanation.setMinimumHeight(108)
        layout.addWidget(self.explanation)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel | QDialogButtonBox.Ok)
        self.apply_button = buttons.button(QDialogButtonBox.Ok)
        self.apply_button.setObjectName("primary")
        self.apply_button.setAutoDefault(False)
        cancel = buttons.button(QDialogButtonBox.Cancel)
        cancel.setText("取消")
        cancel.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.combo.currentIndexChanged.connect(self._changed)
        self._changed()

    def target_visibility(self):
        return self.combo.currentData()

    def _changed(self):
        target = self.target_visibility()
        changed = target != self.initial
        self.apply_button.setEnabled(changed)
        self.apply_button.setText("确认切换为" + VISIBILITY_NAMES[target] if changed else "当前已为" + VISIBILITY_NAMES[target])
        if not changed:
            self.explanation.setText("选择另一种可见性后，确认按钮将显示目标状态。")
        elif target == "public":
            self.explanation.setText("公开后，任何人都能查看仓库代码、提交历史和 Actions 日志，并 Fork 此仓库。\n\n"
                                     "切换会清除 Stars 和 Watchers；已有的推送规则集会被禁用。")
        else:
            self.explanation.setText("私有后，仅有权限的人可以查看此仓库；现有公开 Fork 仍保持公开。\n\n"
                                     "切换会清除 Stars 和 Watchers；GitHub Free 下的 Pages 站点会被取消发布。")

    def accept(self):
        if self.target_visibility() != self.initial:
            super().accept()
