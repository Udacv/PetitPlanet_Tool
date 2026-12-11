"""从 bwiki 下载各品类代表食材图标：data/icons/<品类>.png（64x64 透明底）。
品类->代表食材映射来自 data/categories.yaml。"""
import json
import os
import re
import subprocess
import time
import urllib.parse

import yaml
from PIL import Image, ImageDraw

WIKI = "https://wiki.biligame.com/xbgd"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "..", "data", "icons")

# 品类 -> 代表食材页面标题（data/categories.yaml 为唯一来源）
with open(os.path.join(HERE, "..", "data", "categories.yaml"), encoding="utf-8") as f:
    REPS = yaml.safe_load(f)["categories"]


UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")


def curl(url, retries=12):
    for _ in range(retries):
        r = subprocess.run(
            ["curl", "-sk", "-m", "30", "-A", UA, url],
            capture_output=True, text=True, encoding="utf-8")
        out = r.stdout
        if out.lstrip().startswith("{"):
            return out
        time.sleep(20)   # 被 WAF 限流(567)：退避重试
    return out


def page_imgs(title):
    q = urllib.parse.quote(title)
    out = curl(f"{WIKI}/api.php?action=parse&page={q}&prop=text&format=json")
    if not out:
        return [], "empty response"
    try:
        d = json.loads(out)
    except json.JSONDecodeError:
        return [], "bad json"
    html_ = d.get("parse", {}).get("text", {}).get("*", "")
    urls = re.findall(r'src="([^"]+\.(?:png|jpg|jpeg))"', html_)
    # 1) 文件名与页面标题完全一致的缩略图，优先大尺寸
    exact = []
    for u in urls:
        if "/thumb/" not in u:
            continue
        fname = urllib.parse.unquote(u.rsplit("/", 1)[-1])
        m = re.match(r"(\d+)px-(.+)\.(?:png|jpg|jpeg)$", fname)
        if m and m.group(2) == title:
            exact.append((int(m.group(1)), u))
    exact.sort(key=lambda t: -t[0])
    # 2) 非模板整图兜底
    junk = ("LayoutIcon", "Bg_", "Icon_Common", "Icon_Layout", "碎钱", "Template")
    full = [u for u in urls if "/thumb/" not in u
            and not any(j in urllib.parse.unquote(u) for j in junk)]
    return [u for _, u in exact] + full, None


def to_png_bytes(url):
    r = subprocess.run(["curl", "-sk", "-m", "30", "-A", UA, url],
                       capture_output=True)
    return r.stdout if r.returncode == 0 else None


def clean_icon(raw: bytes):
    try:
        im = Image.open(__import__("io").BytesIO(raw)).convert("RGBA")
    except Exception:
        return None
    if im.size[0] < 40 or im.size[1] < 40:
        return None
    # 非空白检测
    alpha = im.getchannel("A") if im.mode == "RGBA" else None
    rgb = im.convert("RGB")
    px = list(rgb.getdata())[::97]
    mean = sum(sum(p) for p in px) / (3 * len(px))
    if mean > 248:
        return None
    # 白底泛洪为透明
    w, h = im.size
    ImageDraw.floodfill(im, (0, 0), (0, 0, 0, 0), thresh=60)
    ImageDraw.floodfill(im, (w - 1, 0), (0, 0, 0, 0), thresh=60)
    ImageDraw.floodfill(im, (0, h - 1), (0, 0, 0, 0), thresh=60)
    ImageDraw.floodfill(im, (w - 1, h - 1), (0, 0, 0, 0), thresh=60)
    bbox = im.getbbox()
    if not bbox:
        return None
    im = im.crop(bbox)
    # 补成正方形后缩到 64
    s = max(im.size)
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    canvas.paste(im, ((s - im.size[0]) // 2, (s - im.size[1]) // 2), im)
    canvas = canvas.resize((64, 64), Image.LANCZOS)
    buf = __import__("io").BytesIO()
    canvas.save(buf, "PNG")
    return buf.getvalue()


def main():
    os.makedirs(OUT, exist_ok=True)
    ok, fail = [], []
    for cat, page in REPS.items():
        urls, err = page_imgs(page)
        time.sleep(1.5)   # 页面请求限速，避免再触发 WAF
        if err or not urls:
            fail.append((cat, page, err or "no imgs"))
            continue
        saved = False
        for u in urls[:4]:
            raw = to_png_bytes(u)
            if not raw:
                continue
            png = clean_icon(raw)
            if png:
                with open(os.path.join(OUT, f"{cat}.png"), "wb") as f:
                    f.write(png)
                ok.append(cat)
                saved = True
                break
        if not saved:
            fail.append((cat, page, "no good img"))
        print(("OK  " if saved else "FAIL") + f" {cat} <- {page}")
    print(f"\n{len(ok)} ok, {len(fail)} fail")
    for f in fail:
        print("FAIL:", f)


if __name__ == "__main__":
    main()
