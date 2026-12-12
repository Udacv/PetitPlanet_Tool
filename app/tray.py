"""托盘图标 + 气泡通知（Shell_NotifyIcon，独立线程消息循环）。"""
import queue
import threading

import win32con
import win32gui

WM_TRAY = win32con.WM_USER + 20
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 1, 2, 4, 16
NIIF_INFO = 1
WM_LBUTTONUP, WM_RBUTTONUP = 0x0202, 0x0205
WM_COMMAND = 0x0111


class Tray:
    def __init__(self, on_open=None, on_toggle_pause=None, on_quit=None,
                 on_stop_fishing=None, icon_path=None):
        self.q = queue.Queue()
        self.on_open = on_open or (lambda: None)
        self.on_toggle_pause = on_toggle_pause or (lambda: None)
        self.on_quit = on_quit or (lambda: None)
        self.on_stop_fishing = on_stop_fishing or (lambda: None)
        self.icon_path = icon_path
        self._thread = None
        self._stop = threading.Event()
        self._hwnd = None

    def start(self, tooltip="星布谷地助手"):
        self._thread = threading.Thread(target=self._run, args=(tooltip,),
                                        daemon=True, name="tray")
        self._thread.start()

    def notify(self, text, title="星布谷地助手"):
        self.q.put(("notify", title, text))

    def stop(self):
        self._stop.set()
        if self._hwnd:
            win32gui.PostMessage(self._hwnd, win32con.WM_CLOSE, 0, 0)

    def _run(self, tooltip):
        wc = win32gui.WNDCLASS()
        wc.lpfnWndProc = self._wndproc
        wc.hInstance = win32gui.GetModuleHandle(None)
        wc.lpszClassName = "PetitPlanetTray"
        try:
            win32gui.RegisterClass(wc)
        except Exception:
            pass
        self._hwnd = win32gui.CreateWindow(
            wc.lpszClassName, "tray", 0, 0, 0, 0, 0, 0, 0, wc.hInstance, None)
        win32gui.UpdateWindow(self._hwnd)
        icon_path = self.icon_path or "data/icon.ico"
        hicon = win32gui.LoadImage(0, icon_path, win32con.IMAGE_ICON, 0, 0,
                                   win32con.LR_LOADFROMFILE | win32con.LR_DEFAULTSIZE)
        nid = (self._hwnd, 0, NIF_MESSAGE | NIF_ICON | NIF_TIP, WM_TRAY, hicon, tooltip)
        win32gui.Shell_NotifyIcon(NIM_ADD, nid)
        while not self._stop.is_set():
            try:
                item = self.q.get(timeout=0.2)
            except queue.Empty:
                item = None
            if item and item[0] == "notify":
                _, title, text = item
                nid = (self._hwnd, 0, NIF_MESSAGE | NIF_ICON | NIF_INFO, WM_TRAY,
                       hicon, tooltip, text, 200, title, NIIF_INFO)
                win32gui.Shell_NotifyIcon(NIM_MODIFY, nid)
            win32gui.PumpWaitingMessages()
        win32gui.Shell_NotifyIcon(NIM_DELETE, (self._hwnd, 0))
        win32gui.DestroyWindow(self._hwnd)

    def _menu(self):
        menu = win32gui.CreatePopupMenu()
        win32gui.AppendMenu(menu, win32con.MF_STRING, 1, "打开控制台")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 2, "暂停 / 恢复识别")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 3, "停止钓鱼")
        win32gui.AppendMenu(menu, win32con.MF_SEPARATOR, 0, "")
        win32gui.AppendMenu(menu, win32con.MF_STRING, 4, "退出")
        x, y = win32gui.GetCursorPos()
        win32gui.SetForegroundWindow(self._hwnd)
        win32gui.TrackPopupMenu(menu, win32con.TPM_LEFTALIGN | win32con.TPM_RIGHTBUTTON,
                                x, y, 0, self._hwnd, None)
        win32gui.PostMessage(self._hwnd, win32con.WM_NULL, 0, 0)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        if msg == WM_TRAY:
            if lparam == WM_LBUTTONUP:
                self.on_open()
            elif lparam == WM_RBUTTONUP:
                self._menu()
            return 0
        if msg == WM_COMMAND:
            if wparam == 1:
                self.on_open()
            elif wparam == 2:
                self.on_toggle_pause()
            elif wparam == 3:
                self.on_stop_fishing()
            elif wparam == 4:
                self.on_quit()
            return 0
        if msg == win32con.WM_CLOSE:
            return 0
        return win32gui.DefWindowProc(hwnd, msg, wparam, lparam)
