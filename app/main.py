"""进程入口：装配各模块 + 托盘 + 热键 + 识别主循环 + 网页控制台。"""
import argparse
import ctypes
import json
import re
import struct
import subprocess
import sys
import threading
import time
import traceback
import webbrowser
from ctypes import wintypes
from pathlib import Path

# pythonw 启动时无控制台，sys.stdout/stderr 为 None，任何 print 都会抛异常；
# 接上黑洞保证静默运行（托盘图标模式）不崩。第三方库（如 uvicorn）可能调用
# isatty()/读 encoding，需一并模拟。
class _NullOut:
    encoding = "utf-8"
    def write(self, *a, **k):
        pass
    def flush(self, *a, **k):
        pass
    def isatty(self):
        return False

_null_out = _NullOut()
if sys.stdout is None:
    sys.stdout = _null_out
if sys.stderr is None:
    sys.stderr = _null_out

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    ROOT = Path(sys._MEIPASS)   # PyInstaller onedir：数据与代码同在 _internal
else:
    ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

# pythonw 静默运行时看不到任何输出，启动进度与崩溃信息落盘到 .tmp
def _startup_log(msg):
    try:
        with open(ROOT / ".tmp" / "startup.log", "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%H:%M:%S')} {msg}\n")
    except Exception:
        pass

from PySide6.QtWidgets import QApplication

from app.capture import Capture
from app.autoeat import AutoEat
from app.ferment import FermentManager
from app.fishing import FishingController
from app.hotkey import Hotkeys
from app.input import Arbiter, Injector
from app.overlay import Overlay
from app.state import StateMachine
from app.store import Store
from app.tray import Tray
from app.vision.ocr import Ocr
from app.vision.fishing import FishingVision
from app.vision.perceive import match_recipe, match_recipe_any, perceive
from app.web import create_app

HOTKEY_EDIT, HOTKEY_TOGGLE, HOTKEY_FISH_STOP = 1, 2, 3

_DIGIT_RE = re.compile(r"\d+")

DEFAULT_CONFIG = {
    "game_title_keyword": "星布谷地",
    "fps": 5,
    "overlay_rect": [1170, 235, 1610, 615],
    "hotkey_edit": "ctrl+alt+j",
    "hotkey_toggle": "ctrl+alt+h",
    "fishing_estop_hotkey": "ctrl+alt+l",
    "fishing_max_attempts": 3,
    "fishing_mouse_mode": "",
    "fishing_max_catches": 0,
    "fishing_max_minutes": 0,
    "notify_lead_s": 0,
    "privacy_mode": False,
    "port": 8410,
    "auto_eat": False,
    "fishing_enabled": False,
    "fishing_mode": "observe",
}
SETTING_KEYS = set(DEFAULT_CONFIG)


def load_config(data_dir: Path, store: Store) -> dict:
    cfg = dict(DEFAULT_CONFIG)
    path = data_dir / "config.json"
    if path.exists():
        cfg.update(json.loads(path.read_text(encoding="utf-8")))
    for k in SETTING_KEYS:
        v = store.get_setting(k)
        if v is not None:
            cfg[k] = v
    return cfg


