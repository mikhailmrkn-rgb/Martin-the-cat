"""The window that downloads and starts Martin's AI brain and painting set (one time each).

mode "all": the chat brain, with an option to add the painting set.
mode "images": only the painting set (for someone who uses Claude as the brain).
"""

import shutil
import threading
import time

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QRadioButton, QVBoxLayout)

from . import winapi
from .ai import download, models, setup


class _Signals(QObject):
    progress = Signal(float, float)
    step = Signal(str)
    done = Signal(str, str, str, str)     # (chat engine build, drawing engine build, where it paints, error)


class SetupDialog(QDialog):
    finished_ok = Signal()

    def __init__(self, config, icon=None, parent=None, mode="all"):
        super().__init__(parent)
        self.config = config
        self.mode = mode
        self.cancel = threading.Event()
        self.worker = None
        self.setWindowTitle("Set up Martin's AI brain" if mode == "all" else "Set up Martin's painting set")
        if icon is not None:
            self.setWindowIcon(icon)
        self.setWindowFlag(Qt.WindowStaysOnTopHint, True)
        self.setMinimumWidth(500)
        lay = QVBoxLayout(self)
        intro = QLabel("<b>Martin runs real AI models on this PC.</b><br>They're private (nothing leaves your "
                       "computer), free, and work offline. They need a one-time download." if mode == "all" else
                       "<b>Martin paints pictures on your graphics card.</b><br>It's private (nothing leaves your "
                       "computer), free, and works offline. It needs a one-time download.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        self.choice = QButtonGroup(self)
        self.gpu = QCheckBox("Use my graphics card when it can (much faster)")
        self.gpu.setChecked(config["use_gpu"])
        self.vision = QCheckBox()
        self.vision.setChecked(True)
        if mode == "all":
            total = winapi.memory_status()[1]          # GB of memory in this PC (None when unknown)
            for key, m in models.MODELS.items():
                have = models.model_installed(key)
                rb = QRadioButton("%s  (%.1f GB%s)" % (m["label"], m["size_gb"], ", downloaded" if have else ""))
                rb.setProperty("key", key)
                rb.setChecked(key == config["model"])
                self.choice.addButton(rb)
                lay.addWidget(rb)
                small = total is not None and total < m["ram_gb"] - 1 and not have
                text = "     " + m["about"] + " Needs about %d GB of memory." % m["ram_gb"]
                if small:
                    text += " This PC has %d GB, so it would be very slow or not start." % round(total)
                note = QLabel(text)
                note.setStyleSheet("color:%s;font-size:11px;" % ("#b3261e" if small else "#666"))
                note.setWordWrap(True)
                lay.addWidget(note)
            lay.addWidget(self.vision)
            self.choice.buttonToggled.connect(lambda *_: self._vision_label())
            self._vision_label()
        self.images = QCheckBox("Let Martin paint pictures")
        self.images.setChecked(True)
        self.images.setEnabled(mode == "all")
        lay.addWidget(self.images)
        self.painter = QComboBox()
        for key, spec in models.IMAGE_MODELS.items():
            have = models.image_model_installed(key)
            self.painter.addItem("%s  (%s)" % (spec["label"], "downloaded" if have else "+%.1f GB" % spec["size_gb"]), key)
        self.painter.setCurrentIndex(max(0, self.painter.findData(config["image_model"])))
        lay.addWidget(self.painter)
        self.about = QLabel()
        self.about.setStyleSheet("color:#666;font-size:11px;")
        self.about.setWordWrap(True)
        lay.addWidget(self.about)
        self.painter.currentIndexChanged.connect(lambda *_: self._painter_label())
        self._painter_label()
        lay.addWidget(self.gpu)
        self.status = QLabel("")
        self.status.setWordWrap(True)
        lay.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.hide()
        lay.addWidget(self.bar)
        credit = QLabel("Chat: <a href='https://huggingface.co/Qwen'>Qwen3.5</a> by Alibaba (Apache-2.0) with "
                        "<a href='https://github.com/ggml-org/llama.cpp'>llama.cpp</a> (MIT). Pictures: "
                        "<a href='https://huggingface.co/stabilityai/sd-turbo'>SD-Turbo</a> by Stability AI (see its "
                        "license) with <a href='https://github.com/leejet/stable-diffusion.cpp'>"
                        "stable-diffusion.cpp</a> (MIT). Files go to %s" % models.ai_dir())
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

    def painter_key(self):
        return self.painter.currentData() or self.config["image_model"]

    def _painter_label(self):
        spec = models.IMAGE_MODELS[self.painter_key()]
        self.about.setText("     " + spec["about"])

    def _controls(self, on):
        for b in self.choice.buttons():
            b.setEnabled(on)
        self.gpu.setEnabled(on)
        self.vision.setEnabled(on and self.mode == "all")
        self.images.setEnabled(on and self.mode == "all")
        self.painter.setEnabled(on)
        self.go.setEnabled(on)

    def start(self):
        key = self.selected()
        image_key = self.painter_key()
        do_chat = self.mode == "all"
        vision = do_chat and self.vision.isChecked()
        do_images = self.mode == "images" or self.images.isChecked()
        need = 0.0
        if do_chat and not models.model_installed(key):
            need += models.MODELS[key]["size_gb"] + 0.3
        if vision and not models.vision_installed(key):
            need += models.MODELS[key]["mmproj_gb"]
        if do_images and not models.image_model_installed(image_key):
            need += models.IMAGE_MODELS[image_key]["size_gb"] + 0.2
        free = shutil.disk_usage(models.ai_dir()).free / 1e9
        if free < need + 0.5:
            self.status.setText("Not enough free disk space: %.1f GB needed, %.1f GB free." % (need + 0.5, free))
            return
        self._controls(False)
        self.bar.show()
        self.cancel.clear()
        gpu = self.gpu.isChecked()

        def run():
            try:
                chat = ""
                if do_chat:
                    chat = setup.install(key, gpu, self.sig.progress.emit, self.sig.step.emit, self.cancel,
                                         vision=vision)
                draw, where = "", ""
                if do_images:
                    d = setup.install_images(image_key, gpu, self.sig.progress.emit, self.sig.step.emit, self.cancel)
                    draw = d.variant
                    where = ("your " + d.device) if d.backend == "gpu" and d.device else (
                        "your graphics card" if d.backend == "gpu" else "the processor - slower than a graphics card")
                self.sig.done.emit(chat, draw, where, "")
            except download.Cancelled:
                self.sig.done.emit("", "", "", "Stopped.")
            except Exception as e:
                self.sig.done.emit("", "", "", str(e) or e.__class__.__name__)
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

    def _done(self, chat, draw, where, error):
        self.bar.hide()
        if error:
            self.status.setText("Couldn't finish: %s\nYou can try again - the download continues where it "
                                "stopped." % error)
            self._controls(True)
            self.go.setText("Try again")
            return
        c = self.config
        gpu = self.gpu.isChecked()
        c["use_gpu"] = gpu
        done = []
        if self.mode == "all":
            c["model"] = self.selected()
            c["llama_variant"] = chat
            c["brain"] = "local"
            done.append("Martin's brain works (%s)%s" % (
                "graphics card" if chat == "vulkan" and gpu else "processor",
                ", and he can see pictures" if models.vision_installed(self.selected()) else ""))
        if draw:
            c["image_model"] = self.painter_key()
            c["draw_variant"] = draw
            done.append("Martin paints on %s" % where)
        c.save()
        self.status.setText("Done! " + "; ".join(done) + ".")
        self._vision_label() if self.mode == "all" else None
        self.close_btn.setText("Close")
        self.finished_ok.emit()

    def reject(self):
        self.cancel.set()
        super().reject()
