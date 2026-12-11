#!/usr/bin/env python3
"""P0 截屏可行性：mss 抓屏耗时 + 非黑屏判定 + 前台窗口检测。

用法:
    python scripts/spike_capture.py [游戏窗口标题关键字，默认"星布谷地"]
"""
import sys
import time
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.capture import Capture


def main():
    keyword = sys.argv[1] if len(sys.argv) > 1 else "星布谷地"
    cap = Capture(title_keyword=keyword)
    print(f"标题关键字: {keyword!r}  主显示器: {cap._mon}")
    ok_frames = 0
    total_ms = 0.0
    for i in range(10):
        if not cap.is_game_foreground():
            fg = cap.foreground
            print(f"[{i:2d}] 非游戏前台 title={fg['title']!r} rect={fg['rect']} 等待中…")
            time.sleep(1)
            continue
        cap._grab()
        frame, ts = cap.latest()
        total_ms += cap.grab_ms
        good = cap.frame_ok(frame)
        ok_frames += 1 if good else 0
        print(f"[{i:2d}] grab={cap.grab_ms:6.1f}ms  shape={frame.shape}  "
              f"frame_ok={good}  title={cap.foreground['title']!r}")
        time.sleep(0.3)
    print(f"\n有效帧 {ok_frames}/10，平均抓屏 {total_ms / max(1, ok_frames):.1f}ms")
    print("判据：游戏前台时帧非黑屏即 mss 方案成立（P0 通过）。")


if __name__ == "__main__":
    main()
