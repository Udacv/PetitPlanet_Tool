"""离线回放断言：对素材抽帧跑钓鱼检测器，全部 PASS 即一期视觉验收达标。

真实按键零注入（本脚本只做视觉判定）。

用法：python scripts/replay_fishing.py [--frames DIR]
"""
import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.vision.fishing import FishingVision

FRAMES = ROOT / ".tmp" / "fishing_frames"
SHOTS = ROOT / "game_screenshot"

RESULTS = []


def check(name, cond, detail=""):
    RESULTS.append((name, bool(cond), detail))
    mark = "PASS" if cond else "FAIL"
    print(f"[{mark}] {name} {detail}")


def load(path: Path) -> np.ndarray:
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def main(frames_dir):
    vision = FishingVision(ROOT / "data" / "fishing")
    f = lambda n: load(frames_dir / n)

    # ---- 视图判定 ----
    check("view: 收线红(f_0063)=horizon", vision.view(f("f_0063.png")) == "horizon")
    check("view: 等待(f_0060)=overhead", vision.view(f("f_0060.png")) == "overhead")
    check("view: 结算(f_0027)=overhead", vision.view(f("f_0027.png")) == "overhead")
    check("view: 收线白(f_0064)=horizon", vision.view(f("f_0064.png")) == "horizon")

    # ---- 鱼线三态（收线段）----
    check("line: f_0063=red", vision.line_state(f("f_0063.png")) == "red")
    check("line: f_0067=red", vision.line_state(f("f_0067.png")) == "red")
    check("line: f_0070=red", vision.line_state(f("f_0070.png")) == "red")
    check("line: f_0064=white", vision.line_state(f("f_0064.png")) == "white")
    check("line: f_0068=white", vision.line_state(f("f_0068.png")) == "white")
    check("line: f_0071=white", vision.line_state(f("f_0071.png")) == "white")
    check("line: f_0066=yellow", vision.line_state(f("f_0066.png")) == "yellow")
    check("line: f_0069=yellow", vision.line_state(f("f_0069.png")) == "yellow")
    check("line: 普通收线 f_0045=white", vision.line_state(f("f_0045.png")) == "white")

    # ---- 咬钩徽章 ----
    check("badge: f_0060 检出", vision.bite_badge(f("f_0060.png")) is not None)
    for i in range(8, 15):
        check(f"badge: f_{i:04d} 无误报", vision.bite_badge(f(f"f_{i:04d}.png")) is None)

    # ---- 结算横幅 ----
    check("settle: f_0027 检出", vision.settlement(f("f_0027.png")))
    check("settle: f_0046 检出", vision.settlement(f("f_0046.png")))
    check("settle: f_0026 无", not vision.settlement(f("f_0026.png")))
    check("settle: 收线 f_0063 无(防角色误报)", not vision.settlement(f("f_0063.png")))

    # ---- 鱼检出（静态三图）----
    for sz, name in (("大", "海里大型鱼.png"), ("中", "海里中型鱼.png"),
                     ("小", "海里小型鱼.png")):
        fish = vision.detect_fish(load(SHOTS / name))
        check(f"fish: {name} 检出≥1", len(fish) >= 1, detail=str(fish[:3]))

    # ---- 落点 reticle ----
    check("reticle: f_0006 检出", vision.reticle(f("f_0006.png")) is not None)

    fails = [r for r in RESULTS if not r[1]]
    print(f"\n{len(RESULTS) - len(fails)}/{len(RESULTS)} PASS")
    if fails:
        print("失败项：")
        for name, _, detail in fails:
            print(f"  - {name} {detail}")
        return 1
    print("全部通过")
    return 0


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--frames", default=str(FRAMES))
    args = ap.parse_args()
    sys.exit(main(Path(args.frames)))