class Assistant:
    def __init__(self, data_dir: Path):
        self.data_dir = data_dir
        self.store = Store(str(data_dir / "assistant.db"))
        self.cfg = load_config(data_dir, self.store)
        self.recipes_yaml = data_dir / "recipes.yaml"
        self.ocr = Ocr()
        self.capture = Capture(self.cfg["game_title_keyword"], self.cfg["fps"])
        self.sm = StateMachine()
        self.exit_event = threading.Event()
        self.ctx = {
            "state": "IDLE", "snap": None, "paused": False,
            "paused_override": bool(self.cfg.get("paused_override")),
            "foreground": {}, "current_recipe_id": None,
            "debug_ring": [], "ocr_stats": {},
            "auto_eat_enabled": bool(self.cfg.get("auto_eat")),
            "auto_eat": {},
            "fishing": {
                "enabled": bool(self.cfg.get("fishing_enabled")),
                "mode": self.cfg.get("fishing_mode", "observe"),
                "view": None, "fish": 0, "fish_best": None, "badge": False,
                "line": None, "settlement": False, "reticle": None,
                "substate": None, "reel_active": False,
            },
        }
        self.pool_by_tier = {}
        self._last_interact_raw = ""
        self._last_yaml_check = 0.0
        self._last_ocr_stats = 0.0
        self.tray = Tray(on_open=self._open_console,
                         on_toggle_pause=self._toggle_pause,
                         on_quit=self.request_quit,
                         on_stop_fishing=self._tray_stop_fishing,
                         icon_path=str(data_dir / "icon.ico"))
        self.ferment = FermentManager(self.store, notify=self.tray.notify,
                                      lead_s=float(self.cfg["notify_lead_s"] or 0))
        self.arbiter = Arbiter()
        self.fishing_vision = FishingVision()

        def _fishing_guard():
            ctl = self.fishing_controller
            return (self.ctx["fishing"].get("enabled")
                    and self.ctx["fishing"].get("mode") in ("semi", "full")
                    and not self.capture.paused
                    and not self.ctx.get("paused_override")
                    and self.sm.state == "IDLE"
                    and not (ctl is not None and ctl.estop_flagged))

        def _fish_strength():
            m = _DIGIT_RE.search(str(self.ctx["auto_eat"].get("strength") or ""))
            return int(m.group()) if m else None

        def _fish_meal():
            m = _DIGIT_RE.search(str(self.ctx["auto_eat"].get("meal") or ""))
            return int(m.group()) if m else None

        self.fishing_controller = FishingController(
            vision=self.fishing_vision,
            injector=Injector(guard=_fishing_guard),
            arbiter=self.arbiter,
            store=self.store,
            notify=self.tray.notify,
            enabled=lambda: bool(self.ctx["fishing"].get("enabled")),
            mode=lambda: str(self.ctx["fishing"].get("mode", "observe")),
            paused=lambda: self.capture.paused or bool(self.ctx.get("paused_override")),
            parent_state=lambda: self.ctx.get("state", "IDLE"),
            strength=_fish_strength,
            meal=_fish_meal,
            max_attempts=int(self.cfg.get("fishing_max_attempts") or 3),
            fps=8,
            ocr=self.ocr,
            route=self._load_route(),
            mouse_mode=str(self.cfg.get("fishing_mouse_mode") or ""),
            catch_limit=int(self.cfg.get("fishing_max_catches") or 0),
            minute_limit=float(self.cfg.get("fishing_max_minutes") or 0),
            game_rect=lambda: (self.capture.foreground or {}).get("rect"),
        )
        self.autoeat = AutoEat(self.ocr, self.store,
                               enabled=lambda: bool(self.ctx.get("auto_eat_enabled")),
                               notify=self.tray.notify,
                               arbiter=self.arbiter,
                               reel_active=lambda: bool(
                                   self.ctx["fishing"].get("reel_active")))
        self._load_recipes()
        self.app = QApplication(sys.argv)
        self.overlay = Overlay(tuple(self.cfg["overlay_rect"]),
                               {HOTKEY_EDIT, HOTKEY_TOGGLE, HOTKEY_FISH_STOP},
                               icons_dir=data_dir / "icons")
        self.ctx["overlay"] = self.overlay
        self.ctx["fishing_controller"] = self.fishing_controller
        self.overlay.signals.hotkey.connect(self._on_hotkey)
        self.overlay.signals.quit.connect(self.app.quit)
        self.hotkeys = Hotkeys(int(self.overlay.winId()))
        self.web = create_app(self.ctx, self.store, self.ferment,
                              data_dir=self.data_dir)

    # ---------- 知识库 ----------
    def _load_route(self) -> dict:
        path = self.data_dir / "fishing" / "route.json"
        if not path.is_file():
            return {}
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            return {}

    def _load_recipes(self, force=False) -> int:
        if not self.recipes_yaml.exists():
            self._rebuild_pool()
            return 0
        mtime = self.recipes_yaml.stat().st_mtime
        last = self.store.get_setting("yaml_mtime", 0)
        if not force and last and abs(mtime - last) < 1:
            self._rebuild_pool()
            return len(self.pool_by_tier)
        n = self.store.import_yaml(self.recipes_yaml)
        self.store.set_setting("yaml_mtime", mtime)
        self._rebuild_pool()
        return n

    def _rebuild_pool(self):
        pool = {}
        for r in self.store.get_recipes():
            if not r["free_cooking"]:
                pool.setdefault(r["tier"], []).append(r)
        self.pool_by_tier = pool

    # ---------- 热键 / 托盘 ----------
    def _on_hotkey(self, hid):
        if hid == HOTKEY_TOGGLE:
            self.overlay.toggle_manual()
        elif hid == HOTKEY_EDIT:
            rid = self.ctx.get("current_recipe_id")
            self._open_console(f"/#/recipe/{rid}" if rid else "/")
        elif hid == HOTKEY_FISH_STOP:
            self.fishing_controller.estop()
            self.tray.notify("钓鱼急停已触发，输入已全部释放")

    def _open_console(self, path="/"):
        webbrowser.open(f"http://127.0.0.1:{self.cfg['port']}{path}")

    def _toggle_pause(self):
        self.ctx["paused_override"] = not self.ctx.get("paused_override")
        self.store.set_setting("paused_override", self.ctx["paused_override"])
        self.tray.notify("识别已暂停" if self.ctx["paused_override"] else "识别已恢复")

    def _tray_stop_fishing(self):
        self.fishing_controller.stop()

    def request_quit(self):
        self.exit_event.set()
        self.overlay.signals.quit.emit()

    # ---------- 主循环 ----------
    def _tick(self):
        self.ferment.tick()
        self._watch_yaml()
        now = time.time()
        if now - self._last_ocr_stats > 2:
            self._last_ocr_stats = now
            self.ctx["ocr_stats"] = self.ocr.stats()

        frame, _ = self.capture.latest()
        paused = self.capture.paused or self.ctx.get("paused_override")
        self.ctx["paused"] = paused
        self.ctx["foreground"] = self.capture.foreground
        if paused or frame is None:
            self.overlay.set_card(None)
            return

        read_world = self.ferment.needs_scan(self._last_interact_raw)
        snap = perceive(self.ocr, frame, read_world_label=read_world)
        if snap.desired_state() == "IDLE":
            self._last_interact_raw = snap.interact_raw

        prev = self.sm.state
        state, changed = self.sm.update(snap.desired_state())
        self.ctx["state"] = state
        self.ctx["snap"] = snap

        self.autoeat.tick(frame, state)
        self.ctx["auto_eat"] = {
            "enabled": bool(self.ctx.get("auto_eat_enabled")),
            "strength": self.autoeat.last_strength_raw,
            "meal": self.autoeat.last_meal_raw,
            "last_press": self.autoeat.last_press_at,
        }
        self._observe_fishing(frame, state)

        if changed and prev == "FERT_UI":
            ret = self.ferment.on_fert_ui_closed()
            if ret:
                fid, dur = ret
                self.store.add_observation(
                    "fert_start", f"id={fid} duration={dur}")
        if state == "FERT_UI":
            self.ferment.on_fert_ui(snap.fert_duration_s)

        if read_world and (snap.world_fermenting or snap.world_remaining_s is not None):
            self.ferment.calibrate(snap.world_remaining_s, snap.world_fermenting)

        if state == "COOKING_UI":
            match_recipe(snap, self.pool_by_tier)
            show = snap.recipe if (snap.mastered is False and snap.recipe) else None
            if show:
                self.ctx["current_recipe_id"] = show["id"]
            if show is None and snap.mastered is False and snap.dish_raw and not snap.recipe:
                self._save_debug(frame)
        elif state == "COOKING_DETAIL":
            match_recipe_any(snap, self.pool_by_tier)
            show = snap.recipe
            if show:
                self.ctx["current_recipe_id"] = show["id"]
            if show is None and snap.dish_raw:
                self._save_debug(frame, "detail_title")
        else:
            self.ctx["current_recipe_id"] = None
            show = None
        if ctx_preview_id := self.ctx.get("preview_id"):
            rec = self.store.get_recipe(ctx_preview_id)
            if rec:
                show = rec
        self.overlay.set_card(show)

        ring = self.ctx["debug_ring"]
        ring.append({
            "ts": round(time.time(), 1), "state": state, "tier": snap.tier,
            "dish": snap.recipe["name"] if snap.recipe else None,
            "dish_raw": snap.dish_raw, "mastered": snap.mastered,
            "free_raw": snap.free_raw, "interact_raw": snap.interact_raw,
            "detail_label": snap.detail_label_raw,
            "eat_s": self.autoeat.last_strength_raw, "eat_m": self.autoeat.last_meal_raw,
            "errors": snap.errors,
        })
        del ring[:-50]

    # ---------- 钓鱼（二期：半自动小游戏接管；观察模式走主线程被动识别） ----------
    def _observe_fishing(self, frame, state):
        info = self.ctx["fishing"]
        ctl = self.fishing_controller
        if not info.get("enabled"):
            info.update({"substate": None, "view": None, "fish": 0, "fish_best": None,
                         "badge": False, "line": None, "settlement": False,
                         "reticle": None, "reel_active": False})
            return
        if info.get("mode") in ("semi", "full") and ctl is not None \
                and ctl.state != "OFF":
            info.update(ctl.stats())
            return
        if state != "IDLE":
            info.update({"substate": None, "view": None, "fish": 0, "fish_best": None,
                         "badge": False, "line": None, "settlement": False,
                         "reticle": None, "reel_active": False})
            return
        view = self.fishing_vision.view(frame)
        fish = self.fishing_vision.detect_fish(frame)
        if view == "horizon":
            badge, line, reticle = None, self.fishing_vision.line_state(frame), None
        else:
            badge = self.fishing_vision.bite_badge(frame)
            line = None
            reticle = self.fishing_vision.reticle(frame)
        info.update({
            "substate": None,
            "view": view,
            "fish": len(fish),
            "fish_best": max((f["area"] for f in fish), default=None),
            "badge": bool(badge),
            "line": line,
            "settlement": self.fishing_vision.settlement(frame),
            "reticle": bool(reticle),
            "reel_active": False,
        })

    def _worker(self):
        while not self.exit_event.is_set():
            try:
                self._tick()
            except Exception as e:
                self.store.add_observation("worker_error", repr(e))
                time.sleep(1)
            self.exit_event.wait(max(0.01, 1.0 / self.cfg["fps"] - 0.03))

    def _watch_yaml(self):
        now = time.time()
        if now - self._last_yaml_check < 2:
            return
        self._last_yaml_check = now
        if not self.recipes_yaml.exists():
            return
        mtime = self.recipes_yaml.stat().st_mtime
        if mtime != self.store.get_setting("yaml_mtime", 0):
            n = self._load_recipes(force=True)
            self.tray.notify(f"知识库已重载：{n} 条")

    # ---------- 调试图（带上限与 UID 打码） ----------
    def _save_debug(self, frame, roi_name="dish_name"):
        if self.cfg.get("privacy_mode"):
            return
        debug_dir = self.data_dir / "debug"
        debug_dir.mkdir(parents=True, exist_ok=True)
        pngs = sorted(debug_dir.glob("*.png"))
        while len(pngs) > 200:
            pngs.pop(0).unlink()
        import cv2
        from app.vision import roi as roi_mod
        img = roi_mod.crop_bgr(frame, roi_name)
        cv2.imwrite(str(debug_dir / f"{time.strftime('%Y%m%d_%H%M%S')}_dish.png"), img)

    # ---------- 启动 / 退出 ----------
    def run(self):
        _startup_log("run: enter")
        if not self.hotkeys.register(HOTKEY_EDIT, self.cfg["hotkey_edit"]):
            print("警告：纠错热键注册失败（可能被占用）")
        if not self.hotkeys.register(HOTKEY_TOGGLE, self.cfg["hotkey_toggle"]):
            print("警告：显隐热键注册失败（可能被占用）")
        if not self.hotkeys.register(HOTKEY_FISH_STOP, self.cfg["fishing_estop_hotkey"]):
            print("警告：钓鱼急停热键注册失败（可能被占用）")
        _startup_log("run: hotkeys ok")
        self.tray.start()
        _startup_log("run: tray ok")
        self.capture.start()
        _startup_log("run: capture ok")
        self.fishing_controller.start_thread(self.capture)
        threading.Thread(target=self._worker, daemon=True, name="perceive").start()
        threading.Thread(target=self._serve, daemon=True, name="web").start()
        print(f"控制台: http://127.0.0.1:{self.cfg['port']}")
        print(f"热键: {self.cfg['hotkey_edit']} 纠错 / {self.cfg['hotkey_toggle']} 显隐浮层")
        _startup_log("run: entering app.exec")
        self.app.exec()
        _startup_log("run: app.exec returned")
        self._shutdown()

    def _serve(self):
        import uvicorn
        try:
            _startup_log("serve: starting uvicorn")
            uvicorn.run(self.web, host="127.0.0.1", port=int(self.cfg["port"]),
                        log_level="warning")
        except BaseException:
            _startup_log("serve: CRASH\n" + traceback.format_exc())

    def _shutdown(self):
        self.exit_event.set()
        self.fishing_controller.stop_thread()
        self.capture.stop()
        self.hotkeys.unregister_all()
        self.tray.stop()
        self.store.close()


