"""从 Veyra 引擎的 QML Canvas 图标路径，光栅化成 FishSub 可用的 alpha 资材。

源：E:\\Veyra-LocalizationPlus-2.2.5.2-NVIDIA\\app\\qml\\Veyra\\overlay\\PoliceChannelOverlay.qml
  - :1794 视觉状态图标（18x18 坐标系，眼/划掉眼/搜索弧/菱形/报告框/横杠）
  - :1993 载具图标（14x14：car/foot/boat/aircraft）
  - :2110 定位针（14x14）
  - :2182 外观 T 恤（18x14，ctx.translate(2,0)）
  - :3129 说话人（12x12：调度耳机 / 警员对讲机 / 空中调度塔 / 空中单位 / 军方盾 / 信号柱）

输出：
  assets/icons/hud/*.png     36x36 灰度（预览 / GUI 用）
  assets/icons/hud/npy/*.npy 96x96 uint8（运行时用，_overlay.py 直接 np.load，零依赖）
"""
import os, math
import numpy as np
from PIL import Image, ImageDraw

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(ROOT, 'assets', 'icons', 'hud')
NPY = os.path.join(OUT, 'npy')

PNG_S = 36      # 预览边长
NPY_S = 96      # 运行时基准边长（只做缩小，质量好）
SS = 4          # 超采样


class Ctx:
    """把 QML Canvas 的 2D 调用翻译成 PIL 绘制，源坐标系缩放到任意边长。"""

    def __init__(self, sw, sh, size, zoom=1.0):
        self.sw, self.sh = sw, sh
        self.S = size
        self.k = size / max(sw, sh) * zoom
        self.im = Image.new('L', (size * SS, size * SS), 0)
        self.d = ImageDraw.Draw(self.im)
        self.s = self.k * SS
        self.ox = (size - sw * self.k) / 2
        self.oy = (size - sh * self.k) / 2
        self.alpha = 1.0
        self.lw = 1.35

    def _p(self, x, y):
        # ox/oy 是像素量（源坐标单位），不能跟着 k 再乘一次
        return (x * self.s + self.ox * SS, y * self.s + self.oy * SS)

    def _w(self, w=None):
        return max(1, int(round((self.lw if w is None else w) * self.s)))

    def line(self, pts, width=None):
        pp = [self._p(x, y) for x, y in pts]
        self.d.line(pp, fill=int(255 * self.alpha), width=self._w(width), joint='curve')

    def stroke(self, pts, width=None):
        self.line(pts, width)

    def poly(self, pts, close=False):
        q = list(pts) + ([pts[0]] if close else [])
        self.line(q)

    def dot(self, cx, cy, r):
        x, y = self._p(cx, cy)
        self.d.ellipse([x - r * self.s, y - r * self.s, x + r * self.s, y + r * self.s],
                       fill=int(255 * self.alpha))

    def ring(self, cx, cy, r):
        x, y = self._p(cx, cy)
        self.d.ellipse([x - r * self.s, y - r * self.s, x + r * self.s, y + r * self.s],
                       outline=int(255 * self.alpha), width=self._w())

    def arc(self, cx, cy, r, a0, a1):
        x, y = self._p(cx, cy)
        self.d.arc([x - r * self.s, y - r * self.s, x + r * self.s, y + r * self.s],
                   math.degrees(a0), math.degrees(a1), fill=int(255 * self.alpha), width=self._w())

    def rect(self, x0, y0, x1, y1):
        a, b = self._p(x0, y0)
        c, d = self._p(x1, y1)
        self.d.rectangle([a, b, c, d], outline=int(255 * self.alpha), width=self._w())

    def fillrect(self, x0, y0, x1, y1):
        a, b = self._p(x0, y0)
        c, d = self._p(x1, y1)
        self.d.rectangle([a, b, c, d], fill=int(255 * self.alpha))

    def fillpoly(self, pts):
        self.d.polygon([self._p(x, y) for x, y in pts], fill=int(255 * self.alpha))

    def oval(self, cx, cy, rx, ry):
        x, y = self._p(cx, cy)
        self.d.ellipse([x - rx * self.s, y - ry * self.s, x + rx * self.s, y + ry * self.s],
                       fill=int(255 * self.alpha))

    def qbez(self, p0, p1, p2, n=24):
        out = []
        for i in range(n + 1):
            t = i / n
            u = 1 - t
            out.append((u * u * p0[0] + 2 * u * t * p1[0] + t * t * p2[0],
                        u * u * p0[1] + 2 * u * t * p1[1] + t * t * p2[1]))
        return out

    def image(self):
        return self.im.resize((self.S, self.S), Image.LANCZOS)


