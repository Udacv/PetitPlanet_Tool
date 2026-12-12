"""钓鱼视觉检测器（一期：纯识别，零注入）。

画面事实（实测素材）：
- 俯视/平视两视图：平视收线时上带为亮而淡的蓝天（S<180, V>180），俯视全为饱和 teal 水面
- 咬钩 = 浮标上方黄/橙圆形徽章（约 68x76，填充率 0.67）
- 收线鱼线三态：RED 面积 3400+ / YELLOW 3300+ / WHITE 2000-4400（阈值按区域面积分离）
- 结算 = 屏幕左侧米色圆章 + 白色鱼名（自动消失，无需按键）
- 鱼 = 水域内比周围水面更暗的紧凑 blob（光照昼夜差异大，用局部对比而非绝对阈值）
全部阈值经 data/fishing/calib.json 可重标定。
"""
import json
from pathlib import Path

import cv2
import numpy as np

from . import cvdet

DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "fishing"

DEFAULT_CALIB = {
    # 视图判定：上带色相统计
    "sky_band": [400, 50, 1500, 250],
    "sky_s_max": 170.0,
    "sky_v_min": 180.0,
    # 收线鱼线三态区域（黄线/白线区域避开左侧角色：角色服饰含黄色元素与白衣）
    "reel_red_region": [250, 250, 1450, 800],
    "reel_yellow_region": [480, 250, 1450, 800],
    "reel_white_region": [450, 300, 1400, 750],
    "line_red_area": 1000,
    "line_yellow_area": 1000,
    "line_white_area": 1200,
    # 水域（找鱼/咬钩/落点）
    "water_region": [300, 100, 1700, 700],
    # 咬钩徽章：紧凑黄 blob（排除顶部 HUD 与地面黄花）
    "badge_min_area": 2500,
    "badge_w_range": [40, 130],
    "badge_h_range": [40, 130],
    "badge_fill_min": 0.5,
    # 结算横幅：左侧米色圆章 + 白色文字双条件（防收线时角色白衣误报）
    "settlement_rect": [40, 540, 380, 720],
    "settlement_white_area": 800,
    "settlement_beige_area": 1500,
    # 鱼：水域内暗 blob，比局部水面均值暗 fish_v_margin 以上
    "fish_min_area": 200,
    "fish_max_area": 20000,
    "fish_fill_min": 0.25,
    "fish_v_margin": 25.0,
    # 落点 reticle：水域内白色同心圆环（连通域可能为弧段）
    "reticle_min_area": 400,
    "reticle_max_area": 4000,
    # 三期水缘安全网：角色周边水域占比（防掉水，非导航）
    "surround_band": [820, 380, 1100, 740],
    "surround_water_frac": 0.6,
    "surround_land_frac": 0.08,
    # 三期找鱼/抛竿/卡住参数
    "fish_stable_frames": 3,
    "fish_min_best_area": 800,
    "cast_hold_s": 0.8,
    "bite_wait_timeout_s": 15.0,
    "stuck_region": [350, 300, 1570, 700],
    "stuck_diff_thresh": 1.5,
    "stuck_seconds": 3.0,
    "recover_attempts": 3,
    # 模板
    "template_threshold": 0.75,
    "templates": {
        "bite_badge": "bite_badge.png",
        "fish_big": "fish_big.png",
        "reticle": "reticle.png",
    },
}


