"""mss 截屏 + 游戏前台窗口检测。帧只在内存流转，绝不落盘。"""
import threading
import time

import mss
import numpy as np
import pywintypes
import win32gui

FRAME_W, FRAME_H = 1920, 1080


class Capture:
    def __init__(self, title_keyword="星布谷地", fps=5):
        self.title_keyword = title_keyword or ""
        self.interval = 1.0 / fps
        self._sct = mss.mss()
        self._mon = self._sct.monitors[1]
        self._frame = None
        self._ts = 0.0
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = None
        self.foreground = {"title": "", "rect": None}
        self.paused = False
        self.grab_ms = 0.0

    def _grab(self):
        t0 = time.perf_counter()
        shot = self._sct.grab(self._mon)
        self.grab_ms = (time.perf_counter() - t0) * 1000
        frame = np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)
        with self._lock:
            self._frame = frame
            self._ts = time.time()

    def latest(self):
        with self._lock:
            return self._frame, self._ts

    def is_game_foreground(self) -> bool:
        try:
            hwnd = win32gui.GetForegroundWindow()
            title = win32gui.GetWindowText(hwnd)
            rect = win32gui.GetWindowRect(hwnd)
        except pywintypes.error:
            # 前台窗口在两次调用间被销毁（游戏重建窗口/弹窗关闭），视为非前台
            return False
        self.foreground = {"title": title, "rect": rect}
        if self.title_keyword and self.title_keyword not in title:
            return False
        l, t, r, b = rect
        return abs((r - l) - FRAME_W) <= 2 and abs((b - t) - FRAME_H) <= 2

    def frame_ok(self, frame) -> bool:
        if frame is None:
            return False
        px = frame[::64, ::64, :3].astype(np.int32)
        mean = px.mean()
        var = ((px - mean) ** 2).mean()
        return mean > 12 and var > 50

    def loop(self):
        while not self._stop.is_set():
            try:
                if self.is_game_foreground():
                    self.paused = False
                    self._grab()
                else:
                    self.paused = True
            except Exception:
                # 单帧失败（分辨率切换等）不终止线程，下一轮重试
                self.paused = True
            self._stop.wait(self.interval)

    def start(self):
        self._thread = threading.Thread(target=self.loop, daemon=True, name="capture")
        self._thread.start()

    def stop(self):
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
