"""钓鱼视觉标定：从素材抽帧提取模板 + 单帧检测器巡检。

用法：
  python scripts/calibrate_fishing.py --extract-templates   # 素材抽帧 → data/fishing/templates/
  python scripts/calibrate_fishing.py --inspect 帧图.png [更多帧...]   # 打印检测结果并存标注图
"""
import argparse
import sys
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.vision import cvdet
from app.vision.fishing import FishingVision

# 素材源（含中文路径，cv2.imread 不支持 → imdecode）
TMP_FRAMES = ROOT / ".tmp" / "fishing_frames"
SHOTS = ROOT / "game_screenshot"


def load(path: Path) -> np.ndarray:
    return cv2.imdecode(np.fromfile(str(path), dtype=np.uint8), cv2.IMREAD_COLOR)


def save(path: Path, img: np.ndarray):
    ok, buf = cv2.imencode(".png", img)
    if not ok:
        raise RuntimeError(f"encode failed: {path}")
    buf.tofile(str(path))


def crop(frame, rect, margin=12):
    x0, y0, x1, y1 = rect
    x0, y0 = max(0, x0 - margin), max(0, y0 - margin)
    x1, y1 = min(frame.shape[1], x1 + margin), min(frame.shape[0], y1 + margin)
    return frame[y0:y1, x0:x1]


def extract_templates():
    tdir = ROOT / "data" / "fishing" / "templates"
    tdir.mkdir(parents=True, exist_ok=True)

    f0060 = load(TMP_FRAMES / "f_0060.png")
    save(tdir / "bite_badge.png", crop(f0060, (1088, 426, 1200, 546)))
    print("bite_badge.png <- f_0060 (1088,426)-(1200,546)")

    f0006 = load(TMP_FRAMES / "f_0006.png")
    save(tdir / "reticle.png", crop(f0006, (824, 363, 958, 470)))
    print("reticle.png <- f_0006 (824,363)-(958,470)")

    big = load(SHOTS / "海里大型鱼.png")
    save(tdir / "fish_big.png", crop(big, (1032, 255, 1115, 350)))
    print("fish_big.png <- 海里大型鱼.png (1032,255)-(1115,350)")

    vision = FishingVision(ROOT / "data" / "fishing")
    for i, fname in enumerate(("f_0005.png", "f_0053.png"), start=1):
        frame = load(TMP_FRAMES / fname)
        fish = vision.detect_fish(frame)
        if not fish:
            print(f"WARN: {fname} 未检出鱼 blob，跳过模板提取")
            continue
        best = max(fish, key=lambda f: f["area"])
        rect = (best["x"], best["y"], best["x"] + best["w"], best["y"] + best["h"])
        save(tdir / f"fish_vid_{i}.png", crop(frame, rect, margin=8))
        print(f"fish_vid_{i}.png <- {fname} blob {rect}")


def inspect(paths):
    vision = FishingVision(ROOT / "data" / "fishing")
    for p in paths:
        frame = load(Path(p))
        print(f"--- {p} ---")
        print(f"  view: {vision.view(frame)}")
        print(f"  line_state: {vision.line_state(frame)}")
        print(f"  bite_badge: {vision.bite_badge(frame)}")
        print(f"  settlement: {vision.settlement(frame)}")
        fish = vision.detect_fish(frame)
        print(f"  fish: {fish}")
        print(f"  reticle: {vision.reticle(frame)}")
        out = frame.copy()
        for f in fish:
            cv2.rectangle(out, (f["x"], f["y"]), (f["x"] + f["w"], f["y"] + f["h"]),
                          (0, 255, 255), 2)
        badge = vision.bite_badge(frame)
        if badge:
            x, y, w, h = badge
            cv2.rectangle(out, (x, y), (x + w, y + h), (0, 0, 255), 2)
        ret = vision.reticle(frame)
        if ret:
            x, y, w, h = ret
            cv2.rectangle(out, (x, y), (x + w, y + h), (255, 0, 0), 2)
        out_path = Path(p).with_name(Path(p).stem + "_annotated.png")
        cv2.imwrite(str(out_path), out)
        print(f"  annotated -> {out_path}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--extract-templates", action="store_true")
    ap.add_argument("--inspect", nargs="+", metavar="IMG")
    args = ap.parse_args()
    if args.extract_templates:
        extract_templates()
    elif args.inspect:
        inspect(args.inspect)
    else:
        ap.print_help()
