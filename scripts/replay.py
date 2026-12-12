#!/usr/bin/env python3
"""离线回放 5 张真实截图，断言识别链路。

用法:
    python scripts/replay.py [截图目录]
"""
import sys
from pathlib import Path

import numpy as np
import yaml
from PIL import Image

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.vision.ocr import Ocr
from app.vision.perceive import Snap, match_recipe, match_recipe_any, perceive
import app.autoeat as autoeat_mod
from app.autoeat import AutoEat

CASES = [
    ("烹饪台.png", dict(state="IDLE", interact="烹饪")),
    ("待掌握.png", dict(state="COOKING_UI", tier=("简单", 23, 44), dish="汤汁番茄鱼",
                        mastered=False, slots_locked=True)),
    ("已掌握.png", dict(state="COOKING_UI", tier=("简单", 23, 44), dish="时鱼汤",
                        mastered=True, slots_locked=False)),
    ("配肥过程.png", dict(state="FERT_UI", duration_s=24000, button="开始配肥")),
    ("配肥结束.png", dict(state="IDLE", interact="重新配肥",
                          fermenting=True, remaining_s=23940)),
    ("详情.png", dict(state="COOKING_DETAIL", dish="握鱼大手卷")),
]


def load_png(path: Path) -> np.ndarray:
    arr = np.array(Image.open(path).convert("RGB"))
    bgra = np.zeros((*arr.shape[:2], 4), dtype=np.uint8)
    bgra[..., 2], bgra[..., 1], bgra[..., 0], bgra[..., 3] = (
        arr[..., 0], arr[..., 1], arr[..., 2], 255)
    return bgra


def main():
    shots_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "game_screenshot"
    yaml_path = ROOT / "data" / "recipes.yaml"
    if not yaml_path.exists():
        print("缺少 data/recipes.yaml，先运行 scripts/import_recipes.py")
        return 1
    recipes = yaml.safe_load(yaml_path.read_text(encoding="utf-8"))
    pool_by_tier = {}
    for r in recipes:
        if not r["free_cooking"]:
            pool_by_tier.setdefault(r["tier"], []).append(r)

    ocr = Ocr()
    failures = 0
    for fname, exp in CASES:
        frame = load_png(shots_dir / fname)
        snap: Snap = perceive(ocr, frame, read_world_label=True)
        if snap.desired_state() == "COOKING_DETAIL":
            match_recipe_any(snap, pool_by_tier)
        else:
            match_recipe(snap, pool_by_tier)
        got_dish = snap.recipe["name"] if snap.recipe else None
        checks = [
            ("state", snap.desired_state(), exp["state"]),
        ]
        if "tier" in exp:
            checks.append(("tier", (snap.tier, snap.tier_done, snap.tier_total), exp["tier"]))
        if "dish" in exp:
            checks.append(("dish", got_dish, exp["dish"]))
        if "mastered" in exp:
            checks.append(("mastered", snap.mastered, exp["mastered"]))
        if "slots_locked" in exp:
            checks.append(("slots_locked", snap.slots_locked, exp["slots_locked"]))
        if "duration_s" in exp:
            checks.append(("duration_s", snap.fert_duration_s, exp["duration_s"]))
        if "button" in exp:
            checks.append(("button", exp["button"] in snap.fert_button_raw, True))
        if "interact" in exp:
            checks.append(("interact", exp["interact"] in snap.interact_raw, True))
        if "fermenting" in exp:
            checks.append(("fermenting", snap.world_fermenting, True))
        if "remaining_s" in exp:
            checks.append(("remaining_s", snap.world_remaining_s, exp["remaining_s"]))

        ok = all(got == want for _, got, want in checks)
        status = "PASS" if ok else "FAIL"
        if not ok:
            failures += 1
        print(f"[{status}] {fname}")
        print(f"  state={snap.desired_state()} tier={snap.tier} {snap.tier_done}/{snap.tier_total} "
              f"dish={got_dish}({snap.match_method}) mastered={snap.mastered} slots={snap.slots_raw!r}")
        print(f"  fert_dur={snap.fert_duration_s}s raw={snap.fert_duration_raw!r} "
              f"btn={snap.fert_button_raw!r} qty={snap.fert_quantity_raw!r}")
        print(f"  interact={snap.interact_raw!r} free={snap.free_raw!r}")
        print(f"  world fermenting={snap.world_fermenting} "
              f"remaining={snap.world_remaining_s}s raw={snap.world_label_raw!r}")
        for name, got, want in checks:
            if got != want:
                print(f"    ✗ {name}: got {got!r} want {want!r}")

    print(f"\n{failures} 失败 / {len(CASES)} 用例")
    failures += check_autoeat(shots_dir, ocr)
    failures += check_fishing()
    return 1 if failures else 0


