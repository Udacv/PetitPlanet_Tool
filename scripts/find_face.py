"""深蓝帽子 + 黄色星星定位，脸在帽檐下方。"""
import sys
import time

import numpy as np

sys.path.insert(0, r"E:\PetitPlanet_Tool")
from app.capture import Capture

cap = Capture("星布谷地", 5)
cap.start()
time.sleep(2)

hat_masks, star_masks = [], []
for _ in range(6):
    frame, _ = cap.latest()
    if frame is None:
        continue
    rgb = frame[..., :3].astype(np.int32)
    r, g, b = rgb[..., 0], rgb[..., 1], rgb[..., 2]
    hat_masks.append((b > 110) & (b < 230) & (r < 110) & (g < 115) & (b > r + 30))
    star_masks.append((r > 220) & (g > 180) & (b < 130))
    time.sleep(0.3)
cap.stop()
if not hat_masks:
    print("NO FRAME")
    sys.exit(1)

def region(masks, x0, x1, y0, y1):
    m = np.zeros_like(masks[0])
    for x in masks:
        m |= x
    ys, xs = np.nonzero(m[y0:y1, x0:x1])
    if len(xs) == 0:
        return None
    return (x0 + int(xs.min()), x0 + int(xs.max()), y0 + int(ys.min()), y0 + int(ys.max()), len(xs))

for name, masks, box in (("hat", hat_masks, (1100, 1650, 140, 760)),
                          ("star", star_masks, (1100, 1650, 140, 600))):
    r = region(masks, *box)
    print(name, "->", r if r else "none")
