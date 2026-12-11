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
    return 1 if failures else 0


def check_autoeat(shots_dir: Path, ocr: Ocr) -> int:
    """自动吃饭离线验证：真实截图 + 伪按键函数，绝不发送真实按键。"""
    if not (shots_dir / "力量.png").exists() or not (shots_dir / "力量0.png").exists():
        print("跳过自动吃饭用例（缺少 力量.png / 力量0.png）")
        return 0
    pressed = []
    autoeat_mod.send_z = lambda: pressed.append(1)

    class StubStore:
        def add_observation(self, k, v):
            pass

    eat = AutoEat(ocr, store=StubStore(), enabled=lambda: True, frames=3, cooldown_s=0.1)
    for _ in range(4):
        eat.tick(load_png(shots_dir / "力量.png"), "IDLE")
    ok = not pressed and eat.last_strength_raw == "4" and eat.last_meal_raw == "7"
    if not ok:
        print(f"    ✗ 力量4饭7误按: strength={eat.last_strength_raw!r} meal={eat.last_meal_raw!r} pressed={len(pressed)}")
    eat._last_press = 0.0
    for _ in range(6):
        eat.tick(load_png(shots_dir / "力量0.png"), "IDLE")
    ok = ok and len(pressed) == 1
    if len(pressed) != 1:
        print(f"    ✗ 力量0饭6按键次数: pressed={len(pressed)}")
    for _ in range(4):
        eat.tick(load_png(shots_dir / "烹饪台.png"), "IDLE")
    ok = ok and eat.last_strength_raw == "" and eat.last_meal_raw == ""
    if not ok:
        print(f"    ✗ 无力量UI误读: strength={eat.last_strength_raw!r} meal={eat.last_meal_raw!r}")
    print(f"[{'PASS' if ok else 'FAIL'}] 自动吃饭离线（力量4/7不按，力量0/6按1次，烹饪台不读）")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
