"""离屏渲染浮层 HTML，输出 .tmp/overlay_test.png 供目视检查。"""
import os
import sys

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from PySide6.QtWidgets import QApplication, QLabel
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap

from app.overlay import STYLE, _card_html, _load_icon_urls

app = QApplication(sys.argv)
icons = _load_icon_urls(os.path.join(os.path.dirname(__file__), "..", "data", "icons"))

recipe = {
    "name": "菠萝烩饭", "tier": "简单", "utensil": "炒锅", "stamina": 30,
    "verified": False,
    "slots": [
        {"any_of": ["水果", "菠萝"], "min_quality": "灰"},
        {"any_of": ["稻米"], "min_quality": "灰"},
        {"any_of": ["蛋"], "min_quality": "绿"},
    ],
    "examples": {"水果": "苹果", "稻米": "大米"},
}

label = QLabel()
label.setObjectName("content")
label.setStyleSheet(STYLE)
label.setWordWrap(True)
label.resize(416, 356)
label.setText(_card_html(recipe, icons))

pm = QPixmap(440, 380)
pm.fill(Qt.GlobalColor.transparent)
from PySide6.QtCore import QPoint
label.render(pm, targetOffset=QPoint(12, 10))
out = os.path.join(os.path.dirname(__file__), "..", ".tmp", "overlay_test.png")
os.makedirs(os.path.dirname(out), exist_ok=True)
pm.save(out)
print(out)