def _integrity_rid() -> int:
    k32 = ctypes.windll.kernel32
    adv = ctypes.windll.advapi32
    h = k32.OpenProcess(0x1000, False, k32.GetCurrentProcessId())
    if not h:
        return 0
    token = wintypes.HANDLE()
    if not adv.OpenProcessToken(wintypes.HANDLE(int(h)), 0x0008, ctypes.byref(token)):
        return 0
    buf = ctypes.create_string_buffer(128)
    sz = wintypes.DWORD()
    if not adv.GetTokenInformation(token, 25, buf, 128, ctypes.byref(sz)):
        return 0
    i = buf.raw.find(b"\x01\x01\x00\x00\x00\x00\x00\x10")
    if i < 0:
        return 0
    return struct.unpack_from("<I", buf.raw, i + 8)[0]


def _relaunch_as_admin() -> None:
    shell32 = ctypes.windll.shell32
    params = subprocess.list2cmdline(sys.argv[1:])
    shell32.ShellExecuteW(None, "runas", sys.executable, params, str(ROOT), 1)
    sys.exit(0)


def main():
    _startup_log("main: entry")
    if _integrity_rid() < 0x3000:
        # 游戏进程为高完整性级别：UIPI 会静默丢弃普通权限进程的 SendInput，
        # 自动吃饭必须提权运行（弹一次 UAC，重启后生效）
        _relaunch_as_admin()
    _startup_log("main: integrity ok")
    ap = argparse.ArgumentParser(description="星布谷地助手")
    ap.add_argument("--data", default=str(ROOT / "data"))
    args = ap.parse_args()
    data_dir = Path(args.data)
    data_dir.mkdir(parents=True, exist_ok=True)
    _startup_log("main: creating Assistant")
    Assistant(data_dir).run()
    _startup_log("main: Assistant.run returned")


if __name__ == "__main__":
    try:
        main()
    except BaseException:
        _startup_log("main: CRASH\n" + traceback.format_exc())
        raise
