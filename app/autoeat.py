"""自动吃饭：力量归零且有饭时模拟按一次 Z（项目唯一授权的模拟输入）。

触发条件（全部满足）：
- 用户已开启该功能（网页设置，默认关）
- 状态机处于 IDLE（世界内，非菜单）
- 连续多帧力量数字为 0 且饭量徽章 > 0
- 距上次按键超过冷却时间
游戏非前台时主循环不会走到这里（capture.paused 门控），不会误按到别的窗口。
"""
import ctypes
import re
import time
from ctypes import wintypes

from .vision import roi as roi_mod

SCAN_Z = 0x2C
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_SCANCODE = 0x0008
_DIGIT_RE = re.compile(r"\d+")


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


def send_z() -> bool:
    user32 = ctypes.windll.user32
    # 游戏只认扫描码：实测纯 VK 注入被完全忽略（力量0饭3按VK无反应，
    # 同样条件带 KEYEVENTF_SCANCODE+扫描码0x2C 则立即吃上，力量恢复40饭变2）
    down = _INPUT(type=1, ki=_KEYBDINPUT(0, SCAN_Z, KEYEVENTF_SCANCODE, 0, None))
    up = _INPUT(type=1, ki=_KEYBDINPUT(0, SCAN_Z, KEYEVENTF_SCANCODE | KEYEVENTF_KEYUP, 0, None))
    n1 = user32.SendInput(1, ctypes.byref(down), ctypes.sizeof(_INPUT))
    # 游戏输入轮询周期约 100ms，短按(60ms)会整个落在轮询间隙被漏掉；
    # 实测 150ms 长按能稳定触发吃饭动画，取 180ms 留余量
    time.sleep(0.18)
    n2 = user32.SendInput(1, ctypes.byref(up), ctypes.sizeof(_INPUT))
    return n1 == 1 and n2 == 1


class AutoEat:
    def __init__(self, ocr, store, enabled, notify=None, cooldown_s=5.0, frames=3):
        self.ocr = ocr
        self.store = store
        self._enabled = enabled
        self.notify = notify
        self.cooldown_s = cooldown_s
        self.frames = frames
        self._zero_streak = 0
        self._last_press = 0.0
        self._armed_at = None
        self._armed_meal = None
        self._verify_at = None
        self._retry_left = 0
        self._last_meal = None
        self._press_meal = None
        self.last_strength_raw = ""
        self.last_meal_raw = ""
        self.last_press_at = None

    def _read_strength(self, frame):
        key = roi_mod.roi_hash(frame, "strength_num")
        crop = roi_mod.crop_bgr(frame, "strength_num")
        return " ".join(t for _, t in self.ocr.read(crop, key))

    def _read_meal(self, frame):
        crop = roi_mod.crop(frame, "meal_count")
        white = crop[..., :3].min(axis=2) > 200
        if white.mean() < 0.004:
            return ""
        key = roi_mod.roi_hash(frame, "meal_count")
        bgr = crop[..., :3][..., ::-1]
        return " ".join(t for _, t in self.ocr.read_rec(bgr, key))

    @staticmethod
    def _parse_int(text):
        m = _DIGIT_RE.search(text or "")
        return int(m.group()) if m else None

    def tick(self, frame, state):
        self.last_strength_raw = ""
        self.last_meal_raw = ""
        if not self._enabled() or state != "IDLE":
            self._zero_streak = 0
            self._armed_at = None
            self._verify_at = None
            self._retry_left = 0
            return False
        now = time.time()
        self.last_strength_raw = self._read_strength(frame)
        self.last_meal_raw = self._read_meal(frame)
        strength = self._parse_int(self.last_strength_raw)
        meal = self._parse_int(self.last_meal_raw)
        if meal is not None:
            self._last_meal = meal

        # 按 Z 后的验证窗口：力量恢复即成功；吃动画约 2.5s，窗口给 3s；
        # 超时未恢复则交给重试链（冷却一到再按，不依赖力量条重新显示 0）
        if self._verify_at is not None:
            if strength is not None and strength > 0:
                self._verify_at = None
                self._retry_left = 0
                self.store.add_observation("auto_eat", f"验证成功：力量恢复到 {strength}")
                return True
            if now - self._verify_at >= 3.0:
                self._verify_at = None
                self.store.add_observation(
                    "auto_eat",
                    f"验证未恢复：读数 {self.last_strength_raw!r}，冷却后重试")
            return False

        if now - self._last_press < self.cooldown_s:
            return False

        # 重试链：刚按过 Z 但力量没恢复，冷却一到就再按。
        # 角色空闲（力量条消失）正是按键的有效时机，不要求读到 0。
        # 停止条件：读到力量 > 0，或饭量比按键前变少（已吃上）。
        if self._retry_left > 0:
            if strength is not None and strength > 0:
                self._retry_left = 0
                self.store.add_observation("auto_eat", "重试前发现力量已恢复，取消重试")
            elif meal is not None and self._press_meal is not None and meal < self._press_meal:
                self._retry_left = 0
                self.store.add_observation(
                    "auto_eat", f"饭量 {self._press_meal}→{meal}，已吃上，停止重试")
            else:
                self._retry_left -= 1
                return self._press(now, self._last_meal)
            return False

        if strength == 0 and meal is not None and meal > 0:
            self._zero_streak += 1
            if self._zero_streak >= self.frames and self._armed_at is None:
                self._armed_at = now
                self._armed_meal = meal
        elif strength is not None:
            # 读到非 0 数字：力量恢复，取消武装；读空(力量条消失)则保留
            self._zero_streak = 0
            self._armed_at = None
        if self._armed_at is not None:
            # 动作有后摇：刚归 0 时按 Z 无效。等力量条消失(动作结束)1 秒，
            # 或力量持续显示 0 超 2.5 秒兜底，再按
            if strength is None and now - self._armed_at >= 1.0:
                self._retry_left = 3
                return self._press(now, self._armed_meal)
            if now - self._armed_at >= 2.5:
                self._retry_left = 3
                return self._press(now, self._armed_meal)
        return False

    def _press(self, now, meal):
        self._armed_at = None
        self._zero_streak = 0
        self._last_press = now
        self.last_press_at = now
        self._verify_at = now
        self._press_meal = meal if meal is not None else self._last_meal
        sent = send_z()
        self.store.add_observation(
            "auto_eat",
            f"力量归零 饭x{meal} 已按Z" if sent else f"力量归零 饭x{meal} 按Z失败")
        if sent and self.notify:
            self.notify("自动吃饭：力量归零，已按 Z")
        return True
