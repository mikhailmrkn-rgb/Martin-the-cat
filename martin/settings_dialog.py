"""The Settings window."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QSlider, QSpinBox, QVBoxLayout)

from . import winapi
from .config import DEFAULT_DISTRACTIONS


class SettingsDialog(QDialog):
    def __init__(self, config, icon_path=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Martin the Cat - Settings")
        if icon_path:
            self.setWindowIcon(QIcon(icon_path))
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(440)

        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setLabelAlignment(Qt.AlignRight)
        lay.addLayout(form)

        self.name = QLineEdit(config["cat_name"])
        self.name.setMaxLength(24)
        form.addRow("Cat's name", self.name)

        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(90, 280)
        self.size.setValue(config["size"])
        form.addRow("Cat size", self.size)

        self.focus = QSpinBox()
        self.focus.setRange(1, 240)
        self.focus.setSuffix(" min")
        self.focus.setValue(config["focus_minutes"])
        form.addRow("Focus session", self.focus)

        self.brk = QSpinBox()
        self.brk.setRange(1, 120)
        self.brk.setSuffix(" min")
        self.brk.setValue(config["break_minutes"])
        form.addRow("Break", self.brk)

        self.action = QComboBox()
        self.action.addItem("Swat it away (minimize the window)", "minimize")
        self.action.addItem("Just tell me off", "remind")
        self.action.setCurrentIndex(0 if config["distraction_action"] == "minimize" else 1)
        form.addRow("During focus, distractions", self.action)

        self.sites = QPlainTextEdit("\n".join(config["distractions"]))
        self.sites.setPlaceholderText("\n".join(DEFAULT_DISTRACTIONS[:4]))
        self.sites.setFixedHeight(110)
        self.sites.setToolTip("One per line. Words are looked for in window titles (browsers show the page "
                              "title there).\nA program's file name, like discord.exe, matches that program.")
        form.addRow("Distracting sites/apps\n(one per line)", self.sites)

        self.sound = QCheckBox("Chime when a timer ends")
        self.sound.setChecked(config["sound"])
        form.addRow("", self.sound)

        self.autostart = QCheckBox("Start Martin the Cat when I sign in to Windows")
        self.autostart.setChecked(config["start_with_windows"])
        self.autostart.setEnabled(winapi.IS_WINDOWS)
        form.addRow("", self.autostart)

        self.key = QLineEdit(winapi.unprotect(config["api_key"]))
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("optional - sk-ant-…")
        form.addRow("Claude API key", self.key)
        hint = QLabel("With a key, the cat can answer anything you type, using your Anthropic account "
                      "(get one at <a href='https://console.anthropic.com/'>console.anthropic.com</a>). "
                      "Without one it still understands commands like “focus 25”, “break” and “stop”. "
                      "The key is stored encrypted for your Windows account.")
        hint.setWordWrap(True)
        hint.setOpenExternalLinks(True)
        hint.setStyleSheet("color:#666;font-size:11px;")
        lay.addWidget(hint)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def apply(self):
        c = self.config
        c["cat_name"] = self.name.text().strip() or "Martin"
        c["size"] = self.size.value()
        c["focus_minutes"] = self.focus.value()
        c["break_minutes"] = self.brk.value()
        c["distraction_action"] = self.action.currentData()
        c["distractions"] = [line.strip().lower() for line in self.sites.toPlainText().splitlines() if line.strip()]
        c["sound"] = self.sound.isChecked()
        c["start_with_windows"] = self.autostart.isChecked()
        c["api_key"] = winapi.protect(self.key.text().strip())
        c.save()