# --- 18x18 视觉状态 -----------------------------------------------------------
def eye(regained=False):
    def f(size, zoom=1.0):
        c = Ctx(18, 18, size, zoom)
        w = h = 18.0
        cx = cy = 9.0
        c.lw = 1.75
        lid = [(1.5, cy)] + c.qbez((1.5, cy), (cx, 2.2), (w - 1.5, cy)) + \
              c.qbez((w - 1.5, cy), (cx, h - 2.2), (1.5, cy))
        c.stroke(lid)
        c.dot(cx, cy, 3.1)
        if regained:
            c.lw = 1.15
            c.ring(cx, cy, 5.4)
        return c
    return f


def eye_lost(size, zoom=1.0):
    c = Ctx(18, 18, size, zoom)
    w = h = 18.0
    cx = cy = 9.0
    c.lw = 1.75
    c.alpha = 0.72
    lid = [(2, cy)] + c.qbez((2, cy), (cx, 3), (w - 2, cy)) + \
          c.qbez((w - 2, cy), (cx, h - 3), (2, cy))
    c.stroke(lid)
    c.ring(cx, cy, 2.3)
    c.alpha = 1.0
    c.line([(2.5, h - 2.5), (w - 2.5, 2.5)], 2.0)
    return c


def searching(size, zoom=1.0):
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.75
    cx = cy = 9.0
    c.arc(cx, cy, 6.2, -math.pi * 0.75, math.pi * 0.45)
    c.alpha = 0.45
    c.arc(cx, cy, 6.2, math.pi * 0.65, math.pi * 1.1)
    c.alpha = 1.0
    c.dot(cx, cy, 2.0)
    return c


def suspected(size, zoom=1.0):
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.75
    cx = cy = 9.0
    c.poly([(cx, 2), (16, cy), (cx, 16), (2, cy)], close=True)
    c.dot(cx, cy, 1.8)
    return c


def reported(size, zoom=1.0):
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.75
    c.rect(2, 3, 16, 15)
    c.line([(5, 6), (13, 6)])
    c.line([(5, 10), (11, 10)])
    return c


def standdown(size, zoom=1.0):
    c = Ctx(18, 18, size, zoom)
    c.line([(3, 9), (15, 9)], 2.2)
    return c


# --- 14x14 载具 ---------------------------------------------------------------
def car(size, zoom=1.0):
    c = Ctx(14, 14, size, zoom)
    c.lw = 1.35
    c.poly([(2, 9.5), (2, 7.2), (4.2, 4.4), (9.8, 4.4), (12, 7.2), (12, 9.5)], close=True)
    c.dot(4.3, 10.6, 1.3)
    c.dot(9.7, 10.6, 1.3)
    return c


def foot(size, zoom=1.0):
    c = Ctx(14, 14, size, zoom)
    c.lw = 1.35
    c.dot(7, 3.2, 1.8)
    c.line([(7, 5.4), (6.2, 9.5), (4.2, 12.6)])
    c.line([(6.5, 9.2), (9.5, 12.6)])
    c.line([(4.5, 7.2), (9.5, 7.6)])
    return c


def boat(size, zoom=1.0):
    c = Ctx(14, 14, size, zoom)
    c.lw = 1.35
    c.poly([(2, 9.5), (12, 9.5), (10.4, 12), (3.6, 12)], close=True)
    c.poly([(5, 9.5), (6.5, 5.5), (9.5, 9.5)])
    return c


def aircraft(size, zoom=1.0):
    c = Ctx(14, 14, size, zoom)
    c.lw = 1.35
    c.poly([(7, 1.3), (8.1, 5.1), (12.3, 8.5), (8.1, 7.5), (7.9, 10.4), (9.2, 12),
            (7, 11.4), (4.8, 12), (6.1, 10.4), (5.9, 7.5), (1.7, 8.5), (5.9, 5.1)],
           close=True)
    return c


