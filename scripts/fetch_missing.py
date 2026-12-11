"""定向补抓缺失/损坏的图标：鲜花、黄瓜、竹笋。"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from fetch_icons import OUT, clean_icon, page_imgs, to_png_bytes  # noqa: E402

TARGETS = [("鲜花", "紫罗兰"), ("黄瓜", "黄瓜"), ("竹笋", "竹笋")]


def main():
    os.makedirs(OUT, exist_ok=True)
    for cat, page in TARGETS:
        urls, err = page_imgs(page)
        if err or not urls:
            print(f"FAIL {cat} <- {page}: {err or 'no imgs'}")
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
                saved = True
                break
        print(("OK  " if saved else "FAIL") + f" {cat} <- {page}")


if __name__ == "__main__":
    main()
