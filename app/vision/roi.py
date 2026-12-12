"""ROI 常量表 + 裁剪 + 像素哈希。所有坐标基于 1920x1080 / DPI 100%。"""
import hashlib

import numpy as np

ROIS = {
    "interact_hint":  (1260, 625, 1620, 710),
    "tab":            (100, 40, 400, 120),
    "dish_name":      (680, 270, 1020, 330),
    "mastery_button": (1550, 955, 1880, 1045),
    "dish_tags":      (680, 455, 1020, 500),
    "stamina":        (680, 415, 1020, 460),
    "free_mode":      (40, 990, 320, 1060),
    "slots":          (1740, 420, 1880, 700),   # 2 槽已验证区间
    "slots_low":      (1740, 700, 1880, 950),   # 3-4 槽菜品向下延伸，分块读避免缩比过狠
    "fert_title":     (40, 35, 250, 85),
    "fert_duration":  (1470, 865, 1720, 910),
    "fert_quantity":  (1470, 905, 1720, 950),
    "fert_button":    (1430, 955, 1760, 1040),
    "world_label":    (600, 400, 1400, 800),
    # 菜品详情（探索）界面：左上角小字标题「探索菜肴」+ 大号菜名（实测文本框坐标）
    "detail_label":   (180, 18, 480, 58),
    "detail_title":   (185, 58, 470, 116),
    # 自动吃饭：力量数字（饭图标左侧橙色数字）与饭量徽章（图标右下角白字）
    "strength_num":   (1495, 830, 1615, 888),
    "meal_count":     (1652, 870, 1695, 910),
    # 钓鱼结算横幅里的鱼名（左侧白字，位于结算圆章下方）
    "fishing_catch_name": (40, 590, 300, 660),
}

FRAME_W, FRAME_H = 1920, 1080
# 浮层默认压在角色脸部附近；右边界取 1610，避开右侧槽 ROI 的 x1740 起点（防自噬），
# 下边界取 615，避开 interact_hint 的 y625 起点
OVERLAY_RECT = (1170, 235, 1610, 615)
# 调试图落盘前打码区域（右下角 UID）
UID_MASK = (1680, 1000, 1920, 1080)


def crop(frame: np.ndarray, name: str) -> np.ndarray:
    x0, y0, x1, y1 = ROIS[name]
    return frame[y0:y1, x0:x1]


def crop_bgr(frame: np.ndarray, name: str) -> np.ndarray:
    """BGRA → BGR 供 OCR。"""
    bgra = crop(frame, name)
    return bgra[..., :3][..., ::-1].copy()


def roi_hash(frame: np.ndarray, name: str) -> bytes:
    return hashlib.blake2b(crop(frame, name).tobytes(), digest_size=8).digest()


def mask_uid(img: np.ndarray) -> np.ndarray:
    x0, y0, x1, y1 = UID_MASK
    x0, y0 = max(x0, 0), max(y0, 0)
    x1, y1 = min(x1, img.shape[1]), min(y1, img.shape[0])
    out = img.copy()
    out[y0:y1, x0:x1] = 0
    return out