class FishingVision:
    def __init__(self, data_dir=None):
        self.data_dir = Path(data_dir) if data_dir else DATA_DIR
        self.calib = dict(DEFAULT_CALIB)
        self._tpl = {}
        self.reload()

    def reload(self):
        path = self.data_dir / "calib.json"
        if path.is_file():
            loaded = json.loads(path.read_text(encoding="utf-8"))
            for k, v in loaded.items():
                if k in self.calib:
                    self.calib[k] = v
        self._tpl = {}
        tdir = self.data_dir / "templates"
        if tdir.is_dir():
            for key, fname in self.calib.get("templates", {}).items():
                p = tdir / fname
                if p.is_file():
                    self._tpl[key] = cv2.imdecode(
                        np.fromfile(str(p), dtype=np.uint8), cv2.IMREAD_COLOR)

    def _c(self, key):
        return self.calib[key]

    # ---------- 视图 ----------
    def view(self, frame):
        h, s, v = cvdet.hsv_mean(frame, self._c("sky_band"))
        if s <= self._c("sky_s_max") and v >= self._c("sky_v_min"):
            return "horizon"
        return "overhead"

    # ---------- 收线鱼线三态 ----------
    def line_state(self, frame):
        red = cvdet.mask_area(cvdet.hsv_mask(frame, "red"),
                              self._c("reel_red_region"))
        yellow = cvdet.mask_area(cvdet.hsv_mask(frame, "yellow"),
                                 self._c("reel_yellow_region"))
        white = cvdet.mask_area(cvdet.hsv_mask(frame, "white"),
                                self._c("reel_white_region"))
        if red >= self._c("line_red_area"):
            return "red"
        if yellow >= self._c("line_yellow_area"):
            return "yellow"
        if white >= self._c("line_white_area"):
            return "white"
        return None

    # ---------- 咬钩徽章 ----------
    def bite_badge(self, frame):
        mask = cvdet.hsv_mask(frame, "yellow")
        mask[:100, :] = False  # 顶部 HUD 的黄图标
        for x, y, w, h, a in cvdet.blobs(mask, self._c("badge_min_area")):
            wl, wh = self._c("badge_w_range")
            hl, hh = self._c("badge_h_range")
            fill = a / (w * h)
            if wl <= w <= wh and hl <= h <= hh and fill >= self._c("badge_fill_min"):
                return (x, y, w, h)
        return None

    # ---------- 结算横幅 ----------
    def settlement(self, frame):
        rect = self._c("settlement_rect")
        white = cvdet.mask_area(cvdet.hsv_mask(frame, "white"), rect)
        if white < self._c("settlement_white_area"):
            return False
        # 米色圆章按总面积判定：内部鱼图案会把连通域切成弧段
        beige = cvdet.mask_area(cvdet.hsv_mask(frame, "beige"), rect)
        return beige >= self._c("settlement_beige_area")

    # ---------- 鱼 ----------
    def detect_fish(self, frame):
        rect = self._c("water_region")
        hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
        sub_v = hsv[rect[1]:rect[3], rect[0]:rect[2], 2]
        water = cvdet.hsv_mask(frame, "water")[rect[1]:rect[3], rect[0]:rect[2]]
        base = float(sub_v[water].mean()) if water.any() else 120.0
        dark = (sub_v < base - self._c("fish_v_margin")) & water
        out = []
        for x, y, w, h, a in cvdet.blobs(dark, self._c("fish_min_area"),
                                         self._c("fish_max_area")):
            fill = a / (w * h)
            if fill < self._c("fish_fill_min"):
                continue
            out.append({"x": x + rect[0], "y": y + rect[1], "w": w, "h": h,
                        "area": a, "fill": round(fill, 2)})
        return out

    # ---------- 水缘安全网（三期） ----------
    def water_edge(self, frame):
        """角色周边水域占比判定：'deep'（临水危险）/ 'land'（无水离岸）/ 'ok'。
        安全网用途：WALKING 时周边全是水说明要掉水/已下水，触发回退。"""
        rect = self._c("surround_band")
        water = cvdet.hsv_mask(frame, "water")[rect[1]:rect[3], rect[0]:rect[2]]
        frac = float(water.mean())
        if frac >= self._c("surround_water_frac"):
            return "deep"
        if frac <= self._c("surround_land_frac"):
            return "land"
        return "ok"

    # ---------- 落点 reticle ----------
    def reticle(self, frame):
        rect = self._c("water_region")
        mask = cvdet.hsv_mask(frame, "white")[rect[1]:rect[3], rect[0]:rect[2]]
        for x, y, w, h, a in cvdet.blobs(mask, self._c("reticle_min_area"),
                                         self._c("reticle_max_area")):
            if w / h < 0.5 or w / h > 2.0:
                continue
            return (x + rect[0], y + rect[1], w, h)
        return None
