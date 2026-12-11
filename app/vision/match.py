"""文本归一化、难度页签/时长解析、菜名闭集匹配。"""
import re
import unicodedata

TIERS = ("简单", "招牌", "宴客", "秘制")
TAB_RE = re.compile(r"(简单|招牌|宴客|秘制)\s*(\d+)\s*/\s*(\d+)")
DUR_RE = re.compile(r"(?:(\d+)\s*天)?(?:(\d+)\s*小时)?(?:(\d+)\s*分钟?)?")
# 品质颜色语义（"蓝及以上"待游戏内确认，见计划未知项 13）
QUALITY_LABEL = {"灰": "不限", "蓝": "蓝及以上", "紫": "紫及以上", "金": "金及以上"}


def norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    return re.sub(r"\s+", "", s)


def parse_tab(text: str):
    m = TAB_RE.search(norm(text))
    if not m:
        return None
    return m.group(1), int(m.group(2)), int(m.group(3))


def parse_duration(text: str):
    m = DUR_RE.search(norm(text))
    if not m or not any(m.groups()):
        return None
    d, h, mi = (int(g) if g else 0 for g in m.groups())
    return (d * 24 + h) * 3600 + mi * 60


def _lev(a: str, b: str, limit: int) -> int:
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(cur[-1] + 1, prev[j] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
        if min(prev) > limit:
            return limit + 1
    return prev[-1]


def match_dish(raw: str, pool: list[dict]):
    """pool 为当前难度的菜谱子集。返回 (recipe, method) 或 None。
    method: exact / alias / fuzzy(编辑距离≤1)。多个模糊候选 → None（宁缺毋错）。"""
    t = norm(raw)
    if not t or not pool:
        return None
    for r in pool:
        if norm(r["name"]) == t:
            return r, "exact"
    for r in pool:
        for a in r.get("aliases") or []:
            if norm(a) == t:
                return r, "alias"
    best = None
    for r in pool:
        if _lev(t, norm(r["name"]), 1) <= 1:
            if best is not None:
                return None
            best = (r, "fuzzy")
    return best


def format_duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    h, m = divmod(seconds, 3600)
    m = m // 60
    if h and m:
        return f"{h}小时{m}分钟"
    if h:
        return f"{h}小时"
    return f"{m}分钟"
