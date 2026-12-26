"""托盘右键菜单自绘：Windows 浅色主题下原生菜单的悬停高亮几乎看不出来，
这里保留原生弹出菜单的全部行为（点外面关闭、键盘上下选择、默认项加粗、勾选、禁用），
只把每一项改成 owner-draw，悬停时画成醒目的蓝底白字。

做法：继承 pystray 的 Win32 Icon，
  - 创建菜单项时加 MFT_OWNERDRAW，文字/状态记在 self._od_items[wID]
  - 菜单宿主窗口处理 WM_MEASUREITEM / WM_DRAWITEM
任何一步失败都回退到原生菜单，绝不影响托盘本身。
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
from ctypes import wintypes

log = logging.getLogger("dsx_flight.tray")

WM_CANCELMODE = 0x001F
WM_DRAWITEM = 0x002B
WM_MEASUREITEM = 0x002C
MFT_OWNERDRAW = 0x0100
MIIM_DATA = 0x0020
ODT_MENU = 1
ODS_SELECTED, ODS_GRAYED, ODS_DISABLED, ODS_CHECKED = 0x1, 0x2, 0x4, 0x8
COLOR_MENU, COLOR_MENUTEXT, COLOR_GRAYTEXT = 4, 7, 17
SPI_GETNONCLIENTMETRICS = 0x0029
DT_SINGLELINE, DT_VCENTER, DT_LEFT, DT_CALCRECT, DT_HIDEPREFIX = 0x20, 0x4, 0x0, 0x400, 0x100000
TRANSPARENT = 1
PS_SOLID, NULL_PEN = 0, 8
MIM_BACKGROUND = 0x2

# 悬停色：Windows 11 默认强调蓝，白字，对比度足够
HOVER_BG = (0, 103, 192)
HOVER_FG = (255, 255, 255)
CHECK_COLOR = (0, 103, 192)


def rgb(c) -> int:
    return c[0] | (c[1] << 8) | (c[2] << 16)


class MEASUREITEMSTRUCT(ctypes.Structure):
    _fields_ = [("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT), ("itemID", wintypes.UINT),
                ("itemWidth", wintypes.UINT), ("itemHeight", wintypes.UINT), ("itemData", ctypes.c_size_t)]


class DRAWITEMSTRUCT(ctypes.Structure):
    _fields_ = [("CtlType", wintypes.UINT), ("CtlID", wintypes.UINT), ("itemID", wintypes.UINT),
                ("itemAction", wintypes.UINT), ("itemState", wintypes.UINT), ("hwndItem", wintypes.HWND),
                ("hDC", wintypes.HDC), ("rcItem", wintypes.RECT), ("itemData", ctypes.c_size_t)]


class LOGFONTW(ctypes.Structure):
    _fields_ = [("lfHeight", wintypes.LONG), ("lfWidth", wintypes.LONG), ("lfEscapement", wintypes.LONG),
                ("lfOrientation", wintypes.LONG), ("lfWeight", wintypes.LONG), ("lfItalic", wintypes.BYTE),
                ("lfUnderline", wintypes.BYTE), ("lfStrikeOut", wintypes.BYTE), ("lfCharSet", wintypes.BYTE),
                ("lfOutPrecision", wintypes.BYTE), ("lfClipPrecision", wintypes.BYTE),
                ("lfQuality", wintypes.BYTE), ("lfPitchAndFamily", wintypes.BYTE),
                ("lfFaceName", wintypes.WCHAR * 32)]


class NONCLIENTMETRICSW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("iBorderWidth", ctypes.c_int), ("iScrollWidth", ctypes.c_int),
                ("iScrollHeight", ctypes.c_int), ("iCaptionWidth", ctypes.c_int),
                ("iCaptionHeight", ctypes.c_int), ("lfCaptionFont", LOGFONTW),
                ("iSmCaptionWidth", ctypes.c_int), ("iSmCaptionHeight", ctypes.c_int),
                ("lfSmCaptionFont", LOGFONTW), ("iMenuWidth", ctypes.c_int), ("iMenuHeight", ctypes.c_int),
                ("lfMenuFont", LOGFONTW), ("lfStatusFont", LOGFONTW), ("lfMessageFont", LOGFONTW),
                ("iPaddedBorderWidth", ctypes.c_int)]


class MENUINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("fMask", wintypes.DWORD), ("dwStyle", wintypes.DWORD),
                ("cyMax", wintypes.UINT), ("hbrBack", wintypes.HANDLE), ("dwContextHelpID", wintypes.DWORD),
                ("dwMenuData", ctypes.c_size_t)]


def _api():
    """带完整 argtypes 的 Win32 函数（64 位下句柄不能被截断）。"""
    u, g = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("gdi32", use_last_error=True)
    H, P = wintypes.HANDLE, ctypes.c_void_p
    sig = {
        (u, "SystemParametersInfoW"): (wintypes.BOOL, [wintypes.UINT, wintypes.UINT, P, wintypes.UINT]),
        (u, "GetSysColor"): (wintypes.DWORD, [ctypes.c_int]),
        (u, "FillRect"): (ctypes.c_int, [H, ctypes.POINTER(wintypes.RECT), H]),
        (u, "DrawTextW"): (ctypes.c_int, [H, wintypes.LPCWSTR, ctypes.c_int, ctypes.POINTER(wintypes.RECT),
                                          wintypes.UINT]),
        (u, "GetDC"): (H, [wintypes.HWND]),
        (u, "ReleaseDC"): (ctypes.c_int, [wintypes.HWND, H]),
        (u, "EndMenu"): (wintypes.BOOL, []),
        (u, "SetMenuInfo"): (wintypes.BOOL, [H, ctypes.POINTER(MENUINFO)]),
        (g, "CreateFontIndirectW"): (H, [ctypes.POINTER(LOGFONTW)]),
        (g, "SelectObject"): (H, [H, H]),
        (g, "DeleteObject"): (wintypes.BOOL, [H]),
        (g, "CreateSolidBrush"): (H, [wintypes.DWORD]),
        (g, "CreatePen"): (H, [ctypes.c_int, ctypes.c_int, wintypes.DWORD]),
        (g, "GetStockObject"): (H, [ctypes.c_int]),
        (g, "SetTextColor"): (wintypes.DWORD, [H, wintypes.DWORD]),
        (g, "SetBkMode"): (ctypes.c_int, [H, ctypes.c_int]),
        (g, "RoundRect"): (wintypes.BOOL, [H] + [ctypes.c_int] * 6),
        (g, "MoveToEx"): (wintypes.BOOL, [H, ctypes.c_int, ctypes.c_int, P]),
        (g, "LineTo"): (wintypes.BOOL, [H, ctypes.c_int, ctypes.c_int]),
    }
    ns = {}
    for (dll, name), (res, args) in sig.items():
        f = getattr(dll, name)
        f.restype, f.argtypes = res, args
        ns[name] = f
    return type("Api", (), ns)


class MenuPainter:
    """与 pystray 无关的绘制部分，便于单独渲染测试。"""

    def __init__(self):
        self.api = _api()
        ncm = NONCLIENTMETRICSW()
        ncm.cbSize = ctypes.sizeof(ncm)
        if not self.api.SystemParametersInfoW(SPI_GETNONCLIENTMETRICS, ncm.cbSize, ctypes.byref(ncm), 0):
            raise OSError("SystemParametersInfo 失败")
        lf = ncm.lfMenuFont
        self.font = self.api.CreateFontIndirectW(ctypes.byref(lf))
        lf_bold = LOGFONTW.from_buffer_copy(lf)
        lf_bold.lfWeight = 700
        self.font_bold = self.api.CreateFontIndirectW(ctypes.byref(lf_bold))
        self.menu_brush = self.api.CreateSolidBrush(self.api.GetSysColor(COLOR_MENU))
        self.hover_brush = self.api.CreateSolidBrush(rgb(HOVER_BG))
        self._unit = None

    def unit(self, hdc) -> int:
        """以菜单字体高度为基准的间距单位，自动跟随 DPI/字号。"""
        if self._unit is None:
            r = wintypes.RECT()
            old = self.api.SelectObject(hdc, self.font)
            self.api.DrawTextW(hdc, "汉Ag", -1, ctypes.byref(r), DT_CALCRECT | DT_SINGLELINE)
            self.api.SelectObject(hdc, old)
            self._unit = max(1, r.bottom - r.top)
        return self._unit

    def measure(self, text: str, bold: bool) -> tuple[int, int]:
        hdc = self.api.GetDC(None)
        try:
            u = self.unit(hdc)
            r = wintypes.RECT()
            old = self.api.SelectObject(hdc, self.font_bold if bold else self.font)
            self.api.DrawTextW(hdc, text, -1, ctypes.byref(r), DT_CALCRECT | DT_SINGLELINE)
            self.api.SelectObject(hdc, old)
            w = (r.right - r.left) + int(u * 2.6) + int(u * 1.2)   # 左侧留勾选位 + 右侧留白
            return w, int(u * 1.75)
        finally:
            self.api.ReleaseDC(None, hdc)

    def draw(self, hdc, rc: wintypes.RECT, text: str, *, selected: bool, disabled: bool,
             checked: bool, bold: bool) -> None:
        a = self.api
        u = self.unit(hdc)
        a.FillRect(hdc, ctypes.byref(rc), self.menu_brush)
        hover = selected and not disabled
        if hover:
            pad = max(2, u // 5)
            old_b = a.SelectObject(hdc, self.hover_brush)
            old_p = a.SelectObject(hdc, a.GetStockObject(NULL_PEN))
            a.RoundRect(hdc, rc.left + pad, rc.top + 1, rc.right - pad + 1, rc.bottom, u // 2, u // 2)
            a.SelectObject(hdc, old_b)
            a.SelectObject(hdc, old_p)
        if disabled:
            fg = a.GetSysColor(COLOR_GRAYTEXT)
        elif hover:
            fg = rgb(HOVER_FG)
        else:
            fg = a.GetSysColor(COLOR_MENUTEXT)
        if checked:
            self._check(hdc, rc, u, rgb(HOVER_FG) if hover else rgb(CHECK_COLOR))
        a.SetBkMode(hdc, TRANSPARENT)
        a.SetTextColor(hdc, fg)
        old_f = a.SelectObject(hdc, self.font_bold if bold else self.font)
        tr = wintypes.RECT(rc.left + int(u * 2.6), rc.top, rc.right - u, rc.bottom)
        a.DrawTextW(hdc, text, -1, ctypes.byref(tr), DT_SINGLELINE | DT_VCENTER | DT_LEFT | DT_HIDEPREFIX)
        a.SelectObject(hdc, old_f)

    def _check(self, hdc, rc, u, color) -> None:
        a = self.api
        pen = a.CreatePen(PS_SOLID, max(2, u // 7), color)
        old = a.SelectObject(hdc, pen)
        cx, cy = rc.left + int(u * 1.3), (rc.top + rc.bottom) // 2
        s = u * 0.32
        a.MoveToEx(hdc, int(cx - s), int(cy), None)
        a.LineTo(hdc, int(cx - s * 0.25), int(cy + s * 0.7))
        a.LineTo(hdc, int(cx + s * 1.05), int(cy - s * 0.75))
        a.SelectObject(hdc, old)
        a.DeleteObject(pen)


def icon_class():
    """返回带自绘菜单的 Icon 类；非 Windows 或初始化失败时返回原版 pystray.Icon。"""
    import pystray
    if sys.platform != "win32":
        return pystray.Icon
    try:
        from pystray import _win32
        from pystray._util import win32 as pw
        painter = MenuPainter()
    except Exception as e:  # noqa: BLE001
        log.warning("自绘菜单不可用，使用系统菜单：%s", e)
        return pystray.Icon

    class OwnerDrawIcon(_win32.Icon):
        def __init__(self, *a, **kw):
            self._od_items: dict[int, tuple[str, bool]] = {}
            self._menu_lock = threading.RLock()
            self._menu_open = self._menu_dirty = False
            super().__init__(*a, **kw)
            self._message_handlers[WM_MEASUREITEM] = self._on_measure
            self._message_handlers[WM_DRAWITEM] = self._on_draw
            self._message_handlers[WM_CANCELMODE] = lambda w, l: painter.api.EndMenu()

        def _mark_ready(self):
            # 弹出菜单的宿主是 _menu_hwnd，原版没登记它，自绘消息会收不到
            self._HWND_TO_ICON[self._menu_hwnd] = self
            super()._mark_ready()

        # 托盘每 0.5 s 刷新一次菜单，原版会直接销毁旧菜单；如果它正打开着，子菜单就弹不出来了。
        # 所以打开期间只记下“需要刷新”，关闭后再重建。
        def _on_notify(self, wparam, lparam):
            with self._menu_lock:
                self._menu_open = True
            try:
                return super()._on_notify(wparam, lparam)
            finally:
                with self._menu_lock:
                    self._menu_open = False
                    if self._menu_dirty:
                        self._update_menu()

        def _stop(self):
            # 菜单开着时（例如按了退出热键），消息循环卡在菜单里，要先关掉菜单才能退出
            pw.PostMessage(self._menu_hwnd, WM_CANCELMODE, 0, 0)
            super()._stop()

        def _update_menu(self):
            with self._menu_lock:
                self._menu_dirty = self._menu_open
                if not self._menu_open:
                    super()._update_menu()

        def _create_menu(self, descriptors, callbacks):
            hmenu = super()._create_menu(descriptors, callbacks)
            if hmenu:
                mi = MENUINFO(cbSize=ctypes.sizeof(MENUINFO), fMask=MIM_BACKGROUND, hbrBack=painter.menu_brush)
                painter.api.SetMenuInfo(hmenu, ctypes.byref(mi))
            return hmenu

        def _create_menu_item(self, descriptor, callbacks):
            mii = super()._create_menu_item(descriptor, callbacks)
            if descriptor is not pystray.Menu.SEPARATOR:
                self._od_items[mii.wID] = (descriptor.text, bool(descriptor.default))
                mii.fType |= MFT_OWNERDRAW
                mii.fMask |= MIIM_DATA
                mii.dwItemData = mii.wID
            return mii

        def _on_measure(self, wparam, lparam):
            try:
                ms = MEASUREITEMSTRUCT.from_address(lparam)
                if ms.CtlType != ODT_MENU or ms.itemData not in self._od_items:
                    return 0
                text, bold = self._od_items[ms.itemData]
                ms.itemWidth, ms.itemHeight = painter.measure(text, bold)
                return 1
            except Exception:  # noqa: BLE001
                log.exception("菜单测量失败")
                return 0

        def _on_draw(self, wparam, lparam):
            try:
                ds = DRAWITEMSTRUCT.from_address(lparam)
                if ds.CtlType != ODT_MENU or ds.itemData not in self._od_items:
                    return 0
                text, bold = self._od_items[ds.itemData]
                st = ds.itemState
                painter.draw(ds.hDC, ds.rcItem, text, selected=bool(st & ODS_SELECTED),
                             disabled=bool(st & (ODS_GRAYED | ODS_DISABLED)),
                             checked=bool(st & ODS_CHECKED), bold=bold)
                return 1
            except Exception:  # noqa: BLE001
                log.exception("菜单绘制失败")
                return 0

    return OwnerDrawIcon