def heli(size, zoom=1.0):
    """警用直升机：主旋翼 + 圆润机身 + 尾梁尾桨 + 滑橇。
    单位行和电台说话人共用这一个，免得同一个「空中单位」两副长相。"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.15
    c.line([(1.3, 3.1), (16.7, 3.1)])          # 主旋翼
    c.lw = 1.45
    c.line([(6.8, 3.1), (6.8, 5.6)])           # 旋翼轴
    c.lw = 1.85
    c.line([(12.6, 7.5), (16.5, 7.5)])         # 尾梁
    c.lw = 1.15
    c.line([(16.5, 5.9), (16.5, 9.1)])         # 尾桨
    c.oval(7.6, 7.5, 4.15, 2.55)               # 机身
    c.lw = 1.2
    c.line([(5.2, 9.8), (4.6, 12.4)])          # 前起落架
    c.line([(11.0, 9.8), (11.6, 12.4)])        # 后起落架
    c.line([(4.0, 12.4), (12.2, 12.4)])        # 滑橇
    return c


def pin(size, zoom=1.0):
    c = Ctx(14, 14, size, zoom)
    c.lw = 1.35
    x, y = c._p(7, 5.5)
    r = 3.3 * c.s
    c.d.arc([x - r, y - r, x + r, y + r], 180, 360, fill=255, width=c._w())
    c.line([(7, 5.5), (7, 12.2)])
    c.line([(7, 12.2), (3.7, 5.5)])
    c.line([(7, 12.2), (10.3, 5.5)])   # 右边那条：原来只有左半边，看着像被切了
    c.dot(7, 5.5, 1.15)
    return c


def shirt(size, zoom=1.0):
    c = Ctx(18, 14, size, zoom)
    c.lw = 1.2
    c.poly([(6, 2), (3, 5), (5, 7), (6, 6), (6, 12), (10, 12), (10, 6), (11, 7), (13, 5), (10, 2)])
    c.line(c.qbez((10, 2), (8, 5), (6, 2)))
    return c



# --- 12x12 说话人 -------------------------------------------------------------
def spk_dispatcher(size, zoom=1.0):
    """调度中心：头戴耳机（弧 + 两侧耳罩 + 麦克风臂）。"""
    c = Ctx(12, 12, size, zoom)
    c.lw = 1.2
    x, y = c._p(6, 5.5)
    r = 4.0 * c.s
    c.d.arc([x - r, y - r, x + r, y + r], 180, 360, fill=255, width=c._w())
    c.rect(1.5, 5.5, 3.0, 9.0)
    c.rect(9.0, 5.5, 10.5, 9.0)
    c.line([(9.5, 9), (7.5, 10.5), (5.5, 10.5)])
    return c


def spk_officer(size, zoom=1.0):
    """警员：对讲机（机身 + 天线 + 屏幕 + 按键）。"""
    c = Ctx(12, 12, size, zoom)
    c.lw = 1.2
    c.rect(3, 4.5, 9, 10.5)
    c.line([(4, 4.5), (4, 1.5)])
    c.line([(5, 6.5), (7, 6.5)])
    c.fillrect(5, 8.5, 7, 9.5)
    return c


def spk_air_dispatch(size, zoom=1.0):
    """空中调度：塔台（横梁 + 立杆 + 地面）。"""
    c = Ctx(12, 12, size, zoom)
    c.lw = 1.2
    c.line([(1.5, 3), (10.5, 3)])
    c.line([(6, 1.5), (6, 9)])
    c.line([(2, 10.5), (6, 8.5), (10, 10.5)])
    return c


def spk_air_unit(size, zoom=1.0):
    """空中单位：实心飞机俯视。"""
    c = Ctx(12, 12, size, zoom)
    c.lw = 1.2
    c.fillpoly([(6, 1), (7.1, 4.2), (10.9, 7.4), (10.9, 8.6), (7, 7.1), (7, 9.3),
                (8.4, 10.6), (8.4, 11.1), (6, 10.5), (3.6, 11.1), (3.6, 10.6),
                (5, 9.3), (5, 7.1), (1.1, 8.6), (1.1, 7.4), (4.9, 4.2)])
    return c


def spk_military(size, zoom=1.0):
    """军方：盾牌 + 军衔折线。"""
    c = Ctx(12, 12, size, zoom)
    c.lw = 1.2
    c.poly([(1.8, 2.4), (10.2, 2.4), (10.2, 6.3), (6, 10.6), (1.8, 6.3)], close=True)
    c.line([(3.8, 6.6), (6, 4.5), (8.2, 6.6)])
    return c


def spk_radio(size, zoom=1.0):
    """默认（无角色）：信号柱。"""
    c = Ctx(12, 12, size, zoom)
    c.lw = 1.2
    c.fillrect(2, 6, 3.5, 11)
    c.fillrect(5, 1, 6.5, 11)
    c.fillrect(8, 4, 9.5, 11)
    return c

# zoom：源坐标系里的实际墨迹只占画布一部分，按组放大到视觉接近字高
# --- 18x18 单位 / 威胁 / 足迹（自绘，Veyra 无对应路径）----------------------
def tactical(size, zoom=1.0):
    """战术头盔：盔顶弧 + 帽檐 + 下颌带（区别于 swat 的盾+十字）"""
    # 两个人并排 = 一支小队（比头盔好认：单人也用 badge，这个强调「队」）
    c = Ctx(18, 18, size, zoom)
    for cx in (5.3, 12.7):
        c.oval(cx, 5.2, 2.25, 2.35)               # 头
        c.fillpoly([(cx - 3.4, 14.2), (cx - 3.4, 10.6), (cx - 2.2, 8.9),
                    (cx + 2.2, 8.9), (cx + 3.4, 10.6), (cx + 3.4, 14.2)])   # 肩
    return c


def gun(mode='solid'):
    """手枪剪影。solid=确认持械 / line=疑似持械 / faint=可能携带武器"""
    def f(size, zoom=1.0):
        c = Ctx(18, 18, size, zoom)
        # 枪口朝左；握把挂在滑套后段向后下倾，扳机护圈是那个一眼认出「这是枪」的缺口
        slide = [(2.2, 6.0), (15.4, 6.0), (15.4, 8.9), (2.2, 8.9)]
        grip = [(10.7, 8.9), (14.2, 8.9), (15.6, 14.9), (12.1, 14.9)]
        guard = (8.9, 8.9, 2.2)
        # 二值化后 alpha 会被抹平，所以三档靠「线宽 + 填充」区分，不靠透明度
        if mode in ('line', 'faint'):
            c.lw = 1.65 if mode == 'line' else 1.05
            c.poly(slide, True)
            c.stroke([(10.7, 8.9), (12.1, 14.9), (15.6, 14.9), (14.2, 8.9)])
            c.lw = c.lw * 0.8
            c.arc(guard[0], guard[1], guard[2], 0, math.pi)
        else:
            c.fillpoly(slide)
            c.fillpoly(grip)
            c.lw = 1.3
            c.arc(guard[0], guard[1], guard[2], 0, math.pi)   # 扳机护圈
            c.fillrect(2.4, 4.8, 4.7, 6.05)                   # 准星
        return c
    return f


def footprint(size, zoom=1.0):
    """鞋印一对：斜向错开 = 走过的痕迹（最后位置用，替代 pin）"""
    c = Ctx(18, 18, size, zoom)
    c.oval(5.5, 5.4, 2.2, 3.5)
    c.oval(6.0, 11.0, 1.5, 1.85)
    c.oval(12.4, 8.9, 2.2, 3.5)
    c.oval(12.9, 14.5, 1.5, 1.85)
    return c


def reinforce(size, zoom=1.0):
    """增援：向上箭头（增派力量）"""
    c = Ctx(18, 18, size, zoom)
    c.fillpoly([(9.0, 3.0), (14.6, 9.2), (11.5, 9.2), (11.5, 15.0),
                (6.5, 15.0), (6.5, 9.2), (3.4, 9.2)])
    return c


def emt(size, zoom=1.0):
    """急救：医疗十字（实心方十字，和 swat 的盾牌区分）"""
    c = Ctx(18, 18, size, zoom)
    c.fillrect(6.7, 2.9, 11.3, 15.1)
    c.fillrect(2.9, 6.7, 15.1, 11.3)
    return c


def fire(size, zoom=1.0):
    """消防：火焰"""
    c = Ctx(18, 18, size, zoom)
    c.fillpoly([(9.0, 2.2), (11.6, 6.5), (12.7, 9.7), (12.4, 12.6),
                (11.0, 14.5), (9.0, 15.6), (7.0, 14.5), (5.6, 12.6),
                (5.3, 9.7), (6.4, 6.5)])
    # 挖出内焰，不然整团太圆像个水滴
    c.alpha = 0.0
    c.fillpoly([(9.0, 8.6), (10.5, 11.3), (10.1, 13.2), (9.0, 13.8),
                (7.9, 13.2), (7.5, 11.3)])
    return c


def coastguard(size, zoom=1.0):
    """海岸警卫队：锚"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.75
    c.line([(9.0, 5.4), (9.0, 13.4)])
    c.line([(6.2, 5.4), (11.8, 5.4)])
    c.ring(9.0, 3.1, 1.35)
    c.arc(9.0, 10.6, 4.6, 0.12 * math.pi, 0.88 * math.pi)
    return c


