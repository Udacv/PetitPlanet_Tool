"""三期路径录制：用户沿海岸手动走一圈，脚本只读键盘状态记录时间线（零注入）。

用法 A（控制台，游戏前台，角色站岸边起点）：
    .venv\\Scripts\\python.exe scripts/record_route.py [--out data/fishing/route.json]
                                                     [--fps 10] [--name 默认环岛]
回车开始录制 → 沿海岸走一整圈回到起点 → 回车停止（Ctrl+C 也可）。
用法 B（网页「录制路线」按钮启动）：无控制台时 5 秒倒计时后自动开始，
由 --stop-file 标记文件停止。按住 WASD 的时间线按段压缩写入 route.json
（每 0.5s 增量落盘，强杀也不丢）。
"""
import argparse
import ctypes
import json
import msvcrt
import sys
import time
from pathlib import Path

VKS = {0x57: "w", 0x41: "a", 0x53: "s", 0x44: "d"}
user32 = ctypes.windll.user32


def read_keys():
    return [k for vk, k in VKS.items() if user32.GetAsyncKeyState(vk) & 0x8000]


def enter_pressed():
    while msvcrt.kbhit():
        if msvcrt.getch() in (b"\r", b"\n"):
            return True
    return False


def stop_requested(stop_file):
    return bool(stop_file) and Path(stop_file).exists()


def collapse(samples, eps=0.1):
    """[(t, key)] 时间线 → [(key, dur)] 段，短于 eps 的段并入前段。"""
    steps = []
    for t, key in samples:
        if steps and steps[-1][0] == key:
            steps[-1][2] = t
        else:
            steps.append([key, t, t])
    out = []
    for key, t0, t1 in steps:
        if key is None:
            continue
        dur = t1 - t0
        if out and out[-1][0] == key:
            out[-1][1] += dur
        elif dur >= eps:
            out.append([key, round(dur, 2)])
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="data/fishing/route.json")
    ap.add_argument("--fps", type=int, default=10)
    ap.add_argument("--name", default="默认环岛")
    ap.add_argument("--stop-file", default="",
                    help="存在该标记文件即停止（网页按钮启动时用）")
    args = ap.parse_args()
    out = Path(args.out)
    stop_file = args.stop_file or None
    interval = 1.0 / max(1, args.fps)

    if stop_file:
        try:
            Path(stop_file).unlink(missing_ok=True)
        except Exception:
            pass
        if sys.stdin is None:
            print(f"5 秒后自动开始录制（网页启动），创建 {stop_file} 即停止。")
            time.sleep(5)
        else:
            print("回车开始录制（创建标记文件即停止）。")
            input()
    else:
        print("回车开始录制，再按回车停止（Ctrl+C 也可，已录部分会保留）。")
        input()
    print("录制中……沿海岸走一整圈回到起点后回车。")
    t0 = time.perf_counter()
    samples = []  # [(相对秒, key|None)]
    try:
        while True:
            if stop_requested(stop_file) or enter_pressed():
                break
            t = time.perf_counter() - t0
            keys = read_keys()
            samples.append((round(t, 2), keys[0] if len(keys) == 1 else None))
            steps = collapse(samples)
            route = {"name": args.name, "fps": args.fps, "loop": True,
                     "steps": [{"hold": k, "dur": d} for k, d in steps]}
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(route, ensure_ascii=False, indent=2),
                           encoding="utf-8")
            time.sleep(interval)
    except KeyboardInterrupt:
        pass
    total = sum(d for _, d in steps)
    print(f"已保存 {out}：{len(steps)} 段，总时长 {total:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
