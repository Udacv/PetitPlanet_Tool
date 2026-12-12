# -*- mode: python ; coding: utf-8 -*-
# PyInstaller onedir 配置。构建：在项目根目录执行
#   pyinstaller packaging/app.spec
# 产物：dist/PetitPlanetAssistant/PetitPlanetAssistant.exe（连同 _internal）
import os

from PyInstaller.utils.hooks import (collect_all, collect_data_files,
                                     collect_dynamic_libs)

try:
    SPEC_DIR = os.path.abspath(SPECPATH)          # PyInstaller >= 6
except NameError:
    SPEC_DIR = os.path.abspath(os.path.dirname(__file__))
ROOT = os.path.dirname(SPEC_DIR)                  # 项目根目录

datas, binaries, hiddenimports = [], [], []

# rapidocr：模型 + 配置 yaml 都是包数据，必须整包收集
d, b, h = collect_all("rapidocr_onnxruntime")
datas += d
binaries += b
hiddenimports += h

# onnxruntime：只要 DLL/pyd 与包内 py 文件，不要 tools/transformers/quantization 等
datas += collect_data_files("onnxruntime")
binaries += collect_dynamic_libs("onnxruntime")
hiddenimports += ["onnxruntime", "onnxruntime.capi", "onnxruntime.capi._pybind_state"]

datas += [
    (os.path.join(ROOT, "data"), "data"),        # recipes.yaml / fishing calib+route+模板 / icon.ico
    (os.path.join(ROOT, "app", "static"), "app/static"),
    (os.path.join(ROOT, "scripts"), "scripts"),  # record_route.py（网页录制按钮，用系统 python 跑）
]

UNUSED_QT = [
    "QtNetwork", "QtQml", "QtQuick", "QtQuick3D", "QtQuickWidgets",
    "QtQuickControls2", "QtQuickTemplates2", "QtQuickDialogs2", "QtQuickShapes",
    "QtQuickLayouts", "QtQuickParticles", "QtQuickTimeline", "QtQuickEffectMaker",
    "QtWebEngineCore", "QtWebEngineWidgets", "QtWebEngineQuick",
    "QtWebChannel", "QtWebSockets", "QtMultimedia", "QtMultimediaWidgets",
    "QtSpatialAudio", "Qt3DCore", "Qt3DRender", "Qt3DInput", "Qt3DLogic",
    "Qt3DAnimation", "Qt3DExtras", "QtCharts", "QtDataVisualization",
    "QtGraphs", "QtGraphsWidgets", "QtPdf", "QtPdfWidgets", "QtDesigner",
    "QtHelp", "QtUiTools", "QtSql", "QtTest", "QtXml", "QtBluetooth", "QtNfc",
    "QtSerialPort", "QtSerialBus", "QtPositioning", "QtLocation", "QtSensors",
    "QtRemoteObjects", "QtScxml", "QtStateMachine", "QtTextToSpeech",
    "QtConcurrent", "QtPrintSupport", "QtOpenGL", "QtOpenGLWidgets",
    "QtSvg", "QtSvgWidgets", "QtShaderTools", "QtHttpServer",
    "QtLabsAnimation", "QtLabsFolderListModel", "QtLabsQmlModels",
    "QtLabsSettings", "QtLabsSharedImage", "QtLabsWavefrontMesh",
]

a = Analysis(
    [os.path.join(ROOT, "app", "main.py")],
    pathex=[ROOT],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib", "torch", "scipy", "pandas", "lxml",
              "sympy", "pyarrow", "joblib", "threadpoolctl",
              "sklearn", "skimage", "networkx", "statsmodels"]
              + [f"PySide6.{m}" for m in UNUSED_QT],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="PetitPlanetAssistant",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=os.path.join(ROOT, "data", "icon.ico"),
)
coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="PetitPlanetAssistant",
)
