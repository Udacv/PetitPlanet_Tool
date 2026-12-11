"""诊断：抓当前帧，打印各 ROI 的 OCR 原始文本（含归一化）。"""
import sys
import time

sys.path.insert(0, r"E:\PetitPlanet_Tool")

from app.capture import Capture
from app.vision import roi as roi_mod
from app.vision.match import norm
from app.vision.ocr import Ocr

NAMES = ["free_mode", "tab", "dish_name", "mastery_button", "slots", "slots_low", "interact_hint"]

cap = Capture("星布谷地", 5)
ocr = Ocr()
cap.start()
time.sleep(2)
frame, _ = cap.latest()
cap.stop()
if frame is None:
    print("NO FRAME")
    sys.exit(1)
print("frame shape:", frame.shape)

for name in NAMES:
    crop = roi_mod.crop_bgr(frame, name)
    lines = ocr.read(crop, cache_key=f"diag_{name}")
    joined = " ".join(t for _, t in lines)
    print(f"[{name}] {roi_mod.ROIS[name]} raw={lines!r}")
    print(f"          joined={joined!r} norm={norm(joined)!r}")