def check_autoeat(shots_dir: Path, ocr: Ocr) -> int:
    """自动吃饭离线验证：真实截图 + 伪按键/伪时钟，绝不发送真实按键。"""
    if not (shots_dir / "力量.png").exists() or not (shots_dir / "力量0.png").exists():
        print("跳过自动吃饭用例（缺少 力量.png / 力量0.png）")
        return 0
    pressed = []
    records = []

    class FakeTime:
        t = 1000.0

        def time(self):
            FakeTime.t += 0.5
            return FakeTime.t

        def sleep(self, _s):
            pass

    class StubStore:
        def add_observation(self, k, v):
            records.append((k, v))

    autoeat_mod.time = FakeTime()
    autoeat_mod.send_z = lambda: pressed.append(1) or True
    ok = True

    # 1) 力量4饭7：不按键
    eat = AutoEat(ocr, store=StubStore(), enabled=lambda: True, frames=3, cooldown_s=5.0)
    for _ in range(4):
        eat.tick(load_png(shots_dir / "力量.png"), "IDLE")
    if pressed or eat.last_strength_raw != "4" or eat.last_meal_raw != "7":
        ok = False
        print(f"    ✗ 力量4饭7误按: s={eat.last_strength_raw!r} m={eat.last_meal_raw!r} pressed={len(pressed)}")

    # 2) 力量0饭6：武装 3 帧 + 2.5s 兜底按 Z，随后读到力量4 → 验证成功
    for _ in range(8):
        eat.tick(load_png(shots_dir / "力量0.png"), "IDLE")
    if len(pressed) != 1:
        ok = False
        print(f"    ✗ 力量0兜底应按1次: pressed={len(pressed)}")
    eat.tick(load_png(shots_dir / "力量.png"), "IDLE")
    if not any("验证成功" in v for _, v in records):
        ok = False
        print(f"    ✗ 未记录验证成功: {records}")

    # 3) 力量0 持续：验证窗口 3s 内仍 0 → 记失败 → 冷却后无条件重试（力量条消失也按）
    pressed2 = []
    rec2 = []

    class StubStore2:
        def add_observation(self, k, v):
            rec2.append((k, v))

    autoeat_mod.send_z = lambda: pressed2.append(1) or True
    eat2 = AutoEat(ocr, store=StubStore2(), enabled=lambda: True, frames=3, cooldown_s=5.0)
    zero = load_png(shots_dir / "力量0.png")
    idle = load_png(shots_dir / "烹饪台.png")   # 无力量/饭 UI → 读空，模拟角色空闲
    for _ in range(8):
        eat2.tick(zero, "IDLE")     # 兜底按第 1 次
    for _ in range(6):
        eat2.tick(zero, "IDLE")     # 验证窗口 3s 仍 0 → 失败标记
    if not any("验证未恢复" in v for _, v in rec2):
        ok = False
        print(f"    ✗ 未记录验证失败: {rec2}")
    for _ in range(4):
        eat2.tick(zero, "IDLE")     # 冷却 5s 内不按
    for _ in range(20):
        eat2.tick(idle, "IDLE")     # 冷却一到就重试，力量条消失也按，共 3 次重试
    if len(pressed2) != 4:
        ok = False
        print(f"    ✗ 验证失败后应重试至 4 次(1+3): pressed={len(pressed2)} rec={[v for _, v in rec2]}")

    # 3.5) 重试前力量已恢复：取消重试，不再按键
    pressed3 = []
    rec3 = []

    class StubStore3:
        def add_observation(self, k, v):
            rec3.append((k, v))

    autoeat_mod.send_z = lambda: pressed3.append(1) or True
    eat3 = AutoEat(ocr, store=StubStore3(), enabled=lambda: True, frames=3, cooldown_s=5.0)
    for _ in range(8):
        eat3.tick(zero, "IDLE")     # 按第 1 次
    for _ in range(6):
        eat3.tick(zero, "IDLE")     # 验证失败
    for _ in range(4):
        eat3.tick(load_png(shots_dir / "力量.png"), "IDLE")  # 冷却到，但力量已恢复
    if len(pressed3) != 1:
        ok = False
        print(f"    ✗ 力量恢复后仍重试按键: pressed={len(pressed3)}")
    if not any("取消重试" in v for _, v in rec3):
        ok = False
        print(f"    ✗ 未记录取消重试: {rec3}")

    # 4) 烹饪台画面：不读力量/饭
    for _ in range(3):
        eat2.tick(load_png(shots_dir / "烹饪台.png"), "IDLE")
    if eat2.last_strength_raw != "" or eat2.last_meal_raw != "":
        ok = False
        print(f"    ✗ 无力量UI误读: s={eat2.last_strength_raw!r} m={eat2.last_meal_raw!r}")

    print(f"[{'PASS' if ok else 'FAIL'}] 自动吃饭离线（不误按/兜底按/验证重试/力量恢复取消/无UI不读）")
    return 0 if ok else 1


