"""The window that downloads and starts Martin's AI brain (one time)."""

import shutil
import threading
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QRadioButton, QVBoxLayout)

from .ai import download, models, setup


class _Signals(QObject):
    progress = Signal(float, float)
    step = Signal(str)
    done = Signal(str, str)     # (variant, error)


class SetupDialog(QDialog):
    finished_ok = Signal()

    def __init__(self, config, icon=None, parent=None):
        super().__init__(parent)
        self.config = config
        self.cancel = threading.Event()
        self.worker = None
        self.setWindowTitle("Set up Martin's AI brain")
        if icon is not None:
            self.setWindowIcon(icon)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(500)
        lay = QVBoxLayout(self)
        intro = QLabel("<b>Martin runs a real AI model on this PC.</b><br>It's private (nothing leaves your "
                       "computer), free, and works offline. It needs a one-time download.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.choice = QButtonGroup(self)
        for key, m in models.MODELS.items():
            have = models.model_installed(key)
            rb = QRadioButton("%s  (%.1f GB%s)" % (m["label"], m["size_gb"], ", downloaded" if have else ""))
            rb.setProperty("key", key)
            rb.setChecked(key == config["model"])
            self.choice.addButton(rb)
            lay.addWidget(rb)
            note = QLabel("     " + m["about"] + " Needs about %d GB of memory." % m["ram_gb"])
            note.setStyleSheet("color:#666;font-size:11px;")
            note.setWordWrap(True)
            lay.addWidget(note)
        self.gpu = QCheckBox("Use my graphics card when it can (much faster)")
        self.gpu.setChecked(config["use_gpu"])
        lay.addWidget(self.gpu)
        self.vision = QCheckBox()
        self.vision.setChecked(True)
        lay.addWidget(self.vision)
        self.choice.buttonToggled.connect(lambda *_: self._vision_label())
        self._vision_label()
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        lay.addWidget(self.bar)
        credit = QLabel("Model: <a href='https://huggingface.co/Qwen'>Qwen3.5</a> by Alibaba (Apache-2.0), "
                        "run with <a href='https://github.com/ggml-org/llama.cpp'>llama.cpp</a> (MIT). Files go to "
                        "%s" % models.ai_dir())
        credit.setOpenExternalLinks(True)
        credit.setWordWrap(True)
        credit.setStyleSheet("color:#777;font-size:11px;")
        lay.addWidget(credit)
        row = QHBoxLayout()
        row.addStretch(1)
        self.go = QPushButton("Download and start")
        self.go.setDefault(True)
        self.go.clicked.connect(self.start)
        self.close_btn = QPushButton("Cancel")
        self.close_btn.clicked.connect(self.reject)
        row.addWidget(self.close_btn)
        row.addWidget(self.go)
        lay.addLayout(row)
        self.sig = _Signals()
        self.sig.progress.connect(self._progress)
        self.sig.step.connect(self.status.setText)
        self.sig.done.connect(self._done)
        self._speed = (time.monotonic(), 0.0)

    def selected(self):
        b = self.choice.checkedButton()
        return b.property("key") if b else models.DEFAULT_MODEL

    def _vision_label(self):
        key = self.selected()
        have = models.vision_installed(key)
        self.vision.setText("Let Martin see pictures: photos, screenshots, maths homework (%s)" % (
            "downloaded" if have else "+%.1f GB" % models.MODELS[key]["mmproj_gb"]))

    def start(self):
        key = self.selected()
        vision = self.vision.isChecked()
        need = 0 if models.model_installed(key) else models.MODELS[key]["size_gb"] + 0.3
        if vision and not models.vision_installed(key):
            need += models.MODELS[key]["mmproj_gb"]
        free = shutil.disk_usage(models.ai_dir()).free / 1e9
        if free < need + 0.5:
            self.status.setText("Not enough free disk space: %.1f GB needed, %.1f GB free." % (need + 0.5, free))
            return
        for b in self.choice.buttons():
            b.setEnabled(False)
        self.gpu.setEnabled(False)
        self.vision.setEnabled(False)
        self.go.setEnabled(False)
        self.bar.show()
        self.cancel.clear()
        gpu = self.gpu.isChecked()

        def run():
            try:
                variant = setup.install(key, gpu, self.sig.progress.emit, self.sig.step.emit, self.cancel,
                                        vision=vision)
                self.sig.done.emit(variant, "")
            except download.Cancelled:
                self.sig.done.emit("", "Stopped.")
            except Exception as e:
                self.sig.done.emit("", str(e) or e.__class__.__name__)
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()

    def _progress(self, done, total):
        if total:
            self.bar.setValue(int(1000 * done / total))
        t0, d0 = self._speed
        now = time.monotonic()
        if now - t0 > 1.0:
            speed = (done - d0) / (now - t0) / 1e6
            self._speed = (now, done)
            if total and speed > 0:
                left = (total - done) / 1e6 / speed
                self.bar.setFormat("%.0f of %.0f MB · %.1f MB/s · about %d min left" % (
                    done / 1e6, total / 1e6, speed, max(1, round(left / 60))))

    def _done(self, variant, error):
        self.bar.hide()
        if error:
            self.status.setText("Couldn't finish: %s\nYou can try again - the download continues where it "
                                "stopped." % error)
            for b in self.choice.buttons():
                b.setEnabled(True)
            self.gpu.setEnabled(True)
            self.vision.setEnabled(True)
            self.go.setEnabled(True)
            self.go.setText("Try again")
            return
        c = self.config
        c["model"] = self.selected()
        c["use_gpu"] = self.gpu.isChecked()
        c["llama_variant"] = variant
        c["brain"] = "local"
        c.save()
        self.status.setText("Done! Martin's brain works (%s)%s." % (
            "graphics card" if variant == "vulkan" and self.gpu.isChecked() else "processor",
            ", and he can see pictures" if models.vision_installed(self.selected()) else ""))
        self._vision_label()
        self.close_btn.setText("Close")
        self.finished_ok.emit()

    def reject(self):
        self.cancel.set()
        super().reject()
