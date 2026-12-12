"""钓鱼控制线程（二期：半自动小游戏接管，无导航、无抛竿）。

半自动流程：玩家手动走到岸边抛竿；脚本识别到真咬钩（黄徽章稳定 2 帧）
后接管左键——普通小游戏持续按住直到结算，高级小游戏按「红松白按」循环
（2 帧滞回 + 最小保持 180ms）。结算横幅自动消失，无需按键。

授权边界（详见 app/input.py 与授权记忆）：仅在 钓鱼开关开启 ∧ 模式 semi
∧ 游戏前台 ∧ 未暂停 ∧ 未急停 ∧ 父状态机 IDLE 时注入鼠标左键。
任何违例（急停/前台丢失/父态切换/暂停/禁用）→ 立即 release_all 并 STOPPED，
需手动 start() 复位。二期不移动鼠标、不按键盘。

人工接管检测：按住期间监测物理光标位移（GetCursorPos）。游戏若在进入
收线时重置光标位置，接管判定有 1.5s 宽限期内重锚定。不用 WH_MOUSE_LL
全局钩子（安全红线：不用全局钩子）。
"""
import ctypes
import threading
import time

from .input import Arbiter, Injector
from .vision import roi as roi_mod

# 子状态
OFF = "OFF"
IDLE_READY = "IDLE_READY"        # 已武装：等玩家手动抛竿后的真咬钩
REEL_NORMAL = "REEL_NORMAL"      # 普通：按住左键直到结算（线恒白）
REEL_ADVANCED = "REEL_ADVANCED"  # 高级：红松白按循环
CATCH = "CATCH"                  # 结算横幅出现：记录渔获，等横幅消失
FAIL_RETRY = "FAIL_RETRY"        # 本条失败：attempts 未超限回待机
WAIT_EAT = "WAIT_EAT"            # 力量 0：让位 autoeat，吃完恢复前态
USER_TAKEOVER = "USER_TAKEOVER"  # 玩家物理动鼠标接管：停止，手动复位
STOPPED = "STOPPED"

INJECTING = (REEL_NORMAL, REEL_ADVANCED, CATCH)

REEL_TIMEOUT_S = 60.0       # 收线总超时（安全兜底）
REEL_VIEW_GRACE_S = 2.5     # 接管后镜头俯仰过渡期：俯视帧不判脱钩
WAIT_EAT_NOFOOD_S = 10.0    # 没饭且力量 0 持续此时长 → 停
BADGE_FRAMES = 2            # 咬钩徽章稳定帧数才接管
COLOR_FRAMES = 2            # 线色滞回帧数
MIN_HOLD_S = 0.18           # 按下/松开最小保持（游戏输入轮询约 100ms）
CURSOR_TAKEOVER_PX = 60     # 物理光标位移超过该像素 → 接管判定
CURSOR_GRACE_S = 1.5        # 收线初期光标重锚定宽限期
SETTLE_END_FRAMES = 3       # 结算横幅消失稳定帧数 → 回待机


def _default_cursor():
    p = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(p))
    return (p.x, p.y)


