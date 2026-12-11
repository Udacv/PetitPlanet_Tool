@echo off
rem 一键打包：在项目根目录双击运行，产物在 dist\PetitPlanetAssistant\
cd /d %~dp0..
.venv\Scripts\pyinstaller --noconfirm --clean packaging\app.spec
pause
