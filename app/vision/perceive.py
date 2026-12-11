"""一帧图像 → 结构化识别快照。所有 ROI 读取带哈希缓存，只读当前状态需要的 ROI。"""
import time

from . import roi as roi_mod
from .match import match_dish, norm, parse_duration, parse_tab


class Snap:
    __slots__ = (
        "ts", "in_cooking", "in_fert", "in_detail", "tier", "tier_done", "tier_total",
        "dish_raw", "recipe", "match_method", "mastered", "slots_raw", "slots_locked",
        "fert_duration_s", "fert_duration_raw", "fert_quantity_raw", "fert_button_raw",
        "interact_raw", "free_raw", "world_label_raw", "world_fermenting",
        "world_remaining_s", "detail_label_raw", "errors",
    )

    def __init__(self, ts):
        self.ts = ts
        self.in_cooking = False
        self.in_fert = False
        self.in_detail = False
        self.tier = None
        self.tier_done = None
        self.tier_total = None
        self.dish_raw = ""
        self.recipe = None
        self.match_method = None
        self.mastered = None
        self.slots_raw = ""
        self.slots_locked = None
        self.fert_duration_s = None
        self.fert_duration_raw = ""
        self.fert_quantity_raw = ""
        self.fert_button_raw = ""
        self.interact_raw = ""
        self.free_raw = ""
        self.world_label_raw = ""
        self.world_fermenting = False
        self.world_remaining_s = None
        self.detail_label_raw = ""
        self.errors = []

    def desired_state(self):
        if self.in_cooking:
            return "COOKING_UI"
        if self.in_fert:
            return "FERT_UI"
        if self.in_detail:
            return "COOKING_DETAIL"
        return "IDLE"

    def as_dict(self):
        return {
            "state": self.desired_state(),
            "tier": self.tier,
            "tier_progress": f"{self.tier_done}/{self.tier_total}" if self.tier else None,
            "dish_raw": self.dish_raw,
            "dish": self.recipe["name"] if self.recipe else None,
            "match_method": self.match_method,
            "mastered": self.mastered,
            "slots_raw": self.slots_raw,
            "fert_duration_raw": self.fert_duration_raw,
            "fert_button_raw": self.fert_button_raw,
            "interact_raw": self.interact_raw,
            "world_fermenting": self.world_fermenting,
            "errors": self.errors,
        }


def _read(ocr, frame, name):
    key = roi_mod.roi_hash(frame, name)
    crop = roi_mod.crop_bgr(frame, name)
    return ocr.read(crop, key)


def _join(lines):
    return " ".join(t for _, t in lines)


def perceive(ocr, frame, read_world_label=False) -> Snap:
    snap = Snap(time.time())

    free_lines = _read(ocr, frame, "free_mode")
    snap.free_raw = _join(free_lines)
    in_cooking = "自由烹饪" in norm(snap.free_raw)

    title_lines = _read(ocr, frame, "fert_title")
    in_fert = any(norm(t) == "配肥" for _, t in title_lines)

    if in_cooking:
        snap.in_cooking = True
        tab_text = _join(_read(ocr, frame, "tab"))
        parsed = parse_tab(tab_text)
        if parsed:
            snap.tier, snap.tier_done, snap.tier_total = parsed
        else:
            snap.errors.append(f"难度页签解析失败: {tab_text!r}")
        snap.slots_raw = _join(_read(ocr, frame, "slots")) + " " + _join(_read(ocr, frame, "slots_low"))
        snap.slots_locked = "?" in snap.slots_raw
        button_text = _join(_read(ocr, frame, "mastery_button"))
        nb = norm(button_text)
        if "探索菜肴" in nb:
            snap.mastered = False
        elif "开始烹饪" in nb:
            snap.mastered = True
        snap.dish_raw = _join(_read(ocr, frame, "dish_name"))
    elif in_fert:
        snap.in_fert = True
        dur_text = _join(_read(ocr, frame, "fert_duration"))
        snap.fert_duration_raw = dur_text
        snap.fert_duration_s = parse_duration(dur_text)
        snap.fert_quantity_raw = _join(_read(ocr, frame, "fert_quantity"))
        snap.fert_button_raw = _join(_read(ocr, frame, "fert_button"))
    else:
        snap.detail_label_raw = _join(_read(ocr, frame, "detail_label"))
        if "探索菜肴" in norm(snap.detail_label_raw):
            title_raw = _join(_read(ocr, frame, "detail_title"))
            snap.dish_raw = title_raw
            if title_raw:
                snap.in_detail = True
        if not snap.in_detail:
            snap.interact_raw = _join(_read(ocr, frame, "interact_hint"))

    if read_world_label:
        label_text = _join(_read(ocr, frame, "world_label"))
        snap.world_label_raw = label_text
        snap.world_fermenting = "肥料发酵中" in label_text
        snap.world_remaining_s = parse_duration(label_text)

    return snap


def match_recipe(snap: Snap, pool_by_tier: dict):
    """按当前难度子集匹配菜名；难度未知或含糊 → None。"""
    if not snap.tier or not snap.dish_raw:
        return None
    pool = pool_by_tier.get(snap.tier) or []
    hit = match_dish(snap.dish_raw, pool)
    if hit:
        snap.recipe, snap.match_method = hit
    return snap.recipe


def match_recipe_any(snap: Snap, pool_by_tier: dict):
    """详情界面没有难度页签，跨全部难度匹配菜名。"""
    if not snap.dish_raw:
        return None
    pool = [r for tier_pool in pool_by_tier.values() for r in tier_pool]
    hit = match_dish(snap.dish_raw, pool)
    if hit:
        snap.recipe, snap.match_method = hit
    return snap.recipe
