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
import os
import time
import ctypes.wintypes as wt
import numpy as np

# ---------- 图标（Veyra QML Canvas 路径光栅化来的 96x96 uint8，预存 .npy 免 PIL 依赖）
_ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'assets', 'icons', 'hud', 'npy')
_ICON_BASE = {}
_ICON_CACHE = {}


def _bilinear(img, n):
    """float32 (h,w) → (n,n)，中心对齐双线性。"""
    h, w = img.shape
    ys = (np.arange(n) + 0.5) * h / n - 0.5
    xs = (np.arange(n) + 0.5) * w / n - 0.5
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    wy = np.clip(ys - y0, 0.0, 1.0)[:, None].astype(np.float32)
    wx = np.clip(xs - x0, 0.0, 1.0)[None, :].astype(np.float32)
    y0c = np.clip(y0, 0, h - 1)
    y1c = np.clip(y0 + 1, 0, h - 1)
    x0c = np.clip(x0, 0, w - 1)
    x1c = np.clip(x0 + 1, 0, w - 1)
    a = img[y0c][:, x0c] * (1 - wx) * (1 - wy) + img[y0c][:, x1c] * wx * (1 - wy)
    b = img[y1c][:, x0c] * (1 - wx) * wy + img[y1c][:, x1c] * wx * wy
    return (a + b).astype(np.float32)


def _icon_alpha(name, size):
    """取图标 alpha（0..1 float32，size×size）；查不到返回 None。"""
    if not name:
        return None
    key = (name, size)
    hit = _ICON_CACHE.get(key)
    if hit is not None:
        return hit
    base = _ICON_BASE.get(name)
    if base is None:
        p = os.path.join(_ICON_DIR, name + '.npy')
        if not os.path.exists(p):
            _ICON_BASE[name] = False
            return None
        try:
            base = np.load(p).astype(np.float32) / 255.0
        except Exception:
            _ICON_BASE[name] = False
            return None
        _ICON_BASE[name] = base
    if base is False:
        return None
    a = base if base.shape == (size, size) else _bilinear(base, size)
    if len(_ICON_CACHE) > 400:
        _ICON_CACHE.clear()
    _ICON_CACHE[key] = a
    return a


