"""开机自启动管理：install 在启动文件夹建快捷方式（登录时静默启动），uninstall 删除。"""
import os
import sys

from win32com.client import Dispatch

STARTUP = os.path.join(os.environ["APPDATA"],
                       r"Microsoft\Windows\Start Menu\Programs\Startup")
LNK = os.path.join(STARTUP, "星布谷地助手.lnk")
PYW = r"E:\PetitPlanet_Tool\.venv\Scripts\pythonw.exe"
MAIN = r"E:\PetitPlanet_Tool\app\main.py"


def install():
    shell = Dispatch("WScript.Shell")
    lnk = shell.CreateShortcut(LNK)
    lnk.TargetPath = PYW
    lnk.Arguments = MAIN
    lnk.WorkingDirectory = r"E:\PetitPlanet_Tool"
    lnk.WindowStyle = 7
    lnk.Description = "星布谷地助手"
    lnk.Save()
    print("已安装自启动:", LNK)


def uninstall():
    if os.path.exists(LNK):
        os.remove(LNK)
        print("已取消自启动")
    else:
        print("未安装自启动")


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "install"
    {"install": install, "uninstall": uninstall}.get(cmd, install)()
