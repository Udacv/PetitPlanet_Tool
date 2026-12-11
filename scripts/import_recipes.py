#!/usr/bin/env python3
"""解析 bwiki《烹饪》页 raw wikitext 的全量 154 行主表 → data/recipes.yaml。

用法:
    python scripts/import_recipes.py <wikitext.md> [-o data/recipes.yaml] [--merge 旧.yaml]

内置断言（总行数/分档/什锦/唯一键/已知菜交叉验证）失败即退出。
--merge 时按 (name, tier) 保留旧文件里的 verified / aliases / examples / id。
"""
import argparse
import re
import sys
from collections import Counter
from datetime import datetime

import yaml

sys.stdout.reconfigure(encoding="utf-8")

WIKI_URL = "https://wiki.biligame.com/xbgd/index.php?title=烹饪&action=raw"
TIERS = ("简单", "招牌", "宴客", "秘制")
TIER_PY = {"简单": "jian", "招牌": "zhaopai", "宴客": "yanke", "秘制": "mizhi"}
QUALITIES = {"灰", "蓝", "紫", "金"}
UTENSILS = {"煮锅", "烤箱", "榨汁机"}


def strip_tags(s: str) -> str:
    return re.sub(r"<[^>]+>", "", s).strip()


def color_cell(td: str):
    m = re.search(r"\{\{颜色\|([^|]+)\|([^}]*)\}\}", td)
    if m:
        return m.group(1), m.group(2).strip()
    return "", strip_tags(td)


def parse_table(text: str) -> list[dict]:
    recipes = []
    for params, body in re.findall(r'<tr data-param1="([^"]*)"[^>]*>(.*?)</tr>', text, re.S):
        if "<th" in body:
            continue
        tds = re.findall(r"<td[^>]*>(.*?)</td>", body, re.S)
        if len(tds) != 9:
            raise ValueError(f"发现非 9 列数据行: {len(tds)} 列\n{body[:120]}")
        name_color, name = color_cell(tds[0])
        assert name and name_color in QUALITIES, f"菜名解析异常: {tds[0][:80]}"
        slots = []
        for td in tds[1:5]:
            color, text = color_cell(td)
            if not text:
                continue
            assert td.count("{{颜色") == 1, f"食材格多模板 {name}: {td[:80]}"
            assert color in QUALITIES, f"食材颜色异常 {name}: {td[:80]}"
            parts = [p.strip() for p in text.split("/")]
            assert all(parts), f"食材含空项 {name}: {td[:80]}"
            slots.append({"any_of": parts, "min_quality": color})
        stamina = strip_tags(tds[5])
        effect = strip_tags(tds[6])
        utensil_color, utensil = color_cell(tds[7])
        assert utensil in UTENSILS, f"厨具异常 {name}: {tds[7][:80]}"
        tier_color, tier = color_cell(tds[8])
        assert tier in TIERS, f"难度异常 {name}: {tds[8][:80]}"
        recipes.append({
            "name": name,
            "tier": tier,
            "utensil": utensil,
            "stamina": int(stamina) if stamina.isdigit() else 0,
            "effect": effect,
            "name_color": name_color,
            "free_cooking": "什锦" in name,
            "slots": slots,
        })
    return recipes


def check(recipes: list[dict]) -> None:
    assert len(recipes) == 154, f"总行数 {len(recipes)} != 154"
    counts = dict(Counter(r["tier"] for r in recipes))
    assert counts == {"简单": 53, "招牌": 43, "宴客": 32, "秘制": 26}, f"分档异常 {counts}"
    shijin = [r for r in recipes if r["free_cooking"]]
    assert len(shijin) == 9, f"什锦数 {len(shijin)} != 9"
    assert all(r["tier"] == "简单" for r in shijin), "什锦不在简单档"
    assert len({(r["name"], r["tier"]) for r in recipes}) == 154, "(name, tier) 不唯一"
    assert all(1 <= len(r["slots"]) <= 4 for r in recipes), "槽位数越界"
    tang = next(r for r in recipes if r["name"] == "汤汁番茄鱼")
    assert (tang["tier"], tang["utensil"], tang["stamina"]) == ("简单", "煮锅", 45), tang
    assert [s["any_of"] for s in tang["slots"]] == [["番茄"], ["淡水鱼"]]
    assert [s["min_quality"] for s in tang["slots"]] == ["蓝", "灰"]
    shiyu = next(r for r in recipes if r["name"] == "时鱼汤")
    assert (shiyu["tier"], shiyu["utensil"], shiyu["stamina"]) == ("简单", "煮锅", 40), shiyu
    assert [s["any_of"] for s in shiyu["slots"]] == [["鱼"], ["鱼"]]
    assert [s["min_quality"] for s in shiyu["slots"]] == ["灰", "灰"]


def build(recipes: list[dict], merge: list[dict] | None, retrieved: str) -> list[dict]:
    out = []
    per_tier = Counter()
    for r in recipes:
        per_tier[r["tier"]] += 1
        r_id = f"{TIER_PY[r['tier']]}_{per_tier[r['tier']]:03d}"
        old = None
        if merge:
            old = next((m for m in merge if m.get("name") == r["name"] and m.get("tier") == r["tier"]), None)
        out.append({
            "id": old.get("id", r_id) if old else r_id,
            "name": r["name"],
            "tier": r["tier"],
            "utensil": r["utensil"],
            "stamina": r["stamina"],
            "effect": r["effect"],
            "dish_quality": r["name_color"],
            "free_cooking": r["free_cooking"],
            "slots": r["slots"],
            "aliases": old.get("aliases", []) if old else [],
            "examples": old.get("examples", {}) if old else {},
            "source": {"url": WIKI_URL, "retrieved": retrieved},
            "verified": bool(old and old.get("verified")),
        })
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("wikitext")
    ap.add_argument("-o", "--output", default="data/recipes.yaml")
    ap.add_argument("--merge", default=None, help="旧 recipes.yaml，按 (name, tier) 保留人工编辑")
    args = ap.parse_args()

    text = open(args.wikitext, encoding="utf-8").read()
    recipes = parse_table(text)
    check(recipes)

    merge = None
    if args.merge:
        import os
        if os.path.exists(args.merge):
            with open(args.merge, encoding="utf-8") as f:
                merge = yaml.safe_load(f) or []

    out = build(recipes, merge, datetime.now().strftime("%Y-%m-%d"))
    with open(args.output, "w", encoding="utf-8") as f:
        yaml.safe_dump(out, f, allow_unicode=True, sort_keys=False, default_flow_style=False)

    tier_c = Counter(o["tier"] for o in out)
    slot_c = Counter(len(o["slots"]) for o in out)
    qual_c = Counter(s["min_quality"] for o in out for s in o["slots"])
    cats = sorted({p for o in out for s in o["slots"] for p in s["any_of"]})
    free = [o["name"] for o in out if o["free_cooking"]]
    print(f"写入 {args.output}: {len(out)} 条")
    print("分档:", dict(tier_c))
    print("槽位数分布:", dict(slot_c))
    print("品质下限分布:", dict(qual_c))
    print(f"类别词表({len(cats)}):", " ".join(cats))
    print(f"自由烹饪({len(free)}):", " ".join(free))


if __name__ == "__main__":
    main()