def icon_width(name, size):
    """外部算宽度用：图标存在就返回 size，否则 0。"""
    return int(size) if _icon_alpha(name, int(size)) is not None else 0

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
        # \ufffc 是图标占位符，不是窄字符；留在里面会被量成一个大方块，
        # 面板宽度直接算到两千多像素、整块被撑出屏幕
        text = (text or '').replace('\ufffc', '')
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
    def _put_icon(self, reg, name, size, ix, iy, rgb):
        a = _icon_alpha(name, size)
        if a is None:
            return
        h2, w2 = a.shape
        # 图形本身在画布里可能偏上（直升机、墓碑都这样），按真实包围盒补一次垂直居中
        _ys, _xs = np.nonzero(a > 16)
        if _ys.size:
            _dy = int(round(h2 / 2.0 - (_ys.min() + _ys.max() + 1) / 2.0))
            if _dy > 0:
                _s = np.zeros_like(a); _s[_dy:] = a[:h2 - _dy]; a = _s
            elif _dy < 0:
                _s = np.zeros_like(a); _s[:_dy] = a[-_dy:]; a = _s
        if ix < 0 or iy < 0 or iy + h2 > reg.shape[0] or ix + w2 > reg.shape[1]:
            return
        sub = reg[iy:iy + h2, ix:ix + w2]
        c = a
        sub[..., 0] = rgb[2] * c + sub[..., 0] * (1 - c)
        sub[..., 1] = rgb[1] * c + sub[..., 1] * (1 - c)
        sub[..., 2] = rgb[0] * c + sub[..., 2] * (1 - c)
        sub[..., 3] = c * 255 + sub[..., 3] * (1 - c)

    def _put_cov(self, reg, cov, rgb):
        r, g, b = rgb
        if reg.shape[0] == cov.shape[0] and reg.shape[1] == cov.shape[1]:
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
                _base_left = 0
                _bold = ln.get('bold', False)
                _al = ln.get('align', 'center')
                _ics = ln.get('icons')
                if _ics is None:
                    _ic1 = ln.get('icon') or ''
                    _ics = [_ic1] if _ic1 else []
                if _ics or '\ufffc' in (text or ''):
                    # 一行可挂多个图标：text 里用 U+FFFC 占位，图标按顺序从左往右排。
                    # 外观行「\ufffc白人男性 · 上装… \ufffc载具 未知车辆」就是两个图标一行。
                    _isz = max(8, int(round((ln.get('iconSize') or px * 1.15) * k)))
                    _gap = max(2, int(round(px * 0.26)))
                    _t = text or ''
                    if _ics and '\ufffc' not in _t:
                        _t = '\ufffc' + _t          # 单图标 = 行首图标
                    _segs = _t.split('\ufffc')
                    _parts, _tot = [], 0
                    for _si, _sg in enumerate(_segs):
                        if _si:
                            _nm = _ics[_si - 1] if _si - 1 < len(_ics) else ''
                            if _nm:
                                _parts.append(('i', _nm, 0))
                                _tot += _isz + _gap
                        if _sg:
                            _sw = self.text_width(_sg, px, _bold)
                            _parts.append(('t', _sg, _sw))
                            _tot += _sw
                    if _al == 'e':
                        _cx = max(0, int(lw - _tot))
                    elif _al in ('w', 'left'):
                        _cx = 0
                    else:
                        _cx = max(0, int((lw - _tot) // 2))
                    _cx = max(0, _cx + _dx)
                    oy = int(round(ln.get('y', 0) * k))
                    if oy + lh > h:
                        break
                    reg = dst[oy:oy + lh]
                    _rgb = ln.get('rgb', (255, 255, 255))
                    for _pp in _parts:
                        if _pp[0] == 'i':
                            self._put_icon(reg, _pp[1], _isz, _cx, max(0, (lh - _isz) // 2), _rgb)
                            _cx += _isz + _gap
                        else:
                            self._put_cov(reg, self._mask(_pp[1], px, _bold, lw, lh, 'w', 0, _cx), _rgb)
                            _cx += _pp[2]
                else:
                    _ic = ln.get('icon') or ''
                    _isz = 0
                    _gap = 0
                    if _ic:
                        _isz = max(8, int(round((ln.get('iconSize') or px * 1.15) * k)))
                        _gap = max(2, int(round(px * 0.26)))
                    if _dx or _ic:
                        # 先按对齐方式算起点，再右移 dx：补偿全角标点，但不破坏右对齐
                        _tw = self.text_width(text, px, ln.get('bold', False))
                        _al = ln.get('align', 'center')
                        _lead = (_isz + _gap) if _ic else 0
                        _tot = _lead + _tw
                        if _al == 'e':
                            _base_left = max(0, int(lw - _tot))
                        elif _al in ('w', 'left'):
                            _base_left = 0
                        else:
                            _base_left = max(0, int((lw - _tot) // 2))
                        _left = max(0, _base_left + _lead + _dx)
                    cov = self._mask(text, px, ln.get('bold', False), lw, lh,
                                     ln.get('align', 'center'), 0, _left)
                    r, g, b = ln.get('rgb', (255, 255, 255))
                    oy = int(round(ln.get('y', 0) * k))
                    if oy + lh > h:
                        break
                    reg = dst[oy:oy + lh]
                    # 行内图标：画在文字左侧，垂直居中在这行里（颜色跟随该行 rgb）
                    if _ic:
                        _alpha = _icon_alpha(_ic, _isz)
                        if _alpha is not None:
                            _iy = max(0, (lh - _isz) // 2)
                            _ix = int(_base_left)
                            _h2, _w2 = _alpha.shape
                            if _ix >= 0 and _iy + _h2 <= reg.shape[0] and _ix + _w2 <= reg.shape[1]:
                                _sub = reg[_iy:_iy + _h2, _ix:_ix + _w2]
                                _r, _g, _b = ln.get('rgb', (255, 255, 255))
                                _c = _alpha
                                _sub[..., 0] = _b * _c + _sub[..., 0] * (1 - _c)
                                _sub[..., 1] = _g * _c + _sub[..., 1] * (1 - _c)
                                _sub[..., 2] = _r * _c + _sub[..., 2] * (1 - _c)
                                _sub[..., 3] = _c * 255 + _sub[..., 3] * (1 - _c)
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
            # 不 SW_HIDE：无边框全屏下，topmost 分层窗口一旦隐藏，topmost 那条带
            # 就还给了任务栏，它会立刻压到游戏前面露一截。clear() 现在真的会擦
            # 屏（补了写回），窗口留着不画东西，任务栏也就没机会往上挤。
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
        # 清零后必须写回 DIB 再 blit：只改 buf 不改 bits，UpdateLayeredWindow
        # 刷上去的还是上一帧，屏幕永远擦不掉（1.7.9.1 靠后面的 hide() 掩盖了这个洞）。
        np.copyto(np.ctypeslib.as_array(ctypes.cast(self.bits, ctypes.POINTER(ctypes.c_ubyte)),
                                        shape=(self.sh * self.sw * 4,)).reshape(self.sh, self.sw, 4),
                  self.buf)
        self._empty = True
        self._blit()

    def close(self):
        try:
            gdi32.SelectObject(self.hdc_win, self.old)
            gdi32.DeleteObject(self.hbm)
            gdi32.DeleteDC(self.hdc_win)
            user32.DestroyWindow(self.hwnd)
        except Exception:
            pass
