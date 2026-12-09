"""The Settings window."""

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QTabWidget, QVBoxLayout,
                               QWidget)

from . import winapi
from .ai import models
from .config import DEFAULT_DISTRACTIONS


class SettingsDialog(QDialog):
    def __init__(self, config, icon_path=None, parent=None, open_setup=None, open_drawing=None):
        super().__init__(parent)
        self.config = config
        self.setWindowTitle("Martin the Cat - Settings")
        if icon_path:
            self.setWindowIcon(QIcon(icon_path))
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(560)

        lay = QVBoxLayout(self)
        tabs = QTabWidget()
        lay.addWidget(tabs)

        def page(title):
            w = QWidget()
            f = QFormLayout(w)
            f.setLabelAlignment(Qt.AlignRight)
            f.setVerticalSpacing(12)
            f.setContentsMargins(6, 16, 6, 8)
            tabs.addTab(w, title)
            return f

        form = page("General")
        self.name = QLineEdit(config["cat_name"])
        self.name.setMaxLength(24)
        form.addRow("Cat's name", self.name)

        self.size = QSlider(Qt.Horizontal)
        self.size.setRange(90, 280)
        self.size.setValue(config["size"])
        form.addRow("Cat size", self.size)

        self.sound = QCheckBox("Chime when a timer ends")
        self.sound.setChecked(config["sound"])
        form.addRow("", self.sound)

        self.autostart = QCheckBox("Start Martin when I sign in to Windows")
        self.autostart.setChecked(config["start_with_windows"])
        self.autostart.setEnabled(winapi.IS_WINDOWS)
        form.addRow("", self.autostart)

        self.show_actions = QCheckBox("Martin opens apps and websites himself")
        self.show_actions.setToolTip("He walks to the Start button or jumps up to the browser's address bar and "
                                     "types on a little keyboard. Untick it to open things instantly.")
        self.show_actions.setChecked(config["show_actions"])
        form.addRow("", self.show_actions)

        form = page("Focus")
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
        form.addRow("A distraction comes up", self.action)

        self.sites = QPlainTextEdit("\n".join(config["distractions"]))
        self.sites.setPlaceholderText("\n".join(DEFAULT_DISTRACTIONS[:4]))
        self.sites.setFixedHeight(120)
        self.sites.setToolTip("One per line. Words are looked for in window titles (browsers show the page "
                              "title there).\nA program's file name, like discord.exe, matches that program.")
        form.addRow("Distracting sites\nand apps (one\nper line)", self.sites)

        form = page("AI")
        self.brain = QComboBox()
        self.brain.addItem("Built-in AI (runs on this PC, private)", "local")
        self.brain.addItem("Claude (uses your Anthropic API key)", "claude")
        self.brain.setCurrentIndex(0 if config["brain"] == "local" else 1)
        form.addRow("Martin's brain", self.brain)
        m = models.MODELS[config["model"]]
        state = "ready" if models.ready(config["model"], config["llama_variant"]) else "not downloaded yet"
        if state == "ready":
            state += ", sees pictures" if models.vision_installed(config["model"]) else ", can't see pictures yet"
        row = QHBoxLayout()
        row.addWidget(QLabel("%s (%s)" % (m["label"].split(" - ")[0], state)), 1)
        setup_btn = QPushButton("Set up…")
        setup_btn.setEnabled(open_setup is not None)
        setup_btn.clicked.connect(lambda: (self.reject(), open_setup()))
        row.addWidget(setup_btn)
        form.addRow("Chat model", row)
        spec = models.IMAGE_MODELS[config["image_model"]]
        have = models.image_ready(config["image_model"], config["draw_variant"])
        row = QHBoxLayout()
        row.addWidget(QLabel("%s (%s)" % (spec["label"].split(" - ")[0], "ready" if have else "not downloaded yet")), 1)
        draw_btn = QPushButton("Set up…")
        draw_btn.setEnabled(open_drawing is not None)
        draw_btn.clicked.connect(lambda: (self.reject(), open_drawing()))
        row.addWidget(draw_btn)
        form.addRow("Drawing", row)
        self.gpu = QCheckBox("Use the graphics card when it can")
        self.gpu.setChecked(config["use_gpu"])
        form.addRow("", self.gpu)
        self.commands = QCheckBox("Let Martin run PowerShell commands (asks first)")
        self.commands.setChecked(config["allow_commands"])
        form.addRow("", self.commands)
        self.key = QLineEdit(winapi.unprotect(config["api_key"]))
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("only for the Claude brain - sk-ant-…")
        form.addRow("Claude API key", self.key)
        hint = QLabel("The built-in AI is free and nothing leaves your PC. Claude is smarter but uses your "
                      "Anthropic account (get a key at <a href='https://console.anthropic.com/'>"
                      "console.anthropic.com</a>); the key is stored encrypted for your Windows account. "
                      "Shutting down, restarting and commands always ask you first.")
        hint.setWordWrap(True)
        hint.setOpenExternalLinks(True)
        hint.setStyleSheet("color:#a29eb0;font-size:11px;")
        form.addRow(hint)                                  # (on the AI tab: that's what it explains)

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
        c["brain"] = self.brain.currentData()
        c["use_gpu"] = self.gpu.isChecked()
        c["allow_commands"] = self.commands.isChecked()
        c["show_actions"] = self.show_actions.isChecked()
        c.save()
