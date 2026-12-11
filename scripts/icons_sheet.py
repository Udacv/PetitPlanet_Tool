"""把 data/icons/*.png 拼成带标签的网格图，便于目视校验图标内容。"""
import os

from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ICONS = os.path.join(HERE, "..", "data", "icons")
OUT = os.path.join(HERE, "..", ".tmp", "icons_sheet.png")

files = sorted(f for f in os.listdir(ICONS) if f.endswith(".png"))
if not files:
    print("no icons")
    raise SystemExit(1)

cols, cell, pad = 7, 96, 8
rows = (len(files) + cols - 1) // cols
W = cols * cell + pad * (cols + 1)
H = rows * cell + pad * (rows + 1)
sheet = Image.new("RGB", (W, H), (40, 40, 46))
draw = ImageDraw.Draw(sheet)
try:
    font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 13)
except OSError:
    font = ImageFont.load_default()

for i, name in enumerate(files):
    r, c = divmod(i, cols)
    x = pad + c * cell
    y = pad + r * cell
    draw.rectangle([x, y, x + cell - 1, y + cell - 1], outline=(90, 90, 100))
    try:
        im = Image.open(os.path.join(ICONS, name)).convert("RGBA")
        bg = Image.new("RGBA", (64, 64), (60, 60, 66, 255))
        bg.alpha_composite(im.resize((64, 64)))
        sheet.paste(bg, (x + 16, y + 6), bg)
    except Exception as e:
        draw.text((x + 6, y + 24), f"ERR {e}", fill=(255, 90, 90), font=font)
    draw.text((x + 4, y + cell - 22), name[:-4], fill=(230, 230, 230), font=font)

os.makedirs(os.path.dirname(OUT), exist_ok=True)
sheet.save(OUT)
print(OUT, f"{len(files)} icons")