class FishingController:
    def __init__(self, vision, injector, arbiter, store, notify=None,
                 enabled=None, mode=None, paused=None, parent_state=None,
                 strength=None, meal=None, max_attempts=3, fps=8,
                 clock=None, cursor_pos=None, ocr=None):
        self.vision = vision
        self.injector = injector
        self.arbiter = arbiter
        self.store = store
        self.notify = notify or (lambda *a, **k: None)
        self._enabled = enabled or (lambda: False)
        self._mode = mode or (lambda: "observe")
        self._paused = paused or (lambda: False)
        self._parent_state = parent_state or (lambda: "IDLE")
        self._strength = strength or (lambda: None)
        self._meal = meal or (lambda: None)
        self.max_attempts = max_attempts
        self.interval = 1.0 / max(1, fps)
        self._clock = clock or time.time
        self._cursor_pos = cursor_pos or _default_cursor
        self._ocr = ocr
        self._stop_evt = threading.Event()
        self._thread = None
        self.estop_flagged = False
        self._pending_reason = None
        self.reset()

    def reset(self):
        self.state = OFF
        self.attempts = 0
        self.minigame = None
        self.held = False
        self.hold_since = None
        self.line = None
        self.line_prev = None
        self.view = None
        self.badge = False
        self.settlement = False
        self.fish = 0
        self.fish_best = None
        self.reticle = False
        self.last_catch = None
        self.stopped_reason = None
        self.session_id = None
        self.session_catches = 0
        self.session_fails = 0
        self._badge_streak = 0
        self._color_streak = 0
        self._no_food_since = None
        self._reel_start = None
        self._settle_end_streak = 0
        self._cursor_anchor = None
        self._wait_eat_prev = None

    # ---------- 生命周期 ----------
    def start(self, mode="semi"):
        self.reset()
        self.estop_flagged = False
        self._pending_reason = None
        self.state = IDLE_READY
        self.session_id = self.store.start_fishing_session(mode)
        self.store.add_observation("fishing_start", f"mode={mode}")
        if self.notify:
            self.notify(f"钓鱼已启动（{mode}）：真咬钩后自动接管左键")

    def stop(self):
        """网页「停止」：干净停止，需手动复位。"""
        if self._pending_reason is None:
            self._pending_reason = "manual"
        self.estop_flagged = True
        self._release_now()

    def estop(self):
        """急停（热键）：立即释放（≤50ms 直连），次帧落 STOPPED(estop)。"""
        if self._pending_reason is None:
            self._pending_reason = "estop"
        self.estop_flagged = True
        self._release_now()

    def _release_now(self):
        self.injector.release_all()
        self.held = False
        self.arbiter.release("fishing")

    def set_mode(self, mode):
        if mode == "semi":
            if self.state == OFF and self._enabled():
                self.start("semi")
        elif self.state != OFF:
            self._stop_with("disabled")

    def start_thread(self, capture):
        if self._thread and self._thread.is_alive():
            return
        self._stop_evt.clear()
        self._thread = threading.Thread(target=self._loop, args=(capture,),
                                        daemon=True, name="fishing")
        self._thread.start()

    def stop_thread(self):
        self._stop_evt.set()
        if self._thread:
            self._thread.join(timeout=2)
        self._release_now()

    def _loop(self, capture):
        while not self._stop_evt.is_set():
            try:
                frame, _ = capture.latest()
                self.tick(frame)
            except Exception as e:
                self.store.add_observation("fishing_error", repr(e))
            self._stop_evt.wait(self.interval)

    # ---------- 状态机 ----------
    def tick(self, frame, now=None):
        now = now if now is not None else self._clock()
        if frame is None:
            return self.stats()
        self._observe(frame)

        if self.state == OFF:
            return self.stats()
        if self.state in (STOPPED, USER_TAKEOVER):
            return self.stats()
        if self.estop_flagged:
            self._stop_with(self._pending_reason or "estop")
            self._pending_reason = None
            return self.stats()
        if self._paused():
            self._stop_with("foreground")
            return self.stats()
        if self._parent_state() != "IDLE":
            self._stop_with("parent_state")
            return self.stats()
        if not self._enabled() or self._mode() != "semi":
            self._stop_with("disabled")
            return self.stats()

        if self.state == IDLE_READY:
            self._tick_idle_ready(now)
        elif self.state in (REEL_NORMAL, REEL_ADVANCED):
            self._tick_reel(now, frame)
        elif self.state == CATCH:
            self._tick_catch(now)
        elif self.state == WAIT_EAT:
            self._tick_wait_eat(now)
        return self.stats()

    def _tick_idle_ready(self, now):
        if self._strength() == 0:
            self._enter_wait_eat(now, IDLE_READY)
            return
        if self.badge:
            self._badge_streak += 1
            if self._badge_streak >= BADGE_FRAMES:
                self._takeover(now)
        else:
            self._badge_streak = 0

    def _tick_reel(self, now, frame):
        self._update_color_streak()
        if self.settlement:
            self._catch(now, self.minigame or "normal", frame)
            return
        if self._human_moved_cursor(now):
            self._stop_with("user_takeover", state=USER_TAKEOVER)
            return
        if self.view == "overhead":
            # 接管后镜头俯仰到平视约需 1s+：宽限期内俯视帧不判脱钩
            if now - (self._reel_start or now) >= REEL_VIEW_GRACE_S:
                self._fail(now, "reel_lost")
                return
        elif self._reel_timeout(now):
            self._fail(now, "reel_timeout")
            return
        if self._strength() == 0:
            self._enter_wait_eat(now, self.state)
            return
        if self.state == REEL_NORMAL:
            # 线出现红色：升级为高级小游戏（此后按红松白按循环）
            if self.line == "red" and self._color_streak >= COLOR_FRAMES:
                self.state = REEL_ADVANCED
                self.minigame = "advanced"
        else:
            if self.line == "red" and self.held \
                    and self._color_streak >= COLOR_FRAMES \
                    and now - (self.hold_since or now) >= MIN_HOLD_S:
                self.injector.left_up()
                self.held = False
                self.hold_since = now
            elif self.line == "white" and not self.held \
                    and self._color_streak >= COLOR_FRAMES \
                    and now - (self.hold_since or now) >= MIN_HOLD_S:
                self.injector.left_down()
                self.held = True
                self.hold_since = now

    def _tick_catch(self, now):
        if self.settlement:
            self._settle_end_streak = 0
        else:
            self._settle_end_streak += 1
            if self._settle_end_streak >= SETTLE_END_FRAMES:
                self._enter(IDLE_READY)

    def _tick_wait_eat(self, now):
        s, m = self._strength(), self._meal()
        if s is not None and s > 0:
            self._enter(self._wait_eat_prev or IDLE_READY)
        elif m == 0 and s == 0:
            if self._no_food_since is None:
                self._no_food_since = now
            elif now - self._no_food_since >= WAIT_EAT_NOFOOD_S:
                self._stop_with("no_food")
        else:
            self._no_food_since = None

    # ---------- 转移动作 ----------
    def _enter(self, state) -> bool:
        if state in INJECTING and self.state not in INJECTING:
            if not self.arbiter.acquire("fishing", timeout=0):
                return False
        elif state not in INJECTING and self.state in INJECTING:
            self.arbiter.release("fishing")
        self.state = state
        return True

    def _takeover(self, now):
        if not self._enter(REEL_NORMAL):
            return  # autoeat 正在按键，徽章仍在，下一帧重试
        self.minigame = None
        self.attempts += 1
        self.hold_since = now
        self._reel_start = now
        self._settle_end_streak = 0
        self._cursor_anchor = self._cursor_pos()
        self._badge_streak = 0
        self.injector.left_down()
        self.held = True

    def _catch(self, now, minigame, frame):
        if self.held:
            self.injector.left_up()
            self.held = False
        self.minigame = minigame
        self.last_catch = {
            "minigame": minigame,
            "attempts": self.attempts,
            "duration_s": round(now - (self._reel_start or now), 1),
            "fish_name": self._read_fish_name(frame),
        }
        self.attempts = 0
        self.session_catches += 1
        self.store.add_fishing_catch(
            self.session_id, ts=now, fish_name=self.last_catch["fish_name"],
            minigame=minigame, attempts=self.last_catch["attempts"],
            duration_s=self.last_catch["duration_s"], success=True)
        self.store.add_observation(
            "fishing_catch",
            f"{minigame} attempts={self.last_catch['attempts']} "
            f"name={self.last_catch['fish_name']}")
        if self.notify:
            self.notify(f"钓到鱼了（{minigame}）：{self.last_catch['fish_name'] or '未知'}")
        self._enter(CATCH)

    def _fail(self, now, reason):
        if self.held:
            self.injector.left_up()
            self.held = False
        self.session_fails += 1
        self.store.add_fishing_catch(
            self.session_id, ts=now, minigame=self.minigame or "unknown",
            attempts=self.attempts,
            duration_s=round(now - (self._reel_start or now), 1), success=False)
        self.store.add_observation(
            "fishing_fail", f"{reason} attempts={self.attempts}")
        if self.attempts >= self.max_attempts:
            self._stop_with("fail_attempts")
        else:
            self._enter(IDLE_READY)

    def _enter_wait_eat(self, now, prev):
        if self.held:
            self.injector.left_up()
            self.held = False
        self._wait_eat_prev = prev
        self._no_food_since = now
        self._enter(WAIT_EAT)

    def _stop_with(self, reason, state=STOPPED):
        self._release_now()
        self.state = state
        self.stopped_reason = reason
        if self.session_id is not None:
            self.store.end_fishing_session(self.session_id, reason)
            self.session_id = None
        if reason not in ("disabled",):
            if self.notify:
                self.notify(f"钓鱼已停止：{reason}")

    # ---------- 视觉 ----------
    def _observe(self, frame):
        self.view = self.vision.view(frame)
        if self.view == "horizon":
            self.line = self.vision.line_state(frame)
            self.badge = False
            self.reticle = False
        else:
            self.line = None
            self.badge = bool(self.vision.bite_badge(frame))
            self.reticle = bool(self.vision.reticle(frame))
        self.settlement = self.vision.settlement(frame)
        fishes = self.vision.detect_fish(frame)
        self.fish = len(fishes)
        self.fish_best = max((f["area"] for f in fishes), default=None)

    def _read_fish_name(self, frame):
        if self._ocr is None or frame is None:
            return None
        try:
            crop = roi_mod.crop_bgr(frame, "fishing_catch_name")
            out = self._ocr.read_rec(crop)
            return out[0][1] if out else None
        except Exception:
            return None

    # ---------- 辅助 ----------
    def _update_color_streak(self):
        self._color_streak = self._color_streak + 1 if self.line == self.line_prev else 1
        self.line_prev = self.line

    def _reel_timeout(self, now):
        return self._reel_start is not None and now - self._reel_start >= REEL_TIMEOUT_S

    def _human_moved_cursor(self, now):
        try:
            x, y = self._cursor_pos()
        except Exception:
            return False
        if self._cursor_anchor is None:
            self._cursor_anchor = (x, y)
            return False
        ax, ay = self._cursor_anchor
        # 收线初期游戏可能重置光标位置：宽限期内重锚定，不误判接管
        if now - (self._reel_start or now) < CURSOR_GRACE_S:
            self._cursor_anchor = (x, y)
            return False
        return (x - ax) ** 2 + (y - ay) ** 2 >= CURSOR_TAKEOVER_PX ** 2

    def stats(self) -> dict:
        return {
            "substate": self.state,
            "attempts": self.attempts,
            "line": self.line,
            "view": self.view,
            "fish": self.fish,
            "fish_best": self.fish_best,
            "badge": self.badge,
            "settlement": self.settlement,
            "reticle": self.reticle,
            "minigame": self.minigame,
            "last_catch": self.last_catch,
            "stopped_reason": self.stopped_reason,
            "reel_active": self.state in INJECTING,
            "input_owner": self.arbiter.owner(),
            "session_id": self.session_id,
            "session_catches": self.session_catches,
            "session_fails": self.session_fails,
        }
