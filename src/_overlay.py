# -*- coding: utf-8 -*-
"""整屏分层窗口字幕层（GDI + UpdateLayeredWindow）。

为什么不用 Tk 画：
    Tk 的 -transparentcolor 是「颜色键」透明，每次改字都要重画整块分层窗口，
    底层游戏还在每帧重组，屏幕上就是一块黑一下。UpdateLayeredWindow 是把整张
    预乘 alpha 的位图原子换上去，没有擦背景、没有逐控件失效，也不改 Z 序。

接口：
    ov = Overlay()
    ov.render([{'rect': (x, y, w, h),
                'lines': [{'text': '...', 'rgb': (255,255,255), 'px': 54,
                           'bold': True, 'align': 'e'|'center'|'w'}],
                'plate': (13, 19, 30, 0)}])      # plate 的 a=0 就是纯透明底
    ov.clear(); ov.show(); ov.hide(); ov.close()
"""
import ctypes
import time
import ctypes.wintypes as wt
import numpy as np

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32

ULW_ALPHA = 0x02
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WS_EX_TOPMOST = 0x00000008
WS_POPUP = 0x80000000


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [('BlendOp', ctypes.c_ubyte), ('BlendFlags', ctypes.c_ubyte),
                ('SourceConstantAlpha', ctypes.c_ubyte), ('AlphaFormat', ctypes.c_ubyte)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [('biSize', wt.DWORD), ('biWidth', ctypes.c_long),
                ('biHeight', ctypes.c_long), ('biPlanes', wt.WORD),
                ('biBitCount', wt.WORD), ('biCompression', wt.DWORD),
                ('biSizeImage', wt.DWORD), ('biXPelsPerMeter', ctypes.c_long),
                ('biYPelsPerMeter', ctypes.c_long), ('biClrUsed', wt.DWORD),
                ('biClrImportant', wt.DWORD)]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [('bmiHeader', BITMAPINFOHEADER), ('bmiColors', wt.DWORD * 3)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [('style', wt.UINT), ('lpfnWndProc', ctypes.c_void_p),
                ('cbClsExtra', ctypes.c_int), ('cbWndExtra', ctypes.c_int),
                ('hInstance', wt.HINSTANCE), ('hIcon', wt.HICON),
                ('hCursor', wt.HANDLE), ('hbrBackground', wt.HBRUSH),
                ('lpszMenuName', wt.LPCWSTR), ('lpszClassName', wt.LPCWSTR)]


WNDPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, ctypes.c_ssize_t)

# 64 位句柄必须显式声明 restype，否则 ctypes 按 32 位 int 收。
# 最致命的是 GetModuleHandleW：pythonw 走 ASLR，基址一旦 > 2 GB 就被截成负数，
# 塞进 WNDCLASSW.hInstance 后 RegisterClassW 拿到的是野指针，
# 直接 AccessViolation（只在部分启动时炸，所以平时不显）。
k32 = ctypes.windll.kernel32
k32.GetModuleHandleW.restype = ctypes.c_void_p
k32.GetModuleHandleW.argtypes = [wt.LPCWSTR]
user32.RegisterClassW.restype = wt.ATOM
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.CreateWindowExW.restype = wt.HWND
user32.CreateWindowExW.argtypes = [wt.DWORD, wt.LPCWSTR, wt.LPCWSTR, wt.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                   wt.HWND, wt.HMENU, wt.HINSTANCE, wt.LPVOID]
user32.UpdateLayeredWindow.restype = wt.BOOL
user32.UpdateLayeredWindow.argtypes = [wt.HWND, wt.HDC, ctypes.POINTER(wt.POINT),
                                       ctypes.POINTER(wt.SIZE), wt.HDC,
                                       ctypes.POINTER(wt.POINT), wt.COLORREF,
                                       ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.CreateCompatibleBitmap.restype = wt.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateDIBSection.restype = wt.HBITMAP
gdi32.CreateDIBSection.argtypes = [wt.HDC, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                   ctypes.POINTER(ctypes.c_void_p), wt.HANDLE, wt.DWORD]
gdi32.SelectObject.restype = wt.HANDLE
gdi32.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
gdi32.DeleteObject.restype = wt.BOOL
gdi32.DeleteObject.argtypes = [wt.HANDLE]
# 文本光栅化那几个也得声明：HDC/HFONT 都是 64 位句柄，
# 不声明 restype/argtypes 时 ctypes 按 32 位 int 传，基址高时直接 OverflowError。
gdi32.CreateFontW.restype = wt.HFONT
gdi32.CreateFontW.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD,
                              wt.DWORD, wt.DWORD, wt.DWORD, wt.DWORD, wt.LPCWSTR]
gdi32.CreateCompatibleDC.restype = wt.HDC
gdi32.CreateCompatibleDC.argtypes = [wt.HDC]
gdi32.DeleteDC.restype = wt.BOOL
gdi32.DeleteDC.argtypes = [wt.HDC]
user32.DrawTextW.restype = ctypes.c_int
user32.DrawTextW.argtypes = [wt.HDC, wt.LPCWSTR, ctypes.c_int, ctypes.POINTER(wt.RECT), wt.UINT]
# PatBlt / SetBkMode / SetTextColor / SetTextAlign 都在 gdi32，不在 user32；
# 和上面一样，HDC 不声明就会按 32 位截断，蒙版画不出来 —— 屏幕上一个字都没有。
gdi32.PatBlt.restype = wt.BOOL
gdi32.PatBlt.argtypes = [wt.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         ctypes.c_int, wt.DWORD]
gdi32.SetBkMode.restype = ctypes.c_int
gdi32.SetBkMode.argtypes = [wt.HDC, ctypes.c_int]
gdi32.SetTextColor.restype = wt.COLORREF
gdi32.SetTextColor.argtypes = [wt.HDC, wt.COLORREF]
gdi32.SetTextAlign.restype = wt.UINT
gdi32.SetTextAlign.argtypes = [wt.HDC, wt.UINT]


def _dib(hdc, w, h):
    """建一张 32bpp top-down DIB，返回 (hbitmap, bits_ptr)。"""
    bi = BITMAPINFO()
    bi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
    bi.bmiHeader.biWidth = w
    bi.bmiHeader.biHeight = -h
    bi.bmiHeader.biPlanes = 1
    bi.bmiHeader.biBitCount = 32
    bi.bmiHeader.biCompression = 0          # BI_RGB
    ptr = ctypes.c_void_p()
    hbm = gdi32.CreateDIBSection(hdc, ctypes.byref(bi), 0, ctypes.byref(ptr), None, 0)
    return hbm, ptr


class Overlay:
    def __init__(self):
        # 覆盖整个虚拟桌面（多屏时起点可能是负数），字幕才能放到副屏
        self.vx = user32.GetSystemMetrics(76)
        self.vy = user32.GetSystemMetrics(77)
        self.sw = user32.GetSystemMetrics(78)
        self.sh = user32.GetSystemMetrics(79)
        if self.sw <= 0 or self.sh <= 0:
            self.vx = self.vy = 0
            self.sw = user32.GetSystemMetrics(0)
            self.sh = user32.GetSystemMetrics(1)
        hinst = k32.GetModuleHandleW(None)
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, ctypes.c_ssize_t]
        self._proc = WNDPROC(lambda h, m, w, l: user32.DefWindowProcW(h, m, w, l))
        cls = WNDCLASSW()
        cls.lpfnWndProc = ctypes.cast(self._proc, ctypes.c_void_p)
        cls.hInstance = hinst
        cls.lpszClassName = 'FishSubOverlay'
        cls.hCursor = 0
        cls.hbrBackground = 0
        try:
            user32.RegisterClassW(ctypes.byref(cls))
        except Exception:
            pass
        ex = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
              | WS_EX_NOACTIVATE | WS_EX_TOPMOST)
        self.hwnd = user32.CreateWindowExW(ex, 'FishSubOverlay', 'FishSubOverlay',
                                           WS_POPUP, self.vx, self.vy, self.sw, self.sh,
                                           None, None, hinst, None)
        self.hdc_win = gdi32.CreateCompatibleDC(None)
        self.hbm, self.bits = _dib(self.hdc_win, self.sw, self.sh)
        self.old = gdi32.SelectObject(self.hdc_win, self.hbm)
        self.buf = np.zeros((self.sh, self.sw, 4), dtype=np.uint8)   # BGRA 预乘
        self._visible = False
        self._empty = True

    # ---------- 内部：把一段文字画成 alpha 蒙版
    def _mask(self, text, px, bold, w, h, align, dx=0, left=None):
        hdc = gdi32.CreateCompatibleDC(None)
        hbm, ptr = _dib(hdc, w, h)
        gdi32.SelectObject(hdc, hbm)
        # 黑底
        gdi32.PatBlt(hdc, 0, 0, w, h, 0x00000042)          # BLACKNESS
        gdi32.SetBkMode(hdc, 1)                            # TRANSPARENT
        gdi32.SetTextColor(hdc, 0x00FFFFFF)
        gdi32.SetTextAlign(hdc, 0)
        font = gdi32.CreateFontW(-px, 0, 0, 0, 700 if bold else 400, 0, 0, 0,
                                 1, 0, 0, 0, 0, 'Microsoft YaHei UI')
        gdi32.SelectObject(hdc, font)
        layout = wt.RECT(int(left) if left is not None else 0, 0, w, h)
        flags = 0x00000020 | 0x00000004 | 0x00000800          # SINGLELINE|VCENTER|NOPREFIX
        if left is not None:
            pass                                             # 指定左起点（已算好居中 + 偏移）
        elif align == 'e':
            flags |= 0x00000002                              # RIGHT
        elif align == 'center':
            flags |= 0x00000001                              # CENTER
        user32.DrawTextW(hdc, ctypes.c_wchar_p(text or ''), -1, ctypes.byref(layout), flags)
        arr = np.ctypeslib.as_array(ctypes.cast(ptr, ctypes.POINTER(ctypes.c_ubyte)),
                                    shape=(w * h * 4,)).reshape(h, w, 4)
        cov = (arr[:, :, 2].astype(np.float32) / 255.0)      # R 通道就是覆盖度
        gdi32.DeleteObject(font)
        gdi32.DeleteDC(hdc)
        gdi32.DeleteObject(hbm)
        return cov

    def text_width(self, text, px, bold=False):
        if not (text or '').strip():
            return 0
        hdc = gdi32.CreateCompatibleDC(None)
        font = gdi32.CreateFontW(-px, 0, 0, 0, 700 if bold else 400, 0, 0, 0,
                                 1, 0, 0, 0, 0, 'Microsoft YaHei UI')
        gdi32.SelectObject(hdc, font)
        layout = wt.RECT(0, 0, 4096, px * 3)
        user32.DrawTextW(hdc, ctypes.c_wchar_p(text), -1, ctypes.byref(layout),
                         0x00000020 | 0x00000400 | 0x00000800)     # SINGLELINE|CALCRECT|NOPREFIX
        gdi32.DeleteObject(font)
        gdi32.DeleteDC(hdc)
        return max(0, int(layout.right - layout.left))

    # ---------- 对外
    def render(self, items):
        self.buf[:] = 0
        k = getattr(self, 'scale', 1.0)
        for it in items:
            x, y, w, h = [int(round(v * k)) for v in it['rect']]
            if w <= 2 or h <= 2 or x >= self.sw or y >= self.sh:
                continue
            w = min(w, self.sw - max(0, x))
            h = min(h, self.sh - max(0, y))
            if w <= 2 or h <= 2:
                continue
            x = max(0, x)
            y = max(0, y)
            plate = it.get('plate') or (0, 0, 0, 0)
            pr, pg, pb, pa = plate
            dst = self.buf[y:y + h, x:x + w].astype(np.float32)   # 工作副本（最后写回）
            if pa > 0:
                a0 = pa / 255.0
                dst[:, :, 0] = pb * a0
                dst[:, :, 1] = pg * a0
                dst[:, :, 2] = pr * a0
                dst[:, :, 3] = pa
            for ln in it.get('lines', []):
                text = ln.get('text') or ''
                if not text.strip():
                    continue
                px = max(10, int(round(ln.get('px', 40) * k)))
                lh = max(px + 2, int(round(ln.get('lineH', px * 1.28))))
                lw = w
                _dx = int(ln.get('dx', 0) or 0)
                _left = None
                if _dx:
                    # 先按对齐方式算起点，再右移 dx：补偿全角标点，但不破坏右对齐
                    _tw = self.text_width(text, px, ln.get('bold', False))
                    if ln.get('align', 'center') == 'e':
                        _left = max(0, int(lw - _tw) + _dx)
                    else:
                        _left = max(0, int((lw - _tw) // 2) + _dx)
                cov = self._mask(text, px, ln.get('bold', False), lw, lh,
                                 ln.get('align', 'center'), 0, _left)
                r, g, b = ln.get('rgb', (255, 255, 255))
                oy = int(round(ln.get('y', 0) * k))
                if oy + lh > h:
                    break
                reg = dst[oy:oy + lh]
                # 先铺一层 1px 外扩的暗影（不需要底板也能压在亮背景上）
                if lh == cov.shape[0] and w == cov.shape[1]:
                    sh = cov.copy()
                    _hh, _ww = cov.shape
                    for dx, dy in ((1, 0), (-1, 0), (0, 1), (0, -1), (1, 1), (-1, -1), (1, -1), (-1, 1)):
                        out = np.zeros_like(cov)          # 不用 np.roll：它会把右列卷到左列
                        out[max(0, -dy):_hh + min(0, -dy), max(0, -dx):_ww + min(0, -dx)] = \
                            cov[max(0, dy):_hh + min(0, dy), max(0, dx):_ww + min(0, dx)]
                        np.maximum(sh, out, out=sh)
                    c = sh * 0.62
                    reg[:, :, 0] *= (1 - c)
                    reg[:, :, 1] *= (1 - c)
                    reg[:, :, 2] *= (1 - c)
                    reg[:, :, 3] = c * 255 + reg[:, :, 3] * (1 - c)
                c = cov
                reg[:, :, 0] = b * c + reg[:, :, 0] * (1 - c)
                reg[:, :, 1] = g * c + reg[:, :, 1] * (1 - c)
                reg[:, :, 2] = r * c + reg[:, :, 2] * (1 - c)
                reg[:, :, 3] = c * 255 + reg[:, :, 3] * (1 - c)
            self.buf[y:y + h, x:x + w] = np.clip(dst, 0, 255).astype(np.uint8)
        np.copyto(np.ctypeslib.as_array(ctypes.cast(self.bits, ctypes.POINTER(ctypes.c_ubyte)),
                                        shape=(self.sh * self.sw * 4,)).reshape(self.sh, self.sw, 4),
                  self.buf)
        self._empty = not items
        self._blit()

    def _blit(self):
        src = wt.POINT(0, 0)
        dst = wt.POINT(self.vx, self.vy)
        size = wt.SIZE(self.sw, self.sh)
        bf = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
        user32.UpdateLayeredWindow(self.hwnd, None, ctypes.byref(dst), ctypes.byref(size),
                                   self.hdc_win, ctypes.byref(src), 0, ctypes.byref(bf), ULW_ALPHA)

    def render_all(self, items):
        # 前台不是游戏时，一帧都不画：否则每来一条新字幕就会在被压住的窗口上闪一下
        if getattr(self, 'allow', None) and not self.allow():
            self._empty_ts = 0.0
            self.clear()
            self.hide()
            return
        items = [i for i in (items or []) if i and i.get('lines')]
        if not items:
            # 全部空了也别立刻闪掉：等 0.4 秒，仍空才隐藏
            if not getattr(self, '_empty_ts', 0.0):
                self._empty_ts = time.time()
                return
            if time.time() - self._empty_ts < 0.4:
                return
            self._empty_ts = 0.0
            self._last_sig = None
            self.clear()
            self.hide()
            return
        self._empty_ts = 0.0
        try:
            sig = repr(items)
            if sig == getattr(self, '_last_sig', None) and self._visible:
                return                      # 内容没变，一帧都不重画
            self._last_sig = sig
            self.render(items)
            self.show()
        except Exception as e:
            import traceback
            traceback.print_exc()
            with open('overlay_err.log', 'a', encoding='utf-8') as f:
                f.write('%s %r\n' % (__import__('time').strftime('%H:%M:%S'), e))

    def show(self):
        user32.ShowWindow(self.hwnd, 8)          # SW_SHOWNA（不抢焦点）
        self._visible = True
        self._blit()

    def hide(self):
        if self._visible:
            user32.ShowWindow(self.hwnd, 0)
            self._visible = False

    def clear(self):
        self.buf[:] = 0
        self._blit()

    def close(self):
        try:
            gdi32.SelectObject(self.hdc_win, self.old)
            gdi32.DeleteObject(self.hbm)
            gdi32.DeleteDC(self.hdc_win)
            user32.DestroyWindow(self.hwnd)
        except Exception:
            pass
