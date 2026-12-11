#!/usr/bin/env python3
"""生成托盘图标 data/icon.ico（多尺寸）。"""
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]


def make(size):
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([2, 2, size - 3, size - 3], radius=size // 4,
                        fill=(36, 42, 64, 255))
    try:
        font = ImageFont.truetype("msyh.ttc", int(size * 0.58))
    except OSError:
        font = ImageFont.load_default()
    text = "谷"
    box = d.textbbox((0, 0), text, font=font)
    w, h = box[2] - box[0], box[3] - box[1]
    d.text(((size - w) / 2 - box[0], (size - h) / 2 - box[1]), text,
           font=font, fill=(255, 209, 138, 255))
    return img


def main():
    out = ROOT / "data" / "icon.ico"
    out.parent.mkdir(parents=True, exist_ok=True)
    make(256).save(out, sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (256, 256)])
    print(f"写入 {out}")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