def rappel(size, zoom=1.0):
    """绳降单位：绳索 + 顺下来的人"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.5
    c.line([(14.4, 2.2), (12.0, 15.2)])
    c.oval(7.6, 6.0, 1.6, 1.7)
    c.fillpoly([(5.8, 12.6), (5.8, 9.4), (6.8, 8.2), (8.4, 8.2),
                (9.4, 9.4), (9.4, 12.6)])
    return c


def noose(size, zoom=1.0):
    """国安局：盾牌 + 两道军衔斜纹（区别于 swat 的十字、badge 的星）"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.6
    c.poly([(9.0, 2.2), (15.3, 4.9), (15.3, 10.2), (9.0, 15.8),
            (2.7, 10.2), (2.7, 4.9)], True)
    c.lw = 1.45
    c.line([(5.9, 8.9), (12.1, 6.3)])
    c.line([(5.9, 11.5), (12.1, 8.9)])
    return c


def bicycle(size, zoom=1.0):
    """自行车：两个轮 + 三角车架 + 车把"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.45
    c.ring(4.6, 11.6, 2.85)
    c.ring(13.4, 11.6, 2.85)
    c.lw = 1.5
    c.line([(4.6, 11.6), (8.8, 6.9), (13.4, 11.6)])
    c.line([(8.8, 6.9), (11.9, 6.5)])
    c.line([(11.9, 6.5), (13.4, 8.0)])
    return c


def casualty(size, zoom=1.0):
    """警员伤亡：警徽轮廓 + 一道斜杠"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.7
    c.poly([(9.0, 2.3), (15.2, 5.1), (15.2, 10.3), (9.0, 15.7),
            (2.8, 10.3), (2.8, 5.1)], True)
    c.lw = 1.9
    c.line([(3.6, 13.6), (14.4, 4.4)])
    return c


