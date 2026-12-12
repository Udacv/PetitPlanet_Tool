"""模拟输入注入层 + 互斥仲裁（授权范围见授权记忆，不得扩大）。

自动吃饭：仅 Z 键扫描码，由 autoeat 上游条件门控。
钓鱼模式：鼠标绝对/相对移动、左键按住松开、WASD 扫描码（三期导航用），
仅「钓鱼开关开启 ∧ 模式 semi/full ∧ 游戏前台 ∧ 未暂停 ∧ 未急停 ∧ 父状态机 IDLE」
全部满足时生效（guard 由调用方注入）。
release_all() 无条件执行，专供急停/停机，防止卡键。
"""
import ctypes
import threading
import time
from ctypes import wintypes

SCANCODES = {"W": 0x11, "A": 0x1E, "S": 0x1F, "D": 0x20, "Z": 0x2C}

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_ABSOLUTE = 0x8000
MOUSEEVENTF_VIRTUALDESK = 0x4000


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [("wVk", wintypes.WORD),
                ("wScan", wintypes.WORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG),
                ("dy", wintypes.LONG),
                ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD),
                ("time", wintypes.DWORD),
                ("dwExtraInfo", ctypes.c_void_p)]


class _INPUT(ctypes.Structure):
    class _U(ctypes.Union):
        # MOUSEINPUT(32 字节) 撑起联合体：x64 上 INPUT 必须恰为 40 字节，
        # 否则 SendInput 一律失败(ERROR_INVALID_PARAMETER)，按键发不出去
        _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT)]
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _U)]


class Arbiter:
    """autoeat 与 fishing 的输入互斥：同一时刻只允许一方注入。"""

    def __init__(self):
        self._lock = threading.Lock()
        self._owner = None

    def acquire(self, owner, timeout=0) -> bool:
        if self._lock.acquire(timeout=timeout):
            self._owner = owner
            return True
        return False

    def release(self, owner) -> bool:
        if self._owner == owner:
            self._owner = None
            self._lock.release()
            return True
        return False

    def owner(self):
        return self._owner


class Injector:
    """线程安全的 SendInput 注入器。guard 为可调用对象，返回 False 时
    除 release_all 外的所有方法直接拒绝注入。"""

    def __init__(self, guard=None):
        self._guard = guard
        self._user32 = ctypes.windll.user32
        self._lock = threading.RLock()
        self.held_keys = set()
        self.left_held = False
        self.inject_failed = False

    def _allowed(self) -> bool:
        if self._guard is None:
            return True
        try:
            return bool(self._guard())
        except Exception:
            return False

    def _send(self, inp) -> bool:
        n = self._user32.SendInput(1, ctypes.byref(inp), ctypes.sizeof(_INPUT))
        if n != 1:
            self.inject_failed = True
        return n == 1

    def key_down(self, scan) -> bool:
        with self._lock:
            if not self._allowed():
                return False
            inp = _INPUT(type=1, ki=_KEYBDINPUT(0, int(scan), KEYEVENTF_SCANCODE, 0, None))
            ok = self._send(inp)
            if ok:
                self.held_keys.add(int(scan))
            return ok

    def key_up(self, scan) -> bool:
        with self._lock:
            inp = _INPUT(type=1, ki=_KEYBDINPUT(0, int(scan),
                                                KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0, None))
            self.held_keys.discard(int(scan))
            return self._send(inp)

    def key_tap(self, scan, hold_ms=180) -> bool:
        """阻塞式按下-抬起（autoeat 兼容）。游戏输入轮询约 100ms，
        短按会整个落在轮询间隙被漏掉；180ms 实测稳定触发。"""
        with self._lock:
            if not self._allowed():
                return False
            if not self.key_down(scan):
                return False
            time.sleep(max(0.0, hold_ms) / 1000.0)
            return self.key_up(scan)

    def move_absolute(self, x, y) -> bool:
        """屏幕坐标 (x,y) → 归一化 0-65535 绝对移动。"""
        with self._lock:
            if not self._allowed():
                return False
            w = self._user32.GetSystemMetrics(0)
            h = self._user32.GetSystemMetrics(1)
            nx = round(float(x) * 65535 / max(1, w - 1))
            ny = round(float(y) * 65535 / max(1, h - 1))
            inp = _INPUT(type=0, mi=_MOUSEINPUT(nx, ny, 0,
                          MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
                          0, None))
            return self._send(inp)

    def move_relative(self, dx, dy) -> bool:
        with self._lock:
            if not self._allowed():
                return False
            inp = _INPUT(type=0, mi=_MOUSEINPUT(int(dx), int(dy), 0,
                                                MOUSEEVENTF_MOVE, 0, None))
            return self._send(inp)

    def left_down(self) -> bool:
        with self._lock:
            if not self._allowed():
                return False
            inp = _INPUT(type=0, mi=_MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTDOWN, 0, None))
            ok = self._send(inp)
            if ok:
                self.left_held = True
            return ok

    def left_up(self) -> bool:
        with self._lock:
            inp = _INPUT(type=0, mi=_MOUSEINPUT(0, 0, 0, MOUSEEVENTF_LEFTUP, 0, None))
            self.left_held = False
            return self._send(inp)

    def release_all(self):
        """幂等无条件释放：抬左键 + 抬全部 held 键。急停专用，不查 guard。"""
        with self._lock:
            for scan in list(self.held_keys):
                self.key_up(scan)
            if self.left_held:
                self.left_up()