def check_fishing() -> int:
    """钓鱼控制器离线验证：伪时钟+伪注入+伪视觉+伪存储，绝不发送真实输入。

    覆盖计划验收点：高级红→松/白→按（最小保持≥180ms）、普通持续按住、
    失败重试→超限停止、力量0让位→没饭停止、急停/前台丢失/父态切换/物理
    光标接管全部 release、Arbiter 互斥、会话/渔获入库。
    """
    from app.fishing import FishingController
    from app.input import Arbiter

    class Clock:
        def __init__(self):
            self.t = 0.0

        def time(self):
            return self.t

        def advance(self, dt):
            self.t += dt

    class StubVision:
        def __init__(self):
            self.cur_view = "overhead"
            self.badge = False
            self.line = None
            self.settle = False

        def view(self, frame):
            return self.cur_view

        def detect_fish(self, frame):
            return []

        def bite_badge(self, frame):
            return (10, 10, 60, 60) if self.badge else None

        def line_state(self, frame):
            return self.line

        def settlement(self, frame):
            return self.settle

        def reticle(self, frame):
            return None

    class StubInjector:
        def __init__(self, clock):
            self.clock = clock
            self.events = []
            self.left_held = False
            self.release_count = 0

        def _ev(self, op):
            self.events.append((round(self.clock.time(), 1), op))

        def left_down(self):
            if not self.left_held:
                self._ev("down")
            self.left_held = True
            return True

        def left_up(self):
            if self.left_held:
                self._ev("up")
            self.left_held = False
            return True

        def release_all(self):
            self.release_count += 1
            if self.left_held:
                self._ev("up")
            self.left_held = False

        def key_down(self, s):
            return True

        def key_up(self, s):
            return True

        def key_tap(self, s, hold_ms=180):
            return True

        def move_absolute(self, x, y):
            return True

        def move_relative(self, dx, dy):
            return True

    class StubStore:
        def __init__(self):
            self.obs = []
            self.catches = []
            self.started = 0
            self.ended = []

        def add_observation(self, k, v):
            self.obs.append((k, v))

        def start_fishing_session(self, mode):
            self.started += 1
            return self.started

        def end_fishing_session(self, sid, reason):
            self.ended.append((sid, reason))

        def add_fishing_catch(self, sid, **kw):
            self.catches.append(kw)

    frame = object()
    ok = True

    def fail(msg):
        nonlocal ok
        ok = False
        print(f"    ✗ {msg}")

    def build(clock, vis, inj, store, **over):
        kw = dict(vision=vis, injector=inj, arbiter=Arbiter(), store=store,
                  enabled=lambda: True, mode=lambda: "semi", paused=lambda: False,
                  parent_state=lambda: "IDLE", strength=lambda: None, meal=lambda: None,
                  max_attempts=3, fps=8, clock=clock.time,
                  cursor_pos=lambda: (500, 500), ocr=None)
        kw.update(over)
        return FishingController(**kw)

    def run(ctl, clock, n=1):
        for _ in range(n):
            clock.advance(0.2)
            ctl.tick(frame)

    def bite_sequence(ctl, clock, vis):
        vis.cur_view = "overhead"
        vis.badge = True
        vis.settle = False
        run(ctl, clock, 2)   # 徽章稳定 2 帧 → 接管

    # ---- 1) 高级小游戏：红→松 / 白→按，最小保持≥180ms，结算记录 ----
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store)
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    if ctl.state != "REEL_NORMAL" or inj.events != [(0.4, "down")]:
        fail(f"高级用例接管失败: state={ctl.state} events={inj.events}")
    vis.cur_view = "horizon"
    vis.badge = False
    vis.line = "white"
    run(ctl, clock, 3)
    vis.line = "red"
    run(ctl, clock, 3)      # 红 2 帧→升高级，第 3 帧松
    vis.line = "white"
    run(ctl, clock, 2)      # 白 2 帧→按
    vis.line = "red"
    run(ctl, clock, 2)      # 红 2 帧→松
    if ctl.state != "REEL_ADVANCED" or ctl.minigame != "advanced":
        fail(f"高级用例未升级: state={ctl.state} minigame={ctl.minigame}")
    if inj.events != [(0.4, "down"), (1.6, "up"), (2.0, "down"), (2.4, "up")]:
        fail(f"高级用例节奏不对: events={inj.events}")
    for (t1, op1), (t2, op2) in zip(inj.events, inj.events[1:]):
        if t2 - t1 < 0.18:
            fail(f"最小保持不足: {t2 - t1}s @ {inj.events}")
    vis.settle = True
    run(ctl, clock, 1)      # 结算 → 松+记录
    vis.settle = False
    run(ctl, clock, 3)      # 横幅消失稳定 3 帧 → 回待机
    if ctl.state != "IDLE_READY" or ctl.attempts != 0:
        fail(f"高级用例未回待机: state={ctl.state} attempts={ctl.attempts}")
    if not store.catches or not store.catches[-1]["success"] or \
            store.catches[-1]["minigame"] != "advanced":
        fail(f"高级用例渔获未记录: {store.catches}")

    # ---- 2) 普通小游戏：持续按住直到结算 ----
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store)
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    vis.cur_view = "horizon"
    vis.badge = False
    vis.line = "white"
    run(ctl, clock, 6)      # 线恒白：保持按住，无松按事件
    if len(inj.events) != 1 or inj.events[0][1] != "down":
        fail(f"普通用例中途松按: events={inj.events}")
    vis.settle = True
    run(ctl, clock, 1)
    if ctl.minigame != "normal" or not store.catches[-1]["success"]:
        fail(f"普通用例结算类型错: minigame={ctl.minigame} catches={store.catches}")
    vis.settle = False
    run(ctl, clock, 3)
    if ctl.state != "IDLE_READY":
        fail(f"普通用例未回待机: state={ctl.state}")

    # ---- 3) 失败重试：同鱼 3 次失败 → STOPPED(fail_attempts) ----
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store)
    ctl.start("semi")
    for i in range(3):
        bite_sequence(ctl, clock, vis)
        vis.cur_view = "horizon"
        vis.badge = False
        vis.line = "white"
        run(ctl, clock, 2)
        vis.cur_view = "overhead"
        vis.line = None
        clock.advance(3.0)  # 越过镜头过渡宽限期 → 脱钩
        run(ctl, clock, 1)
        if i < 2 and ctl.state != "IDLE_READY":
            fail(f"失败第{i+1}次未回待机: state={ctl.state}")
    if ctl.state != "STOPPED" or ctl.stopped_reason != "fail_attempts":
        fail(f"3 次失败未停止: state={ctl.state} reason={ctl.stopped_reason}")
    if inj.release_count < 1 or store.ended[-1][1] != "fail_attempts":
        fail(f"失败停止未释放/未结会话: rel={inj.release_count} ended={store.ended}")
    if len([c for c in store.catches if not c["success"]]) != 3:
        fail(f"失败渔获记录数不对: {store.catches}")

    # ---- 4) 急停：立即释放 + STOPPED(estop) ----
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store)
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    vis.cur_view = "horizon"
    vis.badge = False
    vis.line = "white"
    run(ctl, clock, 1)
    ctl.estop()
    if inj.release_count < 1 or inj.left_held:
        fail(f"急停未立即释放: rel={inj.release_count} held={inj.left_held}")
    run(ctl, clock, 1)
    if ctl.state != "STOPPED" or ctl.stopped_reason != "estop":
        fail(f"急停落状态错: state={ctl.state} reason={ctl.stopped_reason}")

    # ---- 5) 前台丢失：STOPPED(foreground) + 释放 ----
    flags = {"p": False}
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store, paused=lambda: flags["p"])
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    flags["p"] = True
    run(ctl, clock, 1)
    if ctl.state != "STOPPED" or ctl.stopped_reason != "foreground" or inj.release_count < 1:
        fail(f"前台丢失处理错: state={ctl.state} reason={ctl.stopped_reason} rel={inj.release_count}")

    # ---- 6) 父态切换：STOPPED(parent_state) + 释放 ----
    flags = {"s": "IDLE"}
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store, parent_state=lambda: flags["s"])
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    flags["s"] = "COOKING_UI"
    run(ctl, clock, 1)
    if ctl.state != "STOPPED" or ctl.stopped_reason != "parent_state" or inj.release_count < 1:
        fail(f"父态切换处理错: state={ctl.state} reason={ctl.stopped_reason} rel={inj.release_count}")

    # ---- 7) 力量 0：让位 WAIT_EAT → 恢复；没饭持续 → STOPPED(no_food) ----
    vals = {"s": None, "m": None}
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store, strength=lambda: vals["s"], meal=lambda: vals["m"])
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    vis.cur_view = "horizon"
    vis.badge = False
    vis.line = "white"
    vals["s"] = 0
    run(ctl, clock, 1)
    if ctl.state != "WAIT_EAT" or inj.left_held:
        fail(f"力量0未让位: state={ctl.state} held={inj.left_held}")
    vals["s"] = 5
    run(ctl, clock, 1)
    if ctl.state != "REEL_NORMAL":
        fail(f"力量恢复未回到收线: state={ctl.state}")
    vals["s"] = 0
    vals["m"] = 0
    run(ctl, clock, 1)
    if ctl.state != "WAIT_EAT":
        fail(f"没饭力量0未进 WAIT_EAT: state={ctl.state}")
    clock.advance(10.2)
    run(ctl, clock, 1)
    if ctl.state != "STOPPED" or ctl.stopped_reason != "no_food":
        fail(f"没饭未停止: state={ctl.state} reason={ctl.stopped_reason}")

    # ---- 8) 物理光标移动：USER_TAKEOVER + 释放（宽限期内重锚定不误判） ----
    cur = [500, 500]
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    ctl = build(clock, vis, inj, store, cursor_pos=lambda: (cur[0], cur[1]))
    ctl.start("semi")
    bite_sequence(ctl, clock, vis)
    vis.cur_view = "horizon"
    vis.badge = False
    vis.line = "white"
    cur[0] = 600            # 宽限期内大位移：重锚定，不判接管
    run(ctl, clock, 1)
    if ctl.state != "REEL_NORMAL":
        fail(f"宽限期光标重锚定误判: state={ctl.state}")
    clock.advance(2.0)      # 越过 1.5s 宽限期
    cur[0] = 680            # 再移 80px
    run(ctl, clock, 1)
    if ctl.state != "USER_TAKEOVER" or inj.release_count < 1 or inj.left_held:
        fail(f"物理接管未触发: state={ctl.state} rel={inj.release_count} held={inj.left_held}")

    # ---- 9) Arbiter 互斥：autoeat 持锁时接管失败，释放后重试成功 ----
    clock, vis, inj, store = Clock(), StubVision(), StubInjector(Clock()), StubStore()
    inj.clock = clock
    arb = Arbiter()
    ctl = build(clock, vis, inj, store)
    ctl.arbiter = arb
    ctl.start("semi")
    arb.acquire("autoeat")
    bite_sequence(ctl, clock, vis)
    if ctl.state != "IDLE_READY" or inj.events:
        fail(f"持锁时仍接管: state={ctl.state} events={inj.events}")
    arb.release("autoeat")
    run(ctl, clock, 1)
    if ctl.state != "REEL_NORMAL" or inj.events != [(round(clock.t, 1), "down")]:
        fail(f"释放后未接管: state={ctl.state} events={inj.events}")

    # ---- 10) autoeat 侧互斥：fishing 持锁时 _press 拒绝且不发真实键 ----
    from app.autoeat import AutoEat
    arb2 = Arbiter()
    arb2.acquire("fishing")
    eat = AutoEat(ocr=None, store=StubStore(), enabled=lambda: True, arbiter=arb2)
    if eat._press(0.0, 3) is not False:
        fail("fishing 持锁时 autoeat._press 未拒绝")
    arb2.release("fishing")

    print(f"[{'PASS' if ok else 'FAIL'}] 钓鱼控制器离线（高级节奏/普通按住/失败/急停/前台/父态/"
          f"力量让位/光标接管/互斥）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