def tow(size, zoom=1.0):
    """拖车：平板车 + 后钩（比锥筒对得上"拖车"这个词）"""
    c = Ctx(18, 18, size, zoom)
    c.fillrect(3.4, 7.8, 10.8, 11.6)                 # 平板
    c.fillrect(10.8, 9.2, 14.0, 11.6)                # 牵引车头
    c.dot(6.1, 12.9, 1.55)
    c.dot(12.4, 12.9, 1.55)
    c.lw = 1.9
    c.line([(3.6, 10.2), (1.4, 10.2), (1.4, 12.2)])  # 钩挂在车尾，不是车头
    return c


def negotiator(size, zoom=1.0):
    """谈判：两个人中间一个对话气泡"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.55
    c.dot(4.3, 5.4, 1.7)
    c.fillpoly([(2.2, 12.4), (2.2, 9.5), (3.3, 8.3), (5.3, 8.3), (6.4, 9.5), (6.4, 12.4)])
    c.fillpoly([(11.6, 12.4), (11.6, 9.5), (12.7, 8.3), (14.7, 8.3), (15.8, 9.5), (15.8, 12.4)])
    c.lw = 1.4
    c.line([(7.6, 3.4), (12.6, 3.4)])                 # 气泡上边
    c.line([(7.6, 3.4), (7.6, 6.4)])
    c.line([(12.6, 3.4), (12.6, 6.4)])
    c.line([(7.6, 6.4), (12.6, 6.4)])
    c.line([(9.2, 6.4), (8.4, 8.0)])                  # 气泡尾巴
    return c


def forensics(size, zoom=1.0):
    """鉴证：放大镜"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.9
    c.arc(7.6, 7.6, 5.0, 0, 2 * math.pi)
    c.lw = 2.4
    c.line([(11.4, 11.4), (16.0, 16.0)])
    return c


