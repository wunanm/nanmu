"""看板娘状态、差分立绘和一次性专注计时。"""
import json
import math
import time
from pathlib import Path

from PySide6.QtCore import QObject, QRect, QTimer, Qt, Signal
from PySide6.QtGui import QImage, QImageReader, QPainter, QPixmap

STATES = ("idle", "happy", "notify", "music", "working", "success", "error", "sleepy")


def mood(speaking, playing, focusing, hour):
    if speaking in STATES:
        return speaking
    if focusing:
        return "working"
    if playing:
        return "music"
    return "sleepy" if hour >= 23 or hour < 6 else "idle"


def read_art(path):
    reader = QImageReader(str(path))
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > 16000000:
        return None
    image = reader.read()
    return image if not image.isNull() else None


class Wardrobe:
    """manifest 仅接受同一目录内的 PNG。待机画布固定，其他状态等比居中贴底。"""
    def __init__(self, manifest):
        self.path = Path(manifest)
        self.cache = {}
        self.height = 0
        if self.path.stat().st_size > 16384:
            raise ValueError("manifest 文件过大")
        data = json.loads(self.path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or not isinstance(data.get("states"), dict):
            raise ValueError("需要 states 字段")
        self.files = {}
        base = self.path.parent.resolve()

        def local_png(name):
            if not isinstance(name, str) or Path(name).name != name or ":" in name:
                return None
            file = base / name
            if file.suffix.lower() == ".png" and file.resolve().parent == base and file.is_file():
                return file

        atlas_path = local_png(data.get("atlas"))
        self.sheet = read_art(atlas_path) if atlas_path else None
        for state in STATES:
            value = data["states"].get(state)
            if self.sheet is not None:
                if (isinstance(value, list) and len(value) == 4
                        and all(type(n) is int and 0 <= n <= 16384 for n in value)):
                    rect = QRect(*value)
                    if rect.isValid() and self.sheet.rect().contains(rect):
                        self.files[state] = rect
            elif file := local_png(value):
                self.files[state] = file
        self.idle = self.frame("idle") if "idle" in self.files else None
        if self.idle is None:
            raise ValueError("缺少有效的 idle.png")
        if self.idle.width() > self.idle.height() * 4:
            raise ValueError("立绘画布过宽")

    def frame(self, state):
        src = self.files[state]
        return self.sheet.copy(src) if self.sheet is not None else read_art(src)

    def sprite(self, state, height):
        if self.height != height:
            self.height = height
            self.cache.clear()
        if state not in self.files:
            state = "idle"
        if state not in self.cache:
            image = self.idle if state == "idle" else self.frame(state)
            if image is None:
                self.cache[state] = self.sprite("idle", height)
            else:
                width = max(1, round(height * self.idle.width() / self.idle.height()))
                pm = QPixmap(width, height)
                pm.fill(Qt.transparent)
                scaled = image.scaled(width, height, Qt.KeepAspectRatio, Qt.SmoothTransformation)
                p = QPainter(pm)
                p.drawImage((width - scaled.width()) // 2, height - scaled.height(), scaled)
                p.end()
                self.cache[state] = pm
        return self.cache[state]


class Focus(QObject):
    changed = Signal()
    finished = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.deadline = None
        self.paused = 0
        self.timer = QTimer(self, singleShot=True, timeout=self.check)
        self.timer.setTimerType(Qt.PreciseTimer)

    def remaining(self):
        if self.deadline is None:
            return self.paused
        return max(0, self.deadline - time.monotonic())

    def start(self, seconds=1500):
        self.deadline = time.monotonic() + seconds
        self.paused = 0
        self.timer.start(math.ceil(seconds * 1000))
        self.changed.emit()

    def pause(self):
        if self.deadline is not None:
            self.paused = self.remaining()
            if not self.paused:
                self.check()
                return
            self.deadline = None
            self.timer.stop()
            self.changed.emit()

    def resume(self):
        if self.paused:
            self.start(self.paused)

    def cancel(self):
        self.timer.stop()
        self.deadline = None
        self.paused = 0
        self.changed.emit()

    def check(self):
        if self.deadline is None:
            return
        left = self.remaining()
        if left:
            self.timer.start(math.ceil(left * 1000))
        else:
            self.cancel()
            self.finished.emit()
