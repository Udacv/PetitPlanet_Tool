"""cv2 视觉原语：多尺度模板匹配 / 颜色掩码 / 连通域 / 帧差。

所有输入为 BGR（或 BGRA）numpy 帧；阈值与区域统一放 data/fishing/calib.json。
"""
import cv2
import numpy as np


def match_multiscale(img_bgr, tpl_bgr, scales=(0.6, 0.8, 1.0, 1.2, 1.4),
                     threshold=0.75):
    """TM_CCOEFF_NORMED 多尺度匹配（对光照变化不敏感），返回 (x,y,w,h,conf) 或 None。"""
    if img_bgr is None or tpl_bgr is None:
        return None
    h, w = tpl_bgr.shape[:2]
    ih, iw = img_bgr.shape[:2]
    best = None
    for s in scales:
        th, tw = max(8, int(h * s)), max(8, int(w * s))
        if th > ih or tw > iw:
            continue
        t = cv2.resize(tpl_bgr, (tw, th))
        res = cv2.matchTemplate(img_bgr, t, cv2.TM_CCOEFF_NORMED)
        _, mv, _, ml = cv2.minMaxLoc(res)
        if best is None or mv > best[4]:
            best = (ml[0], ml[1], tw, th, float(mv))
    if best and best[4] >= threshold:
        return best
    return None


def hsv_mask(bgr, kind):
    """颜色掩码。kind: red/yellow/white/beige/water/sky（阈值来自实测素材）。"""
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    h, s, v = hsv[..., 0], hsv[..., 1], hsv[..., 2]
    if kind == "red":
        return (((h <= 8) | (h >= 150)) & (s >= 70) & (v >= 90))
    if kind == "yellow":
        return ((h >= 12) & (h <= 35) & (s >= 90) & (v >= 120))
    if kind == "white":
        return ((s <= 60) & (v >= 190))
    if kind == "beige":
        return ((h >= 8) & (h <= 40) & (s >= 8) & (s <= 95)
                & (v >= 150) & (v <= 245))
    if kind == "water":
        return ((h >= 85) & (h <= 115) & (s >= 140) & (v >= 60))
    if kind == "sky":
        return ((s <= 170) & (v >= 180))
    raise ValueError(f"unknown mask kind: {kind}")


def mask_area(mask, rect=None):
    if rect is not None:
        mask = mask[rect[1]:rect[3], rect[0]:rect[2]]
    return int(mask.sum())


def blobs(mask, min_area=80, max_area=10 ** 9):
    n, lab, stats, _ = cv2.connectedComponentsWithStats(mask.astype(np.uint8), 8)
    out = []
    for i in range(1, n):
        x, y, w, h, a = stats[i]
        if min_area <= a <= max_area:
            out.append((int(x), int(y), int(w), int(h), int(a)))
    return sorted(out, key=lambda b: -b[4])


def frame_diff(prev, cur, rect=None):
    a = prev[..., :3].astype(np.int16)
    b = cur[..., :3].astype(np.int16)
    d = np.abs(a - b).mean(axis=2)
    if rect is not None:
        d = d[rect[1]:rect[3], rect[0]:rect[2]]
    return float(d.mean())


def hsv_mean(bgr, rect=None):
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    if rect is not None:
        hsv = hsv[rect[1]:rect[3], rect[0]:rect[2]]
    return (float(hsv[..., 0].mean()), float(hsv[..., 1].mean()),
            float(hsv[..., 2].mean()))