def cover(size, zoom=1.0):
    """掩护支援：盾 + 上箭头（压制射击的意思）"""
    c = Ctx(18, 18, size, zoom)
    c.fillpoly([(9.0, 2.6), (15.0, 5.3), (15.0, 10.2), (9.0, 15.4),
                (3.0, 10.2), (3.0, 5.3)])
    c.alpha = 0.0                                    # 挖一个朝上的箭头（朝下像下载按钮）
    c.fillpoly([(9.0, 5.2), (12.3, 9.1), (10.3, 9.1), (10.3, 12.6),
                (7.7, 12.6), (7.7, 9.1), (5.7, 9.1)])
    return c


def sniper(size, zoom=1.0):
    """狙击：十字准星 —— 外圈四段弧 + 十字线 + 中心点"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.7
    for a0, a1 in ((10, 80), (100, 170), (190, 260), (280, 350)):
        c.arc(9.0, 9.0, 5.6, math.radians(a0), math.radians(a1))
    c.lw = 1.5
    c.line([(9.0, 1.6), (9.0, 6.0)])
    c.line([(9.0, 12.0), (9.0, 16.4)])
    c.line([(1.6, 9.0), (6.0, 9.0)])
    c.line([(12.0, 9.0), (16.4, 9.0)])
    c.dot(9.0, 9.0, 1.15)
    return c


def casualty_injured(size, zoom=1.0):
    """警员受伤：站着的人 + 胸口医疗十字（26px 下唯一还认得出的画法）"""
    c = Ctx(18, 18, size, zoom)
    c.dot(9.0, 4.6, 2.35)                                     # 头
    c.fillpoly([(5.2, 15.9), (5.2, 9.6), (6.7, 8.1),           # 肩到脚
                (11.3, 8.1), (12.8, 9.6), (12.8, 15.9)])
    c.alpha = 0.0                                             # 胸口挖十字（放大到 30px 也看得见）
    c.fillrect(7.75, 9.7, 10.25, 14.7)
    c.fillrect(5.9, 11.3, 12.1, 13.2)
    return c


def casualty_down(size, zoom=1.0):
    """警员倒地：仰卧起坐的姿势 —— 上半身躺平、膝盖弯起来。
    腿平伸像根棍子会跟手枪撞形，弯一下立刻是「人」"""
    c = Ctx(18, 18, size, zoom)
    c.dot(3.5, 9.4, 1.95)                                    # 头
    c.fillpoly([(5.5, 8.0), (10.6, 8.0), (10.6, 10.9), (5.5, 10.9)])  # 躺着的躯干
    c.lw = 2.05
    c.line([(10.5, 10.3), (12.5, 5.8)])                      # 大腿（膝盖抬起）
    c.line([(12.5, 5.8), (14.8, 11.2)])                      # 小腿（脚踩地）
    c.fillrect(1.0, 11.5, 17.0, 12.8)                        # 地面
    return c


def casualty_killed(size, zoom=1.0):
    """警员死亡：墓碑（圆顶 + 底座，中间挖一个十字）"""
    c = Ctx(18, 18, size, zoom)
    c.lw = 1.7
    c.arc(9.0, 7.6, 4.3, math.pi, 2 * math.pi)
    c.fillrect(4.7, 7.6, 13.3, 14.1)
    c.fillrect(2.9, 14.1, 15.1, 15.9)
    c.alpha = 0.0
    c.fillrect(8.1, 9.5, 9.9, 13.0)
    c.fillrect(6.3, 10.9, 11.7, 12.3)
    return c


def crash(size, zoom=1.0):
    """碰撞：中心点 + 放射线（撞击星）"""
    c = Ctx(18, 18, size, zoom)
    c.dot(9.0, 9.0, 2.0)
    c.lw = 1.75
    for a in range(8):
        t = a * math.pi / 4
        c.line([(9 + 3.4 * math.cos(t), 9 + 3.4 * math.sin(t)),
                (9 + 6.4 * math.cos(t), 9 + 6.4 * math.sin(t))])
    return c


def search_pause(size, zoom=1.0):
    """搜索暂停：两条竖杠"""
    c = Ctx(18, 18, size, zoom)
    c.fillrect(4.6, 3.2, 7.6, 14.8)
    c.fillrect(10.4, 3.2, 13.4, 14.8)
    return c


ICONS = {
    'eye': (eye(False), 1.02),
    'eye_regained': (eye(True), 1.00),
    'eye_lost': (eye_lost, 1.02),
    'searching': (searching, 1.04),
    'suspected': (suspected, 1.04),
    'reported': (reported, 1.00),
    'standdown': (standdown, 1.02),
    'car': (car, 1.18),
    'foot': (foot, 1.18),
    'boat': (boat, 1.18),
    'aircraft': (aircraft, 1.18),
    'pin': (pin, 1.16),
    'shirt': (shirt, 1.06),
    # 12x12 说话人：内容约占 1~11 / 12，放大一档才和字等高
    'spk_dispatcher': (spk_dispatcher, 1.14),
    'spk_officer': (spk_officer, 1.14),
    'spk_air_dispatch': (spk_air_dispatch, 1.14),
    'spk_air_unit': (heli, 1.16),
    'spk_military': (spk_military, 1.14),
    'spk_radio': (spk_radio, 1.14),
    'tactical': (tactical, 1.02),
    'gun_confirmed': (gun('solid'), 1.02),
    'gun_suspected': (gun('line'), 1.02),
    'gun_maybe': (gun('faint'), 1.02),
    'footprint': (footprint, 1.02),
    'reinforce': (reinforce, 1.02),
    'emt': (emt, 1.02),
    'fire': (fire, 1.02),
    'coastguard': (coastguard, 1.02),
    'rappel': (rappel, 1.02),
    'noose': (noose, 1.02),
    'bicycle': (bicycle, 1.10),
    'casualty': (casualty, 1.04),
    'sniper': (sniper, 1.02),
    'tow': (tow, 1.02),
    'negotiator': (negotiator, 1.02),
    'forensics': (forensics, 1.02),
    'cover': (cover, 1.02),
    'casualty_injured': (casualty_injured, 1.02),
    'casualty_down': (casualty_down, 1.02),
    'casualty_killed': (casualty_killed, 1.02),
    'crash': (crash, 1.04),
    'search_pause': (search_pause, 1.06),
    'air': (heli, 1.02),
}

if __name__ == '__main__':
    os.makedirs(OUT, exist_ok=True)
    os.makedirs(NPY, exist_ok=True)
    for name, (fn, zoom) in ICONS.items():
        fn(PNG_S, zoom).image().save(os.path.join(OUT, name + '.png'))
        arr = np.asarray(fn(NPY_S, zoom).image(), dtype=np.uint8)
        np.save(os.path.join(NPY, name + '.npy'), arr)
        assert arr.shape == (NPY_S, NPY_S) and arr.max() > 128, (name, arr.shape, arr.max())
    # 预览：44px 大图 + 20px 缩略对照，深底金色
    _names = list(ICONS)
    _cols, _cw, _ch = 7, 118, 104
    _rows = (_cols + len(_names) - 1) // _cols
    _sheet = Image.new('RGB', (_cols * _cw, _rows * _ch), (18, 22, 30))
    _sd = ImageDraw.Draw(_sheet)
    _INK = (226, 182, 88)
    for _i, _n in enumerate(_names):
        _fn, _z = ICONS[_n]
        _bx = (_i % _cols) * _cw
        _by = (_i // _cols) * _ch
        for _sz, _off in ((44, 6), (20, 54)):
            _a = _fn(_sz, _z).image()
            _im = Image.new('RGB', (_sz, _sz), _INK)
            _sheet.paste(_im, (_bx + 8, _by + _off), _a)
        _sd.text((_bx + 6, _by + 80), _n[:16], fill=(150, 160, 172))
    _sheet.save(os.path.join(OUT, '_preview.png'))

    print('png', PNG_S, '->', OUT)
    print('npy', NPY_S, '->', NPY, f'({len(ICONS)} files)')
    for n in sorted(ICONS):
        a = np.load(os.path.join(NPY, n + '.npy'))
        print('  %-14s %s max=%d mean=%.1f' % (n, a.shape, a.max(), a.mean()))
