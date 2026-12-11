"""全局热键（RegisterHotKey，非键盘钩子）。"""
import pywintypes
import win32con
import win32gui

_MODS = {"ctrl": win32con.MOD_CONTROL, "alt": win32con.MOD_ALT,
         "shift": win32con.MOD_SHIFT, "win": win32con.MOD_WIN}


def parse_combo(combo: str):
    parts = [p.strip().lower() for p in combo.split("+")]
    key = parts.pop()
    if len(key) == 1:
        vk = ord(key.upper())
    else:
        vk = getattr(win32con, "VK_" + key.upper())
    mods = 0
    for p in parts:
        mods |= _MODS.get(p, 0)
    return mods, vk


class Hotkeys:
    def __init__(self, hwnd):
        self.hwnd = hwnd
        self.ids = {}

    def register(self, hid, combo) -> bool:
        mods, vk = parse_combo(combo)
        try:
            ok = win32gui.RegisterHotKey(self.hwnd, hid, mods | win32con.MOD_NOREPEAT, vk)
        except pywintypes.error:
            # 1409 已被占用 / 1408 窗口无效等：不致命，热键降级为不可用
            return False
        if ok:
            self.ids[hid] = combo
        return bool(ok)

    def unregister_all(self):
        for hid in list(self.ids):
            win32gui.UnregisterHotKey(self.hwnd, hid)
        self.ids.clear()
