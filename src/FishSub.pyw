# -*- coding: utf-8 -*-
"""FishSub — GTA6 歌词 / 电台 / 路人字幕条（自包含，不依赖 Veyra）

走 GameSub 的 worker 协议（与原版 Veyra 同一条路）：自己把 WASAPI 回环音频打成
VASR 帧喂给 gamesub 的 worker，收三种事件各画一条独立置顶透明窗：

  music   -> 歌词条（上一句 / 当前中文 / 当前原文 / 下一句）
  radio   -> 电台条（台名 / 念白）
  npc     -> 路人条（说话人 / 台词）

Ctrl+F1 进「编辑布局」：半透明遮罩铺满屏幕，三条都能拖、滚轮等比缩放，
Esc 收工，位置和大小写回 config.json。
"""
import ctypes
import ctypes.wintypes
import json
import os
import queue
import re
import sqlite3
import struct
import subprocess
import sys
import threading
import time
# 随包带的嵌入式 runtime 没有把 DLL 目录放进搜索路径，tkinter 会报
# DLL load failed。这里手动补上（用系统 Python 跑时这两行不起作用）。
_HERE0 = os.path.dirname(os.path.abspath(__file__))
if hasattr(os, 'add_dll_directory'):
    for _d in (os.path.join(_HERE0, 'runtime'), os.path.join(_HERE0, 'runtime', 'DLLs')):
        if os.path.isdir(_d):
            try:
                os.add_dll_directory(_d)
            except OSError:
                pass
_tcl = os.path.join(_HERE0, 'runtime', 'tcl', 'tcl8.6')
if os.path.isdir(_tcl) and not os.environ.get('TCL_LIBRARY'):
    os.environ['TCL_LIBRARY'] = _tcl

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk

import numpy as np
import pyaudiowpatch

HERE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(HERE, 'app')
LIBS = os.path.join(HERE, 'libs')
RUNTIME = os.path.join(HERE, 'runtime', 'python.exe')
if not os.path.isfile(RUNTIME):        # 随包 runtime 缺失时退回系统 Python（需已装 numpy / pyaudiowpatch）
    RUNTIME = sys.executable
DB = os.path.join(HERE, 'Radio_library_CHS.sqlite')
RADIO_TRACKS = os.path.join(HERE, 'GameSub', 'radio', 'tracks.sqlite')
MUSIC_TRACKS = os.path.join(HERE, 'GameSub', 'music', 'tracks.sqlite')
CFG = os.path.join(HERE, 'engine.json')
RES_DIR = os.path.join(HERE, 'GameSub', 'resources.json')
CONF_PATH = os.path.join(HERE, 'config.json')
LOG_PATH = os.path.join(HERE, 'fishsub.log')

OVERLAY = None          # _overlay.Overlay 实例（运行态画字）
BARS = {}               # key -> Bar


def _hex_rgb(val, fallback='#cfd8e3'):
    v = (val or '').strip() or fallback
    try:
        v = v.lstrip('#')
        if len(v) == 3:
            v = ''.join(ch * 2 for ch in v)
        return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16)
    except Exception:
        return 207, 216, 227

TRANSPARENT = '#010203'
MAGIC = 0x52534156
HEADER = struct.Struct('<IIQqII')
F_CONFIG, F_RESET, F_AUDIO, F_QUIT, F_GAP = 1, 2, 3, 4, 5
SR = 16000
USE_WORKER = True

BAR_KEYS = ('music', 'radio', 'npc', 'station', 'policehud')
BAR_TITLES = {'music': '歌词', 'radio': '电台', 'npc': '路人', 'station': '电台名', 'policehud': '警情面板'}
BAR_LINES = {'music': 5, 'radio': 3, 'npc': 3, 'station': 1, 'policehud': 6}   # 标题/外观/单位/位置/中文/英文
BAR_WIDTH = {'music': 820, 'radio': 720, 'npc': 640, 'station': 520, 'policehud': 1800}

STATION_SEPS = ('\u00b7', '\u2027', '\u2022', '\u30fb', '|')


def station_of(title):
    """从 'Emotion 98.3 · Episode #12' 这种库里标题里取电台名。"""
    t = (title or '').strip()
    if not t:
        return ''
    for sep in STATION_SEPS:
        if sep in t:
            t = t.split(sep, 1)[0].strip()
            break
    return t[:28]


_STATIONS = {}


def station_map():
    """audio_id -> 电台名；从 worker 用的那份库的 info.refs[0].station 取。"""
    if _STATIONS:
        return _STATIONS
    try:
        import sqlite3
        db_path = DB
        if not os.path.isfile(db_path) and os.path.isfile(RADIO_TRACKS):
            db_path = RADIO_TRACKS          # 没带老的 Radio_library_CHS.sqlite 时，直接用资源包里的电台库
            log('station db fallback', os.path.basename(RADIO_TRACKS))
        con = sqlite3.connect('file:%s?mode=ro' % db_path.replace('\\', '/'), uri=True)
        for aid, title, info in con.execute('SELECT id, title, info FROM tracks'):
            name = ''
            _cat = ''
            try:
                d = json.loads(info or '{}')
                refs = d.get('refs')
                if isinstance(refs, list) and refs and isinstance(refs[0], dict):
                    name = (refs[0].get('station') or '').strip()
                    _cat = (refs[0].get('category') or '').strip().lower()
            except ValueError:
                pass
            if not name:
                name = station_of(title)
            if name:
                _STATIONS[aid] = name[:28]
                _RADIO_KIND[aid] = _cat
        con.close()
        log('station db', len(_STATIONS), 'kind', len(_RADIO_KIND))
    except Exception as exc:
        log('station db failed', repr(exc)[:80])
    return _STATIONS


_SONG_STATION = {}
_RADIO_KIND = {}

POLICE_SUB_FALLBACK = os.path.join(HERE, 'GameSub', 'police', 'unified.subtitles.zh-Hans.sqlite')


def _police_sub_resolve():
    """警用字幕库按资源清单找：新版把整套库塞在 police/<revision>/ 子目录里。"""
    try:
        with open(os.path.join(HERE, 'GameSub', 'resources.json'), encoding='utf-8') as fh:
            conf = json.load(fh)
        for item in conf.get('resources') or []:
            if item.get('id') != 'police_unified':
                continue
            subs = item.get('subtitles') or {}
            rel = subs.get('zh-Hans') or subs.get('default') or ''
            if rel:
                path = os.path.join(HERE, 'GameSub', *rel.replace('\\', '/').split('/'))
                if os.path.exists(path):
                    return path
    except Exception:
        pass
    return POLICE_SUB_FALLBACK


POLICE_SUB = _police_sub_resolve()
_POLICE_ZH = {}
_POLICE_DB = [None]


_TS_KEYS = ('updatedat', 'updated_at', 'ts', 'time', 'stamp', 'lastseen',
            'firstseen', 'startedat', 'changedat')

def _police_clean(v):
    """递归剔掉时间戳字段：同一份内容隔几分钟再推一次，指纹要一样。"""
    if isinstance(v, dict):
        return {k: _police_clean(x) for k, x in v.items()
                if str(k).lower() not in _TS_KEYS}
    if isinstance(v, list):
        return [_police_clean(x) for x in v]
    return v

def _police_sig(v):
    """字段内容指纹（dict 或 list 都支持）。"""
    if v in (None, '', [], {}):
        return ''
    return json.dumps(_police_clean(v), sort_keys=True, ensure_ascii=False)


def police_zh(aid):
    """警用音效自带中文台词表（audio_id -> zh），比等引擎翻译快也准。"""
    aid = (aid or '').strip()
    if not aid:
        return ''
    # tracks 里的 id 带资源名前缀（aviation_atc_heli_v1:audio_xxx），
    # 字幕表存的是裸 id，不剥前缀会一条都查不到 —— 面板播报整行消失就是这个
    if ':' in aid:
        aid = aid.rsplit(':', 1)[-1]
    if aid in _POLICE_ZH:
        return _POLICE_ZH[aid]
    if _POLICE_DB[0] is None:
        try:
            _POLICE_DB[0] = sqlite3.connect('file:' + POLICE_SUB + '?mode=ro', uri=True)
            _POLICE_DB[0].execute('PRAGMA query_only=ON')
            log('police zh db', os.path.basename(POLICE_SUB))
        except Exception as exc:
            _POLICE_DB[0] = False
            log('police zh db failed', repr(exc)[:80])
    db = _POLICE_DB[0]
    zh = ''
    if db:
        try:
            row = db.execute('select zh from subtitle_cue where audio_id=? limit 1', (aid,)).fetchone()
            zh = (row[0] or '').strip() if row else ''
        except Exception:
            zh = ''
    if len(_POLICE_ZH) < 3000:
        _POLICE_ZH[aid] = zh
    return zh

ADVERT_TEXT = '广告'
_MUSIC_KEY = {}
_STATION_MISSED = set()
STATIONS_ZH_PATH = os.path.join(HERE, 'stations_zh.json')
STATION_HOLD = 15.0      # 由音乐/电台事件流续命：还在放就一直在，没事件自然消失
STATION_UNKNOWN = '歌曲未匹配电台'
POLICE_UNIT_ZH = {'tracking': '跟踪', 'tactical': '战术', 'air': '空中', 'patrol': '巡逻',
                  'k9': '警犬', 'traffic': '交通', 'swat': '特警', 'detective': '侦查',
                  'roadblock': '路障', 'barricade': '路障', 'boat': '水上', 'marine': '水上'}
POLICE_STAGE_ZH = {'enroute': '在途', 'en_route': '在途', 'on_scene': '已到场',
                   'deployed': '部署中', 'deploying': '部署中',
                   'waiting': '等待', 'clearing': '撤离中', 'withdrawn': '已撤离', 'searching': '搜索',
                   'arriving': '在途', 'staging': '待命', 'requested': '已请求', 'ordered': '已下令',
                   'authorized': '已批准',
                   'unavailable': '不可用', 'returning': '返航', 'refueling': '加油中',
                   'expected': '预计到达', 'dispatched': '已派出', 'reported': '已通报',
                   'withdrawing': '撤离中'}
POLICE_PART_ZH = {'top': '上装', 'bottom': '下装', 'fullBody': '全身', 'headgear': '头饰'}
POLICE_SEARCH_ZH = {'searching': '搜索中', 'resumed': '恢复搜索', 'suspended': '暂停搜索',
                    'withdrawn': '已撤回', 'blockade': '路障已设置',
                    # 引擎 search.state 的四个值是 active / ordered / requested / standdown
                    # （police_ui_metadata.py 的 VALUE_ENUMS），后两个原来没收，界面上直接显示英文
                    'ordered': '搜索已下令', 'active': '搜索进行中',
                    'requested': '请求搜索', 'standdown': '搜捕结束'}
# location.role：同一条地名配不同 role 意思完全不同（报案地点 / 正赶往 / 路障点 / 证据销毁点）
POLICE_LOC_ROLE_ZH = {'incident_site': '事发地', 'possible_incident_site': '疑似事发地',
                      # police_metadata.py 的三选一里两个是裸名字（incident / destination），
                      # 以前只收了带后缀的 incident_site / police_destination，于是这两种
                      # 都掉进兜底，屏幕上写成「最后位置 …」
                      'incident': '事发地', 'destination': '警力前往',
                      'reported': '报案地点', 'route': '行进路线',
                      'police_destination': '警力前往', 'recorded_sighting': '记录目击',
                      'last_seen': '最后目击', 'observed': '目击点',
                      'departed_from': '出发地', 'police_origin': '警力起点',
                      'evidence_tampering_site': '证据销毁点', 'roadblock_site': '路障点',
                      'last_reported_vicinity': '通报范围', 'passed_landmark': '途经地标',
                      # 这几个原来没收录，屏幕上统统显示成「最后位置」
                      'officer_casualty_site': '警员伤亡地点',
                      'abandoned_vehicle_site': '遗弃车辆地点',
                      'located_vehicle_site': '嫌疑车辆位置',
                      'victim_shooting_site': '枪击地点',
                      'victim_assault_site': '袭击地点',
                      'collision_site': '碰撞地点',
                      'caller_origin': '报案人位置',
                      'possible_vicinity': '可能范围',
                      'landmark_reference': '地标参照',
                      'suspect_destination': '嫌犯去向',
                      'search_area': '搜索区域'}
# 位置行的图标：认得出场景的给专属图标，其余还是定位针 / 脚印
POLICE_LOC_ICON = {'officer_casualty_site': 'casualty', 'collision_site': 'crash',
                   'search_area': 'searching', 'victim_shooting_site': 'gun_confirmed',
                   'victim_assault_site': 'gun_confirmed',
                   'abandoned_vehicle_site': 'car', 'located_vehicle_site': 'car',
                   'last_seen': 'footprint', 'last_reported_vicinity': 'footprint',
                   'recorded_sighting': 'pin', 'observed': 'pin'}
POLICE_VISUAL_ZH = {'reported': '已通报', 'visual': '目视中', 'regained': '重新目视',
                    'suspected': '疑似目击', 'lost': '失去目视'}
# 行内图标（_overlay.py 从 assets/icons/hud/npy/*.npy 载入，路径抄自 Veyra 的
# PoliceChannelOverlay.qml:1794 / :1993 / :2110，同一套设计语言）
POLICE_VISUAL_ICON = {'reported': 'reported', 'visual': 'eye', 'regained': 'eye_regained',
                      'suspected': 'suspected', 'lost': 'eye_lost',
                      'searching': 'searching', 'standdown': 'standdown'}
# 搜索状态：原来一律画搜索弧，暂停/撤回/路障也都是它
POLICE_SEARCH_ICON = {'searching': 'searching', 'active': 'searching', 'ordered': 'searching',
                      'requested': 'searching',
                      'resumed': 'searching', 'suspended': 'search_pause',
                      'withdrawn': 'standdown', 'standdown': 'standdown',
                      'blockade': 'roadblock'}


def _mobility_icon(mob):
    """载具行图标：空中/跳伞走飞机，水里走船，其余按 mode。"""
    if not isinstance(mob, dict):
        return 'car'
    rm = str(mob.get('reportedMode') or '').lower()
    mode = str(mob.get('mode') or '').lower()
    if rm in ('airborne', 'parachute') or mode in ('aircraft', 'air'):
        return 'aircraft'
    if mode in ('boat', 'water', 'swim', 'swimming') or rm in ('swimming',):
        return 'boat'
    if mode == 'foot' or rm == 'foot':
        return 'foot'
    if mode == 'bicycle' or rm in ('bicycle', 'biking', 'cycling'):
        return 'bicycle'
    # 引擎 mobility.mode 的取值里有 train（police_ui_metadata.py 的 VALUE_ENUMS），
    # 原来落到下面统一当成车；图标是后补的 assets/icons/hud/npy/train.npy
    if mode in ('train', 'tram') or rm in ('train', 'tram'):
        return 'train'
    return 'car'
POLICE_TAGS = {'reported': '已响应', 'responding': '已响应', 'heat': '追捕中',
               'heat_known': '追捕中 · 特征已锁定', 'heat_unknown': '追捕中 · 特征不明',
               # wantedPhase 真实值域里 pursuit / visual_lost 原来没收录，追捕时标题会退化成「警情」
               'pursuit': '目视追捕', 'visual_lost': '失去目视'}

_ZH = {}


def station_zh(name):
    """英文台名 -> 中文台名；没收录的原样返回。改 stations_zh.json 重启即生效。"""
    if not _ZH:
        try:
            with open(STATIONS_ZH_PATH, encoding='utf-8') as fh:
                d = json.load(fh)
            if isinstance(d, dict):
                for k, v in d.items():
                    if v:
                        _ZH[str(k).strip()] = str(v).strip()
            log('station zh', len(_ZH))
        except (OSError, ValueError) as exc:
            log('station zh failed', repr(exc)[:60])
    return _ZH.get((name or '').strip(), '') or name


def song_station_map():
    """song_key -> 电台名：电台库标题形如 'Emotion 98.3 · the_flame · 1247a5bd'，
    只保留唯一对应某台的歌（同一首在多台播的 key 不猜）。"""
    if _SONG_STATION:
        return _SONG_STATION
    try:
        import sqlite3
        pat = re.compile(r'^(.+?)\s*[\u00b7\u30fb]\s*(.+?)\s*[\u00b7\u30fb]\s*([0-9a-f]{6,})$')
        seen = {}
        con = sqlite3.connect('file:%s?mode=ro' % RADIO_TRACKS.replace('\\', '/'), uri=True)
        for (title,) in con.execute('SELECT title FROM tracks'):
            m = pat.match(title or '')
            if not m:
                continue
            seen.setdefault(m.group(2).strip().upper(), set()).add(m.group(1).strip())
        con.close()
        for key, names in seen.items():
            if len(names) == 1:
                _SONG_STATION[key] = next(iter(names))[:28]
        log('song station db', len(_SONG_STATION),
            'multi', len(seen) - len(_SONG_STATION))
    except Exception as exc:
        log('song station db failed', repr(exc)[:80])
    # 补一层网上整理的曲目表（GTA Wiki），只补电台库里没有的歌，已有的以库为准
    try:
        import json as _json
        with open(os.path.join(HERE, 'song_station_web.json'), encoding='utf-8') as fh:
            web = (_json.load(fh) or {}).get('map') or {}
        add = 0
        for key, name in web.items():
            k = (key or '').strip().upper()
            if k and k not in _SONG_STATION and name:
                _SONG_STATION[k] = str(name)[:28]
                add += 1
        log('song station web', len(web), 'added', add,
            'total', len(_SONG_STATION))
    except (OSError, ValueError) as exc:
        log('song station web failed', repr(exc)[:60])
    return _SONG_STATION


def music_key_map():
    """music 库的 audio_id -> title_key（如 562b6808 -> THE_FLAME）。"""
    if _MUSIC_KEY:
        return _MUSIC_KEY
    try:
        import sqlite3
        con = sqlite3.connect('file:%s?mode=ro' % MUSIC_TRACKS.replace('\\', '/'), uri=True)
        for aid, info in con.execute('SELECT id, info FROM tracks'):
            try:
                d = json.loads(info or '{}')
            except ValueError:
                continue
            key = ((d.get('game_recording') or {}).get('title_key') or '').strip().upper()
            if key:
                _MUSIC_KEY[aid] = key
        con.close()
        log('music key db', len(_MUSIC_KEY))
    except Exception as exc:
        log('music key db failed', repr(exc)[:80])
    return _MUSIC_KEY

DEFAULTS = dict(
    device='auto', auto_device=True, hold=2.4, font='Microsoft YaHei', color='#ffffff',
    size=26, visible=True, offset_ms=0, music=True, caption=True, status=False,
    game_only=True, game_process='larp,larpcity,vodka,lvegas,moxya,gta,gta6,scarlett,scarlettx,xvalkyrie,victory,darner,arclab,game_scarlett_master,america,americalauncher,americaluncher,rockstar,rockstargames,rockstarlauncher,rgl,vicecity,grandtheftauto', align='right',
    last_station='',
    bars={k: dict(x=0, y=0, w=BAR_WIDTH[k], scale=1.0, lines=BAR_LINES[k],
                   on=True, placed=False, color='',
                   align=('e' if k == 'music' else 'c'))
          for k in BAR_KEYS})

MOD_ALT, MOD_CONTROL, MOD_NOREPEAT, WM_HOTKEY = 0x0001, 0x0002, 0x4000, 0x0312
VK = dict(f1=0x70, f2=0x71, up=0x26, down=0x28, left=0x25, right=0x27)
# Ctrl+F1 编辑布局 / Ctrl+F2 开关启动器；字号键是 Ctrl+Alt+↑↓（全局显隐已删）
VK_MODS = dict(f1=MOD_CONTROL, f2=MOD_CONTROL,
               up=MOD_CONTROL | MOD_ALT, down=MOD_CONTROL | MOD_ALT,
               left=MOD_CONTROL | MOD_ALT, right=MOD_CONTROL | MOD_ALT)

FOCUS = '#4c8bf5'
LAUNCHER_EXE = os.path.join(HERE, 'FishSub启动器.exe')
LAUNCHER_TITLE = 'FishSub 启动器'


def launcher_windows():
    """所有标题是「FishSub 启动器」的顶层窗口 [(hwnd, pid)]。"""
    u = ctypes.windll.user32
    out = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)
    def cb(hwnd, _):
        n = u.GetWindowTextLengthW(hwnd)
        if n:
            buf = ctypes.create_unicode_buffer(n + 1)
            u.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith(LAUNCHER_TITLE):
                pid = ctypes.c_ulong()
                u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                out.append((hwnd, pid.value))
        return True

    u.EnumWindows(cb, None)
    return out


def kill_extra_launchers(keep=1):
    """留下最新（pid 最大）的 keep 个，其余强杀，返回杀掉的数量。"""
    wins = sorted(launcher_windows(), key=lambda x: x[1], reverse=True)
    gone = 0
    for hwnd, pid in wins[keep:]:
        try:
            subprocess.run(['taskkill', '/PID', str(pid), '/F'],
                           capture_output=True, creationflags=0x08000000)
            gone += 1
            log('launcher kill dup', pid)
        except OSError as exc:
            log('launcher kill failed', pid, repr(exc))
    return gone


def open_launcher():
    """右键菜单「启动器…」：显示/隐藏启动器，多余的实例顺手清掉。"""
    try:
        u = ctypes.windll.user32
        kill_extra_launchers()
        wins = launcher_windows()
        h = wins[0][0] if wins else 0
        if h:
            if u.IsWindowVisible(h):
                u.ShowWindow(h, 0)      # SW_HIDE
                log('launcher hide')
            else:
                u.ShowWindow(h, 9)      # SW_RESTORE
                u.SetForegroundWindow(h)
                log('launcher show')
            return
        subprocess.Popen([LAUNCHER_EXE], cwd=HERE, creationflags=0x08000000)
        log('launcher spawn')
    except OSError as exc:
        log('launcher open failed', repr(exc))


_ROTATE = [True]


def log(*parts):
    try:
        if _ROTATE[0]:
            _ROTATE[0] = False
            try:
                if os.path.getsize(LOG_PATH) > 8 * 1024 * 1024:     # 8MB 就轮转一份
                    old = LOG_PATH + '.1'
                    if os.path.exists(old):
                        os.remove(old)
                    os.replace(LOG_PATH, old)
            except OSError:
                pass
        with open(LOG_PATH, 'a', encoding='utf-8') as fh:
            fh.write(time.strftime('%H:%M:%S ') + ' '.join(str(p) for p in parts) + '\n')
    except OSError:
        pass


class _GUID(ctypes.Structure):
    _fields_ = [('Data1', ctypes.c_ulong), ('Data2', ctypes.c_ushort),
                ('Data3', ctypes.c_ushort), ('Data4', ctypes.c_ubyte * 8)]


def _guid(text):
    g = _GUID()
    ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g))
    return g


_CLSID_MMDE = _guid('{BCDE0395-E52F-467C-8E3D-C4579291692E}')
_IID_MMDE = _guid('{A95664D2-9614-4F35-A746-DE8DB63617E6}')


def _vfn(obj, index, restype, *argtypes):
    vt = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    return ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vt[index])


def default_render_id():
    """当前默认播放设备（eRender/eConsole）的端点 ID。

    只走 COM 的 IMMDeviceEnumerator，不开音频流 —— 进程里反复 PyAudio() 会把
    整个进程卡死，这条路径只读注册表级别的端点信息，安全。
    """
    try:
        ole32 = ctypes.windll.ole32
        ole32.CoInitializeEx(None, 0)
        enum = ctypes.c_void_p()
        hr = ole32.CoCreateInstance(ctypes.byref(_CLSID_MMDE), None, 1,
                                    ctypes.byref(_IID_MMDE), ctypes.byref(enum))
        if hr != 0:
            return ''
        dev = ctypes.c_void_p()
        get = _vfn(enum, 4, ctypes.c_long, ctypes.c_int, ctypes.c_int,
                   ctypes.POINTER(ctypes.c_void_p))
        try:
            if get(enum, 0, 0, ctypes.byref(dev)) != 0 or not dev.value:
                return ''
            pid = ctypes.c_wchar_p()
            _vfn(dev, 5, ctypes.c_long, ctypes.POINTER(ctypes.c_wchar_p))(dev, ctypes.byref(pid))
            out = pid.value or ''
            ole32.CoTaskMemFree(pid)
            return out
        finally:
            if dev.value:
                _vfn(dev, 2, ctypes.c_ulong)(dev)
            if enum.value:
                _vfn(enum, 2, ctypes.c_ulong)(enum)
    except Exception:                                   # noqa: BLE001
        return ''


def deep_defaults():
    return json.loads(json.dumps(DEFAULTS))


def front_exe():
    """当前前台窗口的 exe 文件名（小写，不含路径）。失败返回 ''。"""
    try:
        u = ctypes.windll.user32
        k = ctypes.windll.kernel32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return ''
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        h = k.OpenProcess(0x1000, False, pid.value)      # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ''
        try:
            buf = ctypes.create_unicode_buffer(1024)
            size = ctypes.c_ulong(1024)
            if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
                return os.path.basename(buf.value).lower()
            return ''
        finally:
            k.CloseHandle(h)
    except Exception:
        return ''


def front_pid():
    """当前前台窗口的进程 pid（拿不到返回 0）。"""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return 0
        pid = ctypes.c_ulong(0)
        u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        return int(pid.value)
    except Exception:
        return 0


def front_title():
    """前台窗口标题。兼容层分支（vodka / larpcity）自带启动器时，进程名不一定对得上，
    标题里通常带着项目名，用它兜一层。"""
    try:
        u = ctypes.windll.user32
        hwnd = u.GetForegroundWindow()
        if not hwnd:
            return ''
        buf = ctypes.create_unicode_buffer(512)
        u.GetWindowTextW(hwnd, buf, 512)
        return buf.value or ''
    except Exception:
        return ''


def focus_game():
    """把焦点还给上次判定「在游戏里」的那个窗口。

    Ctrl+F1 的布局遮罩是全屏 topmost，关掉它时 Windows 会把激活权交给 z 序里的
    下一个 topmost 窗口 —— 也就是常驻置顶的启动器。焦点落到启动器上，in_game()
    就判 False，五条字幕同一秒全收（日志里那串 hide … not in game fishsub启动器.exe）。
    """
    hwnd = int(_FE.get('hwnd') or 0)
    if not hwnd:
        return False
    try:
        u = ctypes.windll.user32
        if not u.IsWindow(ctypes.c_void_p(hwnd)):
            return False
        u.SetForegroundWindow(ctypes.c_void_p(hwnd))
        return True
    except Exception:
        return False


STOP_FLAG = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'stop.flag')
_FE = {'t': 0.0, 'ok': True, 'name': '', 'seen': 0.0, 'hwnd': 0}


# 浏览器 / 聊天 / 编辑器：标题里写着 GTA、连麦聊天时也常见，
# 这些前台一律不看标题，否则 B 站一个「GTA6 字幕 MOD」的视频标题就能把字幕挂上去
_UI_PROCESS = frozenset((
    'chrome.exe', 'msedge.exe', 'firefox.exe', 'quark.exe', 'brave.exe',
    'opera.exe', 'vivaldi.exe', 'iexplore.exe', '360se.exe', '360chrome.exe',
    'qqbrowser.exe', 'sogouexplorer.exe', 'maxthon.exe',
    'qq.exe', 'wechat.exe', 'weixin.exe', 'tim.exe', 'dingtalk.exe',
    'discord.exe', 'telegram.exe', 'feishu.exe', 'wework.exe',
    'explorer.exe', 'code.exe', 'code - insiders.exe', 'windowsterminal.exe',
    'powershell.exe', 'pwsh.exe', 'cmd.exe', 'notepad.exe',
))

# 自家窗口：启动器面板 / 布局遮罩 / 字幕层。它们抢到前台不代表玩家离开了游戏。
_SELF_PROCESS = frozenset(('fishsub启动器.exe',))
_SELF_TITLE = 'fishsub 启动器'
# Windows 11 的 shell 子进程会莫名其妙地拿到前台（搜索框浮层、开始菜单预加载、
# 输入法宿主），它们不画任何东西，但 GetForegroundWindow 会返回它们：
# 日志里 searchhost.exe 一个人就占了 98 次 not in game，每次五条字幕一起收掉。
# 跟前台是自家窗口一样处理 —— 保留上一次判定，不把它们当成切出游戏。
_SHELL_PROCESS = frozenset(('searchhost.exe', 'searchapp.exe',
                            'startmenuexperiencehost.exe',
                            'shellexperiencehost.exe', 'textinputhost.exe',
                            # 托盘点消息、群通知弹窗时 QQ 会拿到前台但不显示窗口
                            'qq.exe', 'qqnt.exe'))


_GAME_TITLE_RE = re.compile(
    r'grand\s+theft\s+auto'
    r'|\bgta\s*(?:v|vi|v i|6|5)\b'
    r'|\bvice\s*city\b'
    r'|\bscarlett\b|\bvodka\b|\blarp\s*city\b'
    r'|\bxvalkyrie\b|\bmoxya\b|\blvegas\b|\bdarner\b|\barclab\b'
    # 非主流启动器：游戏进程/启动器窗口未必带 gta6 字样，单独认一批厂商与启动器名
    r'|\bamerica\s*l(?:a)?unch(?:er)?\b'
    r'|\brockstar\b',
    re.I)


def _game_title_hit(title, games):
    """标题里出现整词的 Grand Theft Auto / GTA V / Vice City 才当作在游戏里。

    不能拿子串直接比：会话窗口标题写着「对比 GtaSub 与 fishsub 项目」，
    'gta' 一命中就把聊天窗口当成游戏，字幕会一直压在别的软件上。
    """
    t = (title or '').lower()
    if not t:
        return False
    if _GAME_TITLE_RE.search(t):
        return True
    for g in games:
        if g and re.search(r'(?<![a-z0-9])' + re.escape(g) + r'(?![a-z0-9])', t):
            return True
    return False


def in_game():
    """只在游戏窗口在前台时返回 True（每 0.25 秒最多探一次）。

    前台短暂抖动不给立刻收：全屏独占偶尔拿不到句柄、系统弹窗抢一下焦点，
    都会让探测瞬间变 False；一 False 就整屏收掉 = 所有字幕一起一闪就没。
    宽限 1 秒，真的切出去了才收。
    """
    if not conf.get('game_only', True):
        return True
    now = time.monotonic()
    if now - _FE['t'] > 0.25:          # 切窗后最多 0.25 秒就重新探
        _FE['t'] = now
        _FE['name'] = front_exe()
        games = [x.strip().lower() for x in str(conf.get('game_process', '')).split(',') if x.strip()]
        ttl = front_title()
        # 前台是自家窗口时，保留上一次的判定：Ctrl+F1 关掉布局面板后焦点会落到
        # 置顶的启动器上，以前这里一律判 False —— 五条字幕同一秒全 hide，而且
        # 只要启动器还压在前面就一直不回来（日志：hide … not in game fishsub启动器.exe）。
        # 切窗空窗（GetForegroundWindow 瞬时返回 0）也不收：日志 10:46:08 那次五条
        # 同时 hide、打印的前台却是启动器，上一轮探测抓到的多半就是空窗。
        mine = (not _FE['name']
                or front_pid() == os.getpid()
                or _FE['name'] in _SELF_PROCESS
                or _FE['name'] in _SHELL_PROCESS
                or (ttl or '').strip().lower().startswith(_SELF_TITLE))
        if mine:
            if _FE['ok']:
                _FE['seen'] = now
        else:
            _FE['ok'] = bool(_FE['name']) and any(g in _FE['name'] for g in games)
            if not _FE['ok'] and _FE['name'] and _FE['name'] not in _UI_PROCESS:
                # 兼容层分支（vodka / larpcity / lvegas / moxya …）自带启动器，前台可能是
                # 启动器进程，名字对不上就再看一眼窗口标题：标题带名单里的词，
                # 或带 GTA 相关的项目名，都算在游戏里。
                _FE['ok'] = _game_title_hit(ttl, games)
            if _FE['ok']:
                _FE['seen'] = now
                _hw = ctypes.windll.user32.GetForegroundWindow()
                if _hw:
                    _FE['hwnd'] = int(_hw)      # 记下来，关布局面板时把焦点还回去
    if _FE['ok']:
        return True
    return (now - _FE['seen']) < 1.0


def vrect():
    """整块虚拟桌面 (x, y, w, h)。多屏时副屏可能是负数坐标。"""
    try:
        u = ctypes.windll.user32
        vx, vy = u.GetSystemMetrics(76), u.GetSystemMetrics(77)
        vw, vh = u.GetSystemMetrics(78), u.GetSystemMetrics(79)
        if vw > 0 and vh > 0:
            return vx, vy, vw, vh
    except Exception:
        pass
    try:
        u = ctypes.windll.user32
        return 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    except Exception:
        return 0, 0, 1920, 1080


class _MONITORINFO(ctypes.Structure):
    _fields_ = [('cbSize', ctypes.c_ulong),
                ('rcMonitor', ctypes.wintypes.RECT),
                ('rcWork', ctypes.wintypes.RECT),
                ('dwFlags', ctypes.c_ulong)]


def _mon_for(x=None, y=None, hwnd=None):
    """某点/某窗口所在显示器的 (l, t, w, h)；拿不到返回 None。"""
    try:
        u = ctypes.windll.user32
        u.MonitorFromPoint.restype = ctypes.c_void_p
        u.MonitorFromPoint.argtypes = [ctypes.wintypes.POINT, ctypes.c_ulong]
        u.MonitorFromWindow.restype = ctypes.c_void_p
        u.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
        hmon = None
        if hwnd:
            hmon = u.MonitorFromWindow(ctypes.c_void_p(int(hwnd)), 2)
        elif x is not None and y is not None:
            hmon = u.MonitorFromPoint(ctypes.wintypes.POINT(int(x), int(y)), 2)
        if not hmon:
            return None
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if u.GetMonitorInfoW(ctypes.c_void_p(hmon), ctypes.byref(mi)):
            r = mi.rcMonitor
            w, h = r.right - r.left, r.bottom - r.top
            if w > 0 and h > 0:
                return r.left, r.top, w, h
    except Exception:
        pass
    return None


def screen_rect(x=None, y=None):
    """字幕居中、折行、夹边的基准屏。

    多屏时优先 (x, y) 所在的那块，其次前台窗口（游戏）所在的那块，最后主屏。
    以前一律用整块虚拟桌面，三屏横排时中心点落在三屏总宽的中间，字幕就整体偏到一边。
    """
    r = _mon_for(x, y)
    if r:
        return r
    try:
        r = _mon_for(hwnd=ctypes.windll.user32.GetForegroundWindow())
        if r:
            return r
    except Exception:
        pass
    try:
        u = ctypes.windll.user32
        return 0, 0, u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    except Exception:
        return 0, 0, 1920, 1080


def load_conf():
    conf = deep_defaults()
    try:
        with open(CONF_PATH, encoding='utf-8') as fh:
            loaded = json.load(fh)
    except (OSError, ValueError):
        return conf
    if not isinstance(loaded, dict):
        return conf
    for k in DEFAULTS:
        if k not in loaded:
            continue
        if k == 'bars' and isinstance(loaded['bars'], dict):
            for bk, bv in loaded['bars'].items():
                if bk in conf['bars'] and isinstance(bv, dict):
                    conf['bars'][bk].update({kk: vv for kk, vv in bv.items()
                                             if kk in conf['bars'][bk]})
        else:
            conf[k] = loaded[k]
    # visible 是僵尸键：主程序里 toggle() 已经 return 掉不再碰它，但 config.json
    # 里还留着历史上被点成 false 的值。热重载一 load 就把它带进内存，五条字幕
    # 当场被 _ov_hide 全清 —— 这就是「字出来一下就没了」的真凶。这里一律钉成 True。
    conf['visible'] = True
    return conf


_CONF_WRITTEN = [0.0]      # 自己写盘的时间戳，用来忽略"自己触发的热重载"


def _merge_in(dst, src, skip):
    """把 src 递归合进 dst，保持 dst 里 dict 的对象身份（bar.cfg 指向它，不能换）。"""
    for k, v in src.items():
        if k in skip:
            continue
        cur = dst.get(k)
        if isinstance(v, dict) and isinstance(cur, dict):
            _merge_in(cur, v, ())
        else:
            dst[k] = v


def save_conf(conf, keys=None):
    """写回配置。

    keys 给定时只认这几个键是自己的，其余键以磁盘上的为准并就地合并 ——
    启动器（_conf.py）也写同一份 config.json，整份覆盖会把对方刚改的值吃掉
    （踩过：改完停留被主程序写 last_station 时改回去）。
    合并不替换字典对象：bar.cfg 指向 conf['bars'][key]，换对象等于把拖拽结果丢掉。
    """
    try:
        disk = None
        try:
            with open(CONF_PATH, encoding='utf-8') as fh:
                disk = json.load(fh)
        except (OSError, ValueError):
            disk = None
        # 启动器还有自己的键（gta=GTA 启动程序路径 等），主程序不认识它们；
        # 整份覆盖会把它们抹掉，所以磁盘上有、内存里没有的键一律补回来。
        if isinstance(disk, dict):
            for dk, dv in disk.items():
                if dk not in conf:
                    conf[dk] = dv
        # color / anchor 只有启动器写：不管这次保存带不带 keys，都以磁盘为准，
        # 否则任何一次 save_conf(conf) 都会把刚选的色覆盖回空。
        if isinstance(disk, dict):
            dbars = disk.get('bars') or {}
            for bk, bv in (conf.get('bars') or {}).items():
                dv = dbars.get(bk) or {}
                if isinstance(bv, dict) and isinstance(dv, dict):
                    for kk in ('color', 'anchor', 'align'):
                        if kk in dv:
                            bv[kk] = dv.get(kk) or ''
        # gta 路径只有启动器写（选 GTA 启动程序），主程序内存里那份是旧的，
        # 任何一次 save_conf(conf) 都会把它覆盖回空 —— 这里以磁盘为准。
        if isinstance(disk, dict) and 'gta' in disk:
            conf['gta'] = disk.get('gta') or ''
        if keys:
            if isinstance(disk, dict):
                _merge_in(conf, disk, set(keys))
                if 'bars' in keys:
                    # 颜色/描边这类字段归启动器写，我们内存里没有就沿用磁盘上的
                    dbars = disk.get('bars') or {}
                    for bk, bv in (conf.get('bars') or {}).items():
                        dv = dbars.get(bk) or {}
                        if isinstance(bv, dict) and isinstance(dv, dict):
                            for kk in ('color', 'anchor', 'align'):
                                # 这两个键只有启动器写，磁盘永远权威，避免改了又被写回
                                if kk in dv:
                                    bv[kk] = dv.get(kk) or ''
        with open(CONF_PATH, 'w', encoding='utf-8') as fh:
            json.dump(conf, fh, ensure_ascii=False, indent=1)
        try:
            _CONF_WRITTEN[0] = os.path.getmtime(CONF_PATH)
        except OSError:
            pass
    except OSError as exc:
        log('save conf failed', exc)


conf = load_conf()
conf['visible'] = True          # 全局显隐已删除：永远显示


def clock_us():
    return time.perf_counter_ns() // 1000


def resample(x, src, dst):
    if src == dst or len(x) == 0:
        return x.astype(np.float32, copy=False)
    n = max(1, int(round(len(x) * dst / src)))
    idx = np.linspace(0.0, len(x) - 1.0, n)
    return np.interp(idx, np.arange(len(x), dtype=np.float64), x).astype(np.float32)


# ---------------------------------------------------------------- 设备探测
def list_devices():
    """枚举所有回环设备。默认播放设备的回环排第一位（auto 就取它）。

    原来按索引第一台取，结果笔记本 HDMI（Mi Monitor）排在前面，
    而声音其实走耳机，抓到的是一路静音 —— 引擎永远 SEARCHING、一条字幕都不出。
    """
    out = []
    try:
        pya = pyaudiowpatch.PyAudio()
    except OSError as exc:
        log('audio init failed', exc)
        return out
    default = ''
    try:
        for d in pya.get_loopback_device_info_generator():
            name = re.sub(r'\s+', ' ', d.get('name', ''))
            out.append(('loopback:%d' % d['index'], name,
                        int(d.get('defaultSampleRate') or 0),
                        int(d.get('maxInputChannels') or 0)))
        try:
            dflt = pya.get_default_wasapi_loopback()
            default = 'loopback:%d' % dflt['index']
        except (OSError, LookupError):
            default = ''
    except (OSError, LookupError) as exc:
        log('enum failed', exc)
    finally:
        pya.terminate()
    if default:
        out.sort(key=lambda x: 0 if x[0] == default else 1)
        log('default loopback', default, out[0][1][:40] if out else '')
    return out


def probe_devices():
    return list_devices()


# ---------------------------------------------------------------- 引擎
def _norm_name(text):
    return re.sub(r'\s+', ' ', (text or '')).strip().lower()


def _strip_loopback(name):
    return re.sub(r'\s*\[loopback\]\s*$', '', _norm_name(name), flags=re.I)


def default_loopback_index(pya):
    """默认播放设备的回环。三种拿法依次退：官方接口 → 默认输出同名匹配 → 名字前缀匹配。"""
    try:
        dflt = pya.get_default_wasapi_loopback()
        if dflt is not None:
            return int(dflt['index'])
    except Exception:                                  # noqa: BLE001
        pass
    target = ''
    try:
        spk = pya.get_default_wasapi_output()
        if spk is not None:
            target = _strip_loopback(spk.get('name'))
    except Exception:                                  # noqa: BLE001
        target = ''
    cand = []
    try:
        for d in pya.get_loopback_device_info_generator():
            cand.append((int(d['index']), _strip_loopback(d.get('name'))))
    except Exception:                                  # noqa: BLE001
        return None
    if target:
        for idx, name in cand:
            if name == target:
                return idx
        for idx, name in cand:
            if target[:16] and (target[:16] in name or name[:16] in target):
                return idx
    # 兜底：跳过明显是显示器/虚拟线的，取第一台真实扬声器回环
    for idx, name in cand:
        if not any(bad in name for bad in ('nvidia', 'hdmi', 'mi monitor', 'virtual')):
            return idx
    return cand[0][0] if cand else None


def pick_loopback(pya, want='auto'):
    """把配置里的设备说明换算成真实的回环设备 index。"""
    want = (want or 'auto').strip()
    try:
        devices = {int(d['index']): d for d in pya.get_loopback_device_info_generator()}
    except Exception:                                  # noqa: BLE001
        devices = {}
    if want.startswith('loopback:'):
        try:
            idx = int(want.split(':', 1)[1])
        except ValueError:
            idx = -1
        if idx in devices:
            return idx, devices[idx]
        log('device gone, fallback to default', want)
    elif want.lower() not in ('', 'auto'):
        key = _norm_name(want)
        for idx, d in devices.items():
            if key and key in _norm_name(d.get('name')):
                return idx, d
    idx = default_loopback_index(pya)
    if idx in devices:
        return idx, devices[idx]
    return (min(devices) if devices else None), (devices.get(min(devices)) if devices else None)


def probe_rms(pya, index, seconds=0.5):
    """开 0.5 秒听一下这台回环有没有声音，用来在"默认设备是静音"时自动换一台。"""
    try:
        info = pya.get_device_info_by_index(index)
        rate = int(info.get('defaultSampleRate') or 48000)
        chans = max(1, int(info.get('maxInputChannels') or 2))
        block = max(256, rate // 10)
        st = pya.open(format=pyaudiowpatch.paFloat32, channels=chans, rate=rate,
                      input=True, input_device_index=index,
                      frames_per_buffer=block)
    except Exception as exc:                           # noqa: BLE001
        log('probe failed', index, type(exc).__name__, exc)
        return 0.0
    peak = 0.0
    try:
        for _ in range(max(1, int(seconds * 10))):
            buf = st.read(block, exception_on_overflow=False)
            y = np.frombuffer(buf, dtype=np.float32)
            if y.size:
                peak = max(peak, float(np.abs(y).max()))
    except Exception:                                  # noqa: BLE001
        pass
    finally:
        try:
            st.stop_stream()
            st.close()
        except Exception:                              # noqa: BLE001
            pass
    return peak


def best_loopback(pya, skip=None):
    """听一遍所有回环设备，返回声音最大的那台 (index, peak)。"""
    best = (None, 0.0)
    try:
        infos = [(int(d['index']), d) for d in pya.get_loopback_device_info_generator()]
    except Exception:                                  # noqa: BLE001
        return best
    for idx, info in infos:
        if idx == skip:
            continue
        peak = probe_rms(pya, idx)
        log('probe', 'loopback:%d' % idx, (_norm_name(info.get('name')) or '')[:32],
            '%.3f' % peak)
        if peak > best[1]:
            best = (idx, peak)
    return best


# ---------------------------------------------------------------- 引擎


class Engine:
    """把回环音频打成 VASR 帧喂给 gamesub worker，事件进队列。"""

    def __init__(self):
        self.proc = None
        self.alive = False
        self.device = None
        self.events = queue.Queue()
        self.stream = None
        self._auto_switch_done = False
        self.level = 0.0        # 当前抓到的声音大小（0~1，带衰减），给看门狗判断"有没有声音"

        self.gen = 0            # 每次 start() 加一，旧的音频/读线程看到代次变了就退场
        self._no_res_at = 0.0   # worker 报「No recognition resources」的时刻（monotonic）

    def log(self, *parts):
        log('[engine]', *parts)

    def start(self, device):
        self.stop()
        self.device = device or 'auto'
        env = dict(os.environ)
        env['PYTHONPATH'] = APP + os.pathsep + LIBS
        env['PYTHONUTF8'] = '1'
        env['PYTHONIOENCODING'] = 'utf-8'
        env['GAMESUB_LOOPBACK'] = '0'
        if USE_WORKER:
            cmd = [RUNTIME, '-X', 'utf8', '-u', '-m', 'gamesub',
                   '--resources', RES_DIR, '--language', 'zh-Hans', 'veyra-worker']
        else:
            cmd = [RUNTIME, '-X', 'utf8', '-u', '-m', 'gamesub',
                   '--db', DB, '--config', CFG, 'listen',
                   '--device', self.device if str(self.device).startswith('loopback:')
                   else self._first_loopback(), '--json', '--no-web']
        try:
            # worker 的 stderr 别丢：它一崩就重启，不落盘就永远查不到原因
            try:
                _err = open(os.path.join(HERE, 'engine.err'), 'ab', buffering=0)
            except OSError:
                _err = subprocess.DEVNULL
            self.proc = subprocess.Popen(
                cmd, cwd=HERE, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                stderr=_err, env=env,
                creationflags=0x08000000, bufsize=0)
        except OSError as exc:
            self.log('spawn failed', exc)
            return False
        self.alive = True
        self.gen += 1
        my = self.gen
        threading.Thread(target=self._reader, args=(my,), daemon=True).start()
        if USE_WORKER:
            threading.Thread(target=self._audio, args=(my,), daemon=True).start()
        self.log('worker', self.proc.pid, 'device', self.device)
        return True

    def stop(self):
        self.alive = False
        proc, self.proc = self.proc, None
        if proc is not None:
            try:
                self._send(F_QUIT, b'', 0)
            except Exception:
                pass
            try:
                proc.kill()
            except OSError:
                pass
        # 音频流只 stop_stream 打断阻塞的 read，close 交给 _audio 线程的 finally。
        # 原来在这里直接 close：read 还在跑，WASAPI 内部堆被写坏 ->
        # 0xC0000374 HEAP_CORRUPTION，正是「反复重启」时随机崩的原因。
        stream = self.stream
        if stream is not None:
            try:
                stream.stop_stream()
            except Exception:
                pass

    def _send(self, kind, payload=b'', playout=0, epoch=1):
        proc = self.proc
        if proc is None or proc.poll() is not None:
            return
        try:
            proc.stdin.write(HEADER.pack(MAGIC, kind, epoch, int(playout),
                                         len(payload), 0) + payload)
            proc.stdin.flush()
        except (OSError, ValueError):
            pass

    def _first_loopback(self):
        for dev, _name, _rate, _ch in list_devices():
            return dev
        return 'loopback:0'

    def _config(self, channels=1):
        # 立体声才能让引擎用左右电平差判「这是不是车里的音源」（2.2.5 的离车过滤）。
        payload = dict(
            protocol=2, sample_rate=SR, channels=int(channels),
            channel_mask=(3 if int(channels) > 1 else 4),
            sample_format='f32le', offset_ms=int(conf.get('offset_ms', 0)),
            npc_mode='precision', npc_mode_revision=0,
            caption_size=1, caption_position=1,
            radio_label='', podcast_label='')
        try:
            body = json.dumps(payload).encode('utf-8')
        except (TypeError, ValueError):
            body = b'{}'
        self._send(F_CONFIG, body, 0)

    def _reader(self, my=None):
        proc = self.proc
        if proc is None:
            return
        for raw in proc.stdout:
            if my is not None and self.gen != my:
                break
            try:
                ev = json.loads(raw.decode('utf-8', 'replace'))
            except ValueError:
                continue
            if isinstance(ev, dict) and (ev.get('event') or ev.get('state')):
                self.events.put(ev)
                if (ev.get('event') == 'error'
                        and 'No recognition resources' in str(ev.get('message') or '')):
                    # 没下字幕库：重开多少次都一样，别每 8 秒拉一个新进程
                    self._no_res_at = time.monotonic()
        self.log('worker exited', proc.poll())

    def _audio(self, my=None):
        pya = None
        try:
            pya = pyaudiowpatch.PyAudio()
            idx, info = pick_loopback(pya, self.device or 'auto')
            if info is None or idx is None:
                self.log('no loopback device')
                return
            self.device = 'loopback:%d' % idx
            # 这台 XIBERIA 的回环只认 192000，压到 48000 直接
            # OSError -9997 Invalid sample rate 然后每秒崩一次 —— 按设备默认走。
            rate = int(info['defaultSampleRate'])
            channels = max(1, int(info['maxInputChannels']))
            block = max(256, rate // 10)
            self.log('open', self.device, info.get('name'), rate, channels)
            stream = pya.open(format=pyaudiowpatch.paFloat32, channels=channels,
                              rate=rate, input=True,
                              input_device_index=info['index'],
                              frames_per_buffer=block)
            self.stream = stream
            self.audio_ch = 2 if channels > 1 else 1
            self._config(self.audio_ch)
            opened = time.monotonic()
            peak = 0.0
            while self.alive and (my is None or self.gen == my):
                buf = stream.read(block, exception_on_overflow=False)
                y = np.frombuffer(buf, dtype=np.float32)
                if y.size:
                    peak = max(peak, float(np.abs(y).max()))
                    self.level = max(float(np.abs(y).max()), self.level * 0.85)
                if (not self._auto_switch_done and conf.get('auto_device', True)
                        and time.monotonic() - opened > 5.0 and peak < 0.004):
                    # 默认那台是静音的（HDMI/显示器），换到真出声的那台
                    self._auto_switch_done = True
                    other, other_peak = best_loopback(pya, skip=idx)
                    if other is not None and other_peak > max(0.01, peak * 4):
                        self.log('auto switch', 'loopback:%d' % other,
                                 'peak %.3f' % other_peak)
                        self.device = 'loopback:%d' % other
                        try:
                            stream.stop_stream()
                            stream.close()
                        except Exception:
                            pass
                        self.stream = None
                        self.gen += 1
                        threading.Thread(target=self.start, args=(self.device,),
                                         daemon=True).start()
                        return
                if channels > 2 and y.size % channels == 0:
                    # 多声道端点（耳机的 7.1 虚拟环绕常见 8 声道）声音不一定落在
                    # 前两道：按累计能量挑最响的两道，换个用户的设备也能对上。
                    _m = y.reshape(-1, channels)
                    _e = np.abs(_m).mean(axis=0)
                    _prev = getattr(self, '_ch_energy', None)
                    self._ch_energy = _e if _prev is None or _prev.shape != _e.shape else _prev * 0.85 + _e * 0.15
                    _pick = np.sort(np.argsort(self._ch_energy)[::-1][:2])
                    y = np.stack([resample(_m[:, _pick[0]], rate, SR),
                                  resample(_m[:, _pick[1]], rate, SR)], axis=1).ravel()
                elif channels > 1 and y.size % channels == 0:
                    y = y.reshape(-1, channels)[:, :2]
                    if y.shape[1] == 1:
                        y = np.repeat(y, 2, axis=1)
                    y = np.stack([resample(y[:, 0], rate, SR),
                                  resample(y[:, 1], rate, SR)], axis=1).ravel()
                else:
                    y = resample(y, rate, SR)
                if y.size == 0 or not np.isfinite(y).all():
                    continue
                self._send(F_AUDIO,
                           np.ascontiguousarray(y, dtype='<f4').tobytes(),
                           clock_us())
        except Exception as exc:  # noqa: BLE001  音频线程不能静默死
            self.log('audio failed', type(exc).__name__, exc)
        finally:
            if my is not None and self.gen != my:
                return                  # 已经被新的一代接管，别去关新流
            if self.stream is not None:
                try:
                    self.stream.close()
                except Exception:
                    pass
                self.stream = None
            if pya is not None:
                try:
                    pya.terminate()
                except Exception:
                    pass


# ---------------------------------------------------------------- 单条字幕窗
KIND_PX = {'t': 0.56, 'c': 1.0, 'e': 0.72}
KIND_FG = {'t': '#ff9ec7', 'c': '#ffffff', 'e': '#cfd8e3'}

# 警用电台的说话方：引擎的 speaker_role（三档）优先，字幕库现成的中文 speaker 兜底。
POLICE_ROLE_ZH = {'dispatcher': '调度', 'officer': '警员', 'air_dispatch': '空中调度',
                  'military': '军方', 'air_unit': '空中单位'}
# 播报行前面那个小图标：只给认得出来的角色挂，认不出就空着（不挂兜底信号柱，免得多余）
POLICE_SPK_ICON = {'调度': 'spk_dispatcher', '警员': 'spk_officer',
                   '空中调度': 'air',            # 说话的就是天上那架，塔台太绕
                   '军方': 'spk_military', '空中单位': 'spk_air_unit'}
# 单位类型 -> 图标（空中/战术/特警/路障/水上 是日志里真实出现过的五种）
# 引擎给的是中文字面值（police_scope_recipes.py），短名/全名都收
POLICE_UNIT_ICON = {'空中': 'air', '空中单位': 'air',
                    '战术': 'tactical', '战术单位': 'tactical',
                    '特警': 'swat', '警犬': 'k9', '警犬单位': 'k9',
                    '路障': 'roadblock', '水上': 'boat', '水上单位': 'boat',
                    '警力': 'badge', '巡逻': 'badge', '侦查': 'badge', '跟踪': 'badge',
                    '交通': 'car', '增援': 'reinforce', '急救': 'emt', '消防': 'fire',
                    '海岸警卫队': 'coastguard', '绳降单位': 'rappel', '国安局': 'noose',
                    '军方增援': 'military', '坦克支援': 'tank'}
# 兜底：值域实测 39 种中文单位名（警力/增援/空中一号/狙击组/谈判人员…），
# 穷举必漏，按关键词归类；顺序从具体到泛化，命中即返回。
POLICE_UNIT_RULES = (
    (('狙击',), 'sniper'),
    (('拖车',), 'tow'),
    (('谈判',), 'negotiator'),
    (('鉴证',), 'forensics'),
    (('掩护',), 'cover'),
    (('坦克', '装甲'), 'tank'),
    (('空中', '直升机'), 'air'),
    (('警犬',), 'k9'),
    (('水上', '水警', '海岸'), 'boat'),
    (('消防',), 'fire'),
    (('急救', '医疗', '兽医'), 'emt'),
    (('国安',), 'noose'),
    (('特警', 'swat', 'SWAT'), 'swat'),
    (('战术',), 'tactical'),
    (('绳降',), 'rappel'),
    (('路障',), 'roadblock'),
    (('军方', '军事'), 'military'),
    (('增援', '支援', '快速响应'), 'reinforce'),
    (('警力', '警'), 'badge'),
)


def _unit_icon(u):
    """单位名 → 图标名；精确表优先，其次关键词，认不出就不挂图标。"""
    u = str(u or '').strip()
    if not u:
        return ''
    hit = POLICE_UNIT_ICON.get(u)
    if hit:
        return hit
    for keys, name in POLICE_UNIT_RULES:
        if any(k in u for k in keys):
            return name
    return ''
# 威胁三档：实心枪 / 轮廓枪 / 淡枪
POLICE_THREAT_ICON = {'确认持械': 'gun_confirmed', '武装嫌犯': 'gun_confirmed',
                      '重武装嫌犯': 'gun_confirmed', '疑似持械': 'gun_suspected',
                      '可能携带武器': 'gun_maybe'}
# 播报里已经在喊开火，威胁还停在「疑似」就是自相矛盾——就地升级
POLICE_FIRE_WORDS = ('开火', '交火', '枪响', '开枪', '射击', '火力压制')
POLICE_THREAT_UPGRADE = ('可能携带武器', '疑似持械', '武装嫌犯')
POLICE_ROLE_FG = {'dispatcher': '#7fd1ff', 'officer': '#ffd166', 'air_dispatch': '#a6f0c6',
                  'military': '#ff9f7f', 'air_unit': '#c6b3ff'}
POLICE_SPEAKER_ZH = {'空中警用扩音': ('空中扩音', '#a6f0c6'), '机场塔台': ('塔台', '#c6b3ff')}


def _kind_parts(kind):
    # kind 可以带颜色后缀：'c|#ffd166' -> ('c', '#ffd166')，其余原样返回、颜色为空
    if isinstance(kind, str) and '|' in kind:
        base, _, fg = kind.partition('|')
        return base, fg
    return kind, ''


def _kbase(kind):
    return _kind_parts(kind)[0]


def police_voice(ev, item=None):
    # 这条警情是谁在说：返回 (中文标签, 颜色)，认不出就 ('', '')
    item = item if isinstance(item, dict) else {}
    ev = ev if isinstance(ev, dict) else {}
    role = (item.get('speaker_role') or ev.get('speaker_role') or '').strip()
    if role:
        # 呼号（726 / 438 这类纯数字）不是角色名，补成「警员 726」
        if role.isdigit() and len(role) <= 5:
            return '警员 ' + role, POLICE_ROLE_FG.get('officer', '')
        return POLICE_ROLE_ZH.get(role, role), POLICE_ROLE_FG.get(role, '')
    spk = (item.get('speaker') or ev.get('speaker') or '').strip()
    if spk in POLICE_SPEAKER_ZH:
        return POLICE_SPEAKER_ZH[spk]
    return '', ''

SAMPLE = {
    # 歌名行也要占位，否则布局里量到的高度比游戏里矮一行
    'music': [('歌名 · 歌手', 't'), ('上一句歌词', 'e'), ('当前这一句歌词', 'c'),
              ('the current lyric line', 'e'), ('下一句歌词', 'e')],
    'radio': [('电台', 't'), ('你越伤心，我们越好听。', 'c'),
              ('The sadder you are, the better we sound.', 'e')],
    'npc': [('路人', 't'), ('这条街上谁不认识我？', 'c'),
            ("Who on this street doesn't know me?", 'e')],
    'station': [('雷奥奈达爵士电台', 'c')],
    # 警情：占位用全角空格顶出图标槽（编辑布局里 OVERLAY 被隐藏，图标画不出来，
    # 但要按真实行宽量折行），文字照游戏里的实际拼接来写 —— 外观/单位行没有前缀，
    # 威胁只有图标没有「威胁」两字，播报是「说话方｜台词」+ 下面一行英文。
    'policehud': [('警情 · 追捕中 · 3 个单位在追', 't'),
                  ('\u3000白人男性 · 30多岁 · 健壮 · 上装 蓝色短袖衬衫 · \u3000载具 徒步', 'e'),
                  ('\u3000战术单位 在途 · \u3000空中单位 在途', 'e'),
                  ('\u3000最后位置 露水人鱼 · \u3000视线 目视中 · \u3000可能携带武器', 'e'),
                  ('调度｜调度中心，各单位正在部署路障。', 'c'),
                  ('Dispatch, all units are deploying roadblocks.', 'e')],
}


def _resolve_overlap(items):
    """歌词条与别的字幕条压在一起时，把歌词整块往上让。

    对白、路人、电台这些是「谁在说话」的主信息，位置不该被歌词挤走；
    歌词本来就是配菜，撞上了往上挪一格更符合观看习惯。
    只挪这一次的绘制矩形，不写回 config —— 换下一句、条不撞了，它自己回原位。
    """
    if len(items) < 2:
        return items
    by = {}
    for it in items:
        k = it.get('key')
        if k:
            by[k] = it
    mus = by.get('music')
    if mus is None:
        return items

    def box(it):
        r = it.get('rect') or (0, 0, 0, 0)
        return r[0], r[1], r[0] + r[2], r[1] + r[3]

    mx0, my0, mx1, my1 = box(mus)
    if mx1 <= mx0 or my1 <= my0:
        return items
    # 歌词条整块的高度（含底板留白），让路时整块一起挪
    h = my1 - my0
    ny = my0
    for k, other in by.items():
        if k == 'music':
            continue
        ox0, oy0, ox1, oy1 = box(other)
        if ox1 <= ox0 or oy1 <= oy0:
            continue
        if mx0 < ox1 and ox0 < mx1 and my0 < oy1 and oy0 < my1:
            # 挪到这条的上方：底边离它的顶边留 10px
            ny = min(ny, oy0 - 10 - h)
    if ny == my0:
        return items
    ny = max(0, ny)
    out = []
    for it in items:
        if it is mus:
            r = it['rect']
            out.append(dict(it, rect=(r[0], ny, r[2], r[3])))
        else:
            out.append(it)
    return out


class Bar:
    """一条独立的置顶透明字幕窗。位置 / 宽度 / 缩放 / 行数各自独立。"""

    def __init__(self, root, key):
        self.root = root
        self.key = key
        self.cfg = conf['bars'][key]
        self.labels = []
        self.lines = []
        self.until = 0.0
        self._shown = False
        self._ov_item = None
        self.line_icons = {}          # 行索引 → 图标名（_overlay 在文字左侧画）
        self._police_panel_icons = []
        self._police_status = None
        self._police_stamp = 0.0
        self._police_subj = ''
        self._police_place = ''
        self._police_report = ''
        self._police_keep = {}
        self._police_gen = 0
        self._depl_gen = {}
        self._case_stamp = 0.0
        self._police_ui_ts = 0.0
        self._police_open_key = None
        self._police_phase = ''
        self.config_mode = False
        self.drag = None
        self.w = 600
        self.h = 200
        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        self.win.attributes('-topmost', True)
        self.win.attributes('-transparentcolor', TRANSPARENT)
        self.win.configure(bg=TRANSPARENT, highlightthickness=0)
        self.panel = tk.Frame(self.win, bg=TRANSPARENT)
        self.panel.pack(fill='both', expand=True)
        self.layout()

    # ---- 尺寸
    def s(self):
        return max(1.0, self.root.winfo_fpixels('1i') / 96.0)

    def px(self):
        s = self.s()
        return max(12, int(round(float(conf['size']) * s * float(self.cfg['scale']))))

    def layout(self, auto=True):
        for lb in self.labels:
            lb.destroy()
        self.labels = []
        for sh in getattr(self, 'shadows', []):
            try:
                sh.destroy()
            except tk.TclError:
                pass
        self.shadows = []
        s = self.s()
        px = self.px()
        lines = max(1, min(7, int(self.cfg['lines'])))
        line_h = max(px + 4, int(px * 1.28))
        # w 一律不低于内置设计宽（BAR_WIDTH）：config.json 里的 w 会被旧版本、
        # 启动器、热重载在不同时候写成 320/820 两个值，跟着它走设置模式就是
        # 480 的窄框、运行态是 1230 的宽条，拖到最右的 x 会被重新夹一遍。
        _wv = max(200, int(self.cfg.get('w') or 0), int(BAR_WIDTH.get(self.key, 320)))
        _base = int(_wv * s * float(self.cfg['scale']))
        # 设置模式和运行态必须同宽：只看 cfg['w'] 的话，配置里 w 一旦被启动器
        # 或旧版本写成另一个值，设置里是 480 的窄框、运行时是 1230 的宽条，
        # 拖到「最右」的 x 会被按宽条重新夹一遍，看着就往左缩。
        # 这里把文字实际宽度也算进来，两边取大的那个。
        _need = 0
        try:
            if OVERLAY is not None:
                _nx = self.px()
                for _t in self.texts_now():
                    if _t:
                        _need = max(_need, OVERLAY.text_width(_t, _nx, False))
        except Exception:
            _need = 0
        # 整条宽度只由配置/设计宽决定，绝不再跟着单句文字长短伸缩：
        # 一旦把 _need 算进来，换成一句更长的对白整条就横着变宽，
        # 居中/右对齐的条表现成「一会儿左一会儿右」，进出设置时又会因为
        # 示例文字和真实文字不同而变长变短。
        self.full_w = int(max(200, _base))
        # 文字比整条宽时缩字号把它装进去（宽度不动，只让这一句的字小一点）。
        if _need and _need + 32 > self.full_w:
            px = max(10, int(round(px * float(self.full_w - 32) / float(_need))))
            line_h = max(px + 4, int(px * 1.28))
        _a0 = self.align_code()
        # 设置模式和运行态一律同宽：以前左右对齐的条在设置里画成 760，
        # 退出后恢复整条宽，同样表现为「进一次设置就变长变短」。
        self.w = self.full_w
        self.h = line_h * lines + int(2 * s)   # 只留 2px 防边缘抗锯齿裁切，不再留 8px 空档
        vx, vy, sw, sh = vrect()
        if auto and not self.cfg.get('placed'):
            # 默认位置按主屏算（多屏时虚拟桌面横跨两块，居中会落到中间缝上）
            self.place_default(self.root.winfo_screenwidth(), self.root.winfo_screenheight())
            self.cfg['placed'] = True
        # 归一化坐标：cfg 里存的是相对主屏的比例（xr/yr），换分辨率或换屏时
        # 按新屏幕尺寸还原，不会再出现「4K 上摆好、切 1080p 全跑到左上角」。
        # 老配置没有 xr/yr，就在这一次按当前屏幕反算出来并落盘（一次性迁移）。
        _migrated = False
        _sw0 = max(1, int(self.root.winfo_screenwidth()))
        _sh0 = max(1, int(self.root.winfo_screenheight()))
        if self.cfg.get('norm') and 'xr' in self.cfg and 'yr' in self.cfg:
            x = int(round(float(self.cfg['xr']) * _sw0))
            _y_in = int(round(float(self.cfg['yr']) * _sh0))
        else:
            x = int(self.cfg.get('x', 0))
            _y_in = int(self.cfg['y'])
            self.cfg['xr'] = x / float(_sw0)
            self.cfg['yr'] = _y_in / float(_sh0)
            self.cfg['norm'] = 1
            _migrated = True
        # 已迁移（tight）：cfg['x'] 就是收紧窗口的左边，夹到屏幕内即可；
        # 未迁移：按老口径当「整条左边界」处理
        _lim = self.full_w
        x = min(max(vx, x), max(vx, vx + sw - _lim))
        self.cfg['x'] = x
        self.cfg['xr'] = x / float(_sw0)
        # 不做吸附：拖到哪儿就放哪儿，只保证整条留在屏幕内。
        # （以前一旦压到下边缘 8px 内就被钉死在底部，拖到"快贴底"也会被吸下去。）
        _y = int(_y_in)
        # 只做「别整条掉出屏幕」的最低限度夹取：顶边只要还在屏幕里就原样保留，
        # 不按高度反推位置（按高度夹会让重进设置时整条上下跳一截）。
        y = max(vy, min(_y, vy + sh - 40))
        if int(self.cfg['y']) != y:
            self.cfg['y'] = y
        self.cfg['yr'] = y / float(_sh0)
        # 窗口比整条窄时，按对齐方式把窗口贴到对应那一侧（跟 on_release 的反算互为逆）
        _wx = x
        if self.full_w > self.w:
            if _a0 == 'e':
                _wx = x + self.full_w - self.w
            elif _a0 == 'c':
                _wx = x + (self.full_w - self.w) // 2
        self.win.geometry('%dx%d+%d+%d' % (self.w, self.h, _wx, y))
        bg = '#161d2b' if self.config_mode else TRANSPARENT
        al = {'w': 'left', 'c': 'center', 'e': 'right'}[self.align_code()]
        anc = {'left': 'w', 'center': 'center', 'right': 'e'}[al]
        jus = {'left': 'left', 'center': 'center', 'right': 'right'}[al]
        self.shadows = []
        for i in range(lines):
            sh = tk.Label(self.panel, bg=bg, fg='#000000',
                          font=(conf['font'], -px, 'bold'), justify=jus,
                          wraplength=0, anchor=anc)
            for _dx, _dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                sh.place(x=_dx, y=i * line_h + _dy, width=self.w, height=line_h)
            self.shadows.append(sh)
            lb = tk.Label(self.panel, bg=bg, fg=conf['color'],
                          font=(conf['font'], -px, 'bold'), justify=jus,
                          wraplength=0, anchor=anc)
            lb.place(x=0, y=i * line_h, width=self.w, height=line_h)
            self.labels.append(lb)
        self.lines = [('', 'e')] * lines
        self.apply()
        if self.config_mode:
            self.bind_drag()
            self.show_sample()
        log('layout', self.key, '%dx%d+%d+%d' % (self.w, self.h, x, y),
            'px=%d lines=%d scale=%.2f%s' % (px, lines, float(self.cfg['scale']),
                                             ' norm' if _migrated else ''))
        if _migrated:
            # 一次性迁移：把算出来的 xr/yr 落盘，下次启动就按屏幕尺寸还原
            try:
                save_conf(conf)
            except Exception:
                pass

    def texts_now(self):
        return [t for t, _ in (self.lines or []) if t]

    def place_default(self, sw, sh):
        s = self.s()
        slot = {'music': 330, 'radio': 150, 'npc': 56, 'station': 305, 'policehud': 0}[self.key]
        if self.key == 'policehud':
            self.cfg['x'] = int((sw - self.w) // 2)        # 警情面板：顶部整条
        elif self.key == 'music':
            self.cfg['x'] = int(sw - self.w - 40 * s)      # 歌词贴右边
        else:
            self.cfg['x'] = int((sw - self.w) // 2)        # 电台 / 路人居中
        self.cfg['ax'] = (self.cfg['x'] + self.w) if self.key == 'music' \
            else (self.cfg['x'] + self.w // 2)
        self.cfg['y'] = int(46 * s) if self.key == 'policehud' else int(sh - self.h - slot * s)

    def _wrap_px(self, text, px, room, bold):
        """按像素宽度折行：中文按字断，英文按词断（词太长才退化成按字断）。"""
        import re as _re
        text = (text or '').strip()
        if not text:
            return ['']
        if OVERLAY is None:
            return [text]
        if OVERLAY.text_width(text, px, bold) <= room:
            return [text]

        tokens = _re.findall(r"[A-Za-z0-9'’\-\.]+\s*|\s+|[^\s]", text)
        out, cur = [], ''
        for tk in tokens:
            if not tk:
                continue
            probe = cur + tk
            if cur and OVERLAY.text_width(probe, px, bold) > room:
                out.append(cur.rstrip())
                cur = tk.lstrip()
                # 单个词就超宽：按字硬切
                while cur and OVERLAY.text_width(cur, px, bold) > room:
                    cut = len(cur)
                    while cut > 1 and OVERLAY.text_width(cur[:cut], px, bold) > room:
                        cut -= 1
                    out.append(cur[:cut])
                    cur = cur[cut:]
            else:
                cur = probe
        if cur.strip():
            out.append(cur.rstrip())
        # 悬挂标点：尾巴上只剩逗号句号这类标点时，挂回上一行，不单占一行
        if len(out) > 1 and out[-1] and all(ch in '，。！？、；：,.' for ch in out[-1].strip()):
            out[-2] = (out[-2] + out[-1]).rstrip()
            out.pop()
        return out or [text]

    def apply(self):
        s = self.s()
        base = self.px()
        fam = conf['font']
        al = {'w': 'left', 'c': 'center', 'e': 'right'}[self.align_code()]
        jus = {'left': 'left', 'center': 'center', 'right': 'right'}.get(al, 'right')
        pad = int(44 * s)
        full = max(200, getattr(self, 'full_w', self.w))
        # 电台/路人/警情是居中的，两侧各让出一字多的空档；歌词右对齐只放宽左侧
        # 居中三条（电台/路人/警情）两侧各多给两字半的空档
        extra = 0 if self.key == 'music' else int(7.2 * base)
        room = max(80, full - pad + extra)
        # 折行宽度至少给到屏幕的九成：地名再长也整行放得下，不会折半句
        _vw = screen_rect(self.cfg.get('x'), self.cfg.get('y'))[2]
        room = max(room, _vw - int(96 * s))
        room = min(room, _vw - 60)
        # 折行判定再宽松一点：多塞一两个字，避免「就差一个中文」整句掉到第二行
        wrap_room = max(120, int(room * 1.07) + int(14 * s))

        def font_for(px, kind):
            return tkfont.Font(family=fam, size=-px,
                               weight='bold' if _kbase(kind) == 'c' else 'normal')

        def px_of(kind):
            return max(13, int(round(base * KIND_PX.get(_kbase(kind), 0.7))))

        own = (self.cfg.get('color') or '').strip()

        def fg_for(kind):
            # 自定义颜色只作用这条的主行；上一句/英文原文/标签保持默认
            if _kbase(kind) == 'c':
                return own or conf['color']
            return KIND_FG.get(_kbase(kind), '#cfd8e3')

        sizes = []
        for lb, (text, kind) in zip(self.labels, self.lines):
            text = text or ''
            px = px_of(kind)
            f = font_for(px, kind)
            # 不缩字号：量出这行要占几行，多出来的按行折行（字号保持档位不变）
            wid = f.measure(text) if text else 0
            # 只在这里算一次折行，绘制端直接用结果，避免两套量宽（Tk / GDI）在边界上打架
            chunks = self._wrap_px(text, px, wrap_room, _kbase(kind) == 'c') if (text and wid > wrap_room) else [text or '']
            nlines = len(chunks)
            wrap = nlines > 1
            fg = _kind_parts(kind)[1] or fg_for(kind)
            # anchor 必须在每次 apply 时一起改：改对齐后 label 是复用的，
            # 只改 justify 不改 anchor，示例框仍按旧对齐贴边（看起来"往右偏"）
            _anc = {'left': 'w', 'center': 'center', 'right': 'e'}[al]
            lb.configure(text=text, fg=fg, justify=jus, anchor=_anc,
                         wraplength=(wrap_room if wrap else 0),
                         font=(fam, -px, 'bold' if _kbase(kind) == 'c' else 'normal'))
            sizes.append((px, kind, text, wrap, f.metrics('linespace'), nlines, chunks))

        _anc_all = {'left': 'w', 'center': 'center', 'right': 'e'}[al]
        for _sh in getattr(self, 'shadows', []):
            try:
                _sh.configure(justify=jus, anchor=_anc_all)
            except Exception:
                pass

        # 紧凑行距：按各自字高排，整体在窗内垂直居中；换行的行按实际行数占高
        gaps = []
        for (px, kind, _t, _wrap, _ls, nlines, _ch) in sizes:
            if _kbase(kind) in ('t', 'c'):
                g = int(px * 1.24)
            else:
                g = int(px * 1.30)
            gaps.append(g * max(1, nlines))
        last = -1
        for _i, _t in enumerate(self.lines[:len(self.labels)]):
            if (_t[0] or '').strip():
                last = _i
        if last >= 0:
            # 末行按字体真实行高（含下伸部），字完整、底边不切
            gaps[last] = max(13, int(sizes[last][4]))

        shown_total = 0
        for _i, _g in enumerate(gaps[:len(self.labels)]):
            if (self.lines[_i][0] or '').strip():
                shown_total += _g
        total = shown_total
        if total:
            # 窗口高度只包住实际用到的行：多出来的空行不再留成黑带
            want = total
            if abs(want - self.h) > 2:
                geo = self.win.geometry().split('+')
                x = int(geo[1]) if len(geo) > 2 else 0
                y = int(geo[2]) if len(geo) > 2 else 0
                _vx, _vy, _vw, sh = screen_rect(self.cfg.get('x'), self.cfg.get('y'))
                # 不吸附：高度变化时只保顶边不动（往下收），
                # 不因为"靠近底边"就把整条钉到屏幕最下沿。
                y = max(0, y)
                self.h = want
                self._fit_h = self.h
                self.win.geometry('%dx%d+%d+%d' % (self.w, self.h, x, y))
                self.win.update_idletasks()
        # 条身只包住实际文字：闪烁/重合成的面积跟着变小，字一个不动
        need = 0
        for _px, _kind, _text, _wrap, _ls, _nl, _ch in sizes:
            if not (_text or '').strip():
                continue
            _wp = font_for(_px, _kind).measure(_text)
            if _wrap:
                _wp = min(room, _wp)
            need = max(need, _wp)
        if need:
            need = min(full, int(need + 28 * s))
            step = max(80, int(160 * s))
            need = max(int(120 * s), (need + step - 1) // step * step)
        # 设置模式不收紧：面板里必须画「整条」宽度，跟运行态的 full_w 一致，
        # 否则面板是 480 的窄框、运行时是 1230 的宽条，拖到最右的右缘对不上。
        if need and need != self.w and getattr(self, 'drag', None) is None and not self.config_mode:
            geo = self.win.geometry().split('+')
            cx = int(geo[1]) if len(geo) > 2 else int(self.cfg['x'])
            cy = int(geo[2]) if len(geo) > 2 else int(self.cfg['y'])
            _bx = int(self.cfg['x'])
            # 右对齐用「配置整条宽度」的右缘做锚点，别拿当前(已收紧)宽度递推，
            # 否则每次收紧都把右缘往左挪一截，看着就是文字突然左移
            # 收紧后的窗口位置按这一条自己的对齐方式算：
            # 右对齐贴整条右缘、左对齐贴整条左缘、居中放中间。
            # 以前写死「music 右对齐、其余居中」，选了左对齐的条每收紧一次就被往右推一截。
            if self.cfg.get('tight'):
                nx = _bx                       # 口径已统一：窗口左边就是配置左边
            else:
                _a = self.align_code()
                if _a == 'e':
                    nx = _bx + full - need
                elif _a == 'w':
                    nx = _bx
                else:
                    nx = _bx + (full - need) // 2
            _vx, _vy, _vw, _vh = screen_rect(self.cfg.get('x'), self.cfg.get('y'))
            nx = max(_vx, min(nx, _vx + _vw - need))
            self.w = need
            # 注意：不能把收紧后的 nx 写回 cfg['x']。
            # cfg 里存的是「整条（full_w）」的左边界，配置面板按 full_w 重排；
            # 一旦把收紧后的 x 存进去，下次进面板就用 full_w 放在这个偏右的位置，
            # 面板→退出→面板 反复按，条会一次次往右漂。
            self.win.geometry('%dx%d+%d+%d' % (self.w, self.h, nx, cy))
            self.win.update_idletasks()

        top = 0
        y = top
        for i, ((px, kind, text, _w, _ls, _nl, _chunks), g) in enumerate(zip(sizes, gaps)):
            if i >= len(self.labels):
                break
            lb = self.labels[i]
            # 行尾是全角标点时，那个标点占满一格、墨迹只占左半格，
            # 墨迹重心会往左偏半个字宽——盒子整体往右挪半格把它补回来
            _tx = (text or '').rstrip()
            # 左对齐的条没有「标点墨迹偏左」问题，补偿反而会把整行顶出半格
            # 墨迹偏左补偿只给右对齐的歌词：居中条（电台/路人/警情）整行右移半格，
            # 上面的标签行没有标点、不补偿，两句一换就看着「电台」跟字幕错开半格。
            _pull = (int(px * 0.5)
                     if (self.align_code() == 'e' and _tx and _tx[-1] in '。，、！？；：'
                         and any('\u4e00' <= ch <= '\u9fff' for ch in _tx))
                     else 0)
            lb.place(x=_pull, y=y, width=self.w - _pull, height=g)
            sh = self.shadows[i] if i < len(getattr(self, 'shadows', [])) else None
            if sh is not None:
                off = max(1, int(px * 0.055))
                sh.configure(text=text, justify='center',
                             wraplength=(room if _w else 0),
                             font=(fam, -px, 'bold' if _kbase(kind) == 'c' else 'normal'))
                for _dx, _dy in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    sh.place(x=off + _pull + _dx, y=y + off + _dy,
                             width=self.w - _pull, height=g)
            y += g
        if not self.config_mode:
            geo = self.win.geometry().split('+')
            _x = int(geo[1]) if len(geo) > 2 else int(self.cfg['x'])
            _y = int(geo[2]) if len(geo) > 2 else int(self.cfg['y'])
            self.push_overlay(sizes, gaps, _x, _y)
            try:
                self.win.withdraw()
            except tk.TclError:
                pass
        else:
            try:
                self.win.lift()
                self.win.update_idletasks()
            except tk.TclError:
                pass

    # ---- 运行态：整屏分层窗口绘制
    def align_code(self):
        """这一条的对齐：w 左 / c 中 / e 右（配置里写的，缺省按老样子）。"""
        a = str(self.cfg.get('align') or '').strip()
        if a in ('w', 'c', 'e'):
            return a
        # 兼容旧配置里可能写的中文/英文长词
        return {'left': 'w', 'center': 'c', 'right': 'e'}.get(a,
               'e' if self.key == 'music' else 'c')

    def push_overlay(self, sizes, gaps, x, y):
        if OVERLAY is None:
            return
        if not in_game():
            self._shown = False
            return
        # 折行要用到的可用宽度（和 apply() 里一致）
        _s = self.s()
        full = max(200, getattr(self, 'full_w', self.w))
        # 折行宽度：给足屏幕宽度，长地名不折、不截；整条本身的宽度只用来定位置
        _vx0, _vy0, _sw0, _vh0 = vrect()
        room = max(160, _sw0 - int(96 * _s))
        items = []
        ly = 0
        for _bi, ((px, kind, text, _wrap, _ls, _nl, _chunks0), g) in enumerate(zip(sizes, gaps)):
            if (text or '').strip():
                _ic = (getattr(self, 'line_icons', None) or {}).get(_bi, '')
                # 行尾是全角标点时，那个标点占一格、墨迹只占左半格，
                # 居中会把整行的视觉重心往左拉——往右补四分之一字宽
                _tx = (text or '').rstrip()
                _dx = int(px * 0.25) if (self.align_code() != 'w' and _tx and _tx[-1] in '。，、！？；：'
                                         and any('\u4e00' <= ch <= '\u9fff' for ch in _tx)) else 0
                _kfg = _kind_parts(kind)[1]
                _rgb = _hex_rgb(_kfg or (self.cfg.get('color') if _kbase(kind) == 'c' else None),
                                KIND_FG.get(_kbase(kind), '#cfd8e3'))
                _align = {'w': 'w', 'c': 'center', 'e': 'e'}[self.align_code()]
                _chunks = _chunks0 or [text]
                _lh = int(px * (1.24 if _kbase(kind) in ('t', 'c') else 1.30))
                _oy = ly
                for _ci, _ch in enumerate(_chunks):
                    items.append({
                        'text': _ch, 'px': px, 'lineH': _lh,
                        'y': _oy + _ci * _lh,
                        'dx': _dx if _ci == len(_chunks) - 1 else 0,
                        'bold': _kbase(kind) == 'c', 'align': _align, 'rgb': _rgb,
                        'icons': (list(_ic) if _ci == 0 else []) if _ic else [],
                    })
            ly += g
        # 底板按字宽收紧，右边/中心对齐不变
        pad = 16
        need = 0
        for it in items:
            # \ufffc 是图标占位符，不是字：不剔掉会被量成一个巨大的方块，
            # 面板宽度能算到 2700px，整块被撑到屏幕外（22:14 日志里的 2701x346）
            _n = OVERLAY.text_width((it['text'] or '').replace('\ufffc', ''),
                                    it['px'], it['bold'])
            _ics = it.get('icons') or []
            if _ics:
                # 图标宽度要与 _overlay.render 里的算法一致，否则要么盖字要么多留白
                _isz = max(8, int(round(it['px'] * 1.15)))
                _n += len(_ics) * (_isz + max(2, int(round(it['px'] * 0.26))))
            need = max(need, _n)
        need = int(need) + pad * 2
        _vx, _vy, sw, _vh = screen_rect(self.cfg.get('x'), self.cfg.get('y'))
        _a = self.align_code()
        _ox = int(self.cfg.get('x', x))
        # 设计宽：居中 / 左对齐一律以它为基准。句子再长也不能把整条往右拖
        _full0 = full
        # 只有右对齐要放宽右边界，否则 bx 会算成负数被夹到左边
        full = max(full, need)
        if _a == 'e':
            # 右缘固定在配置整条的右边界（= cfg x + full），与窗口是否收紧无关
            bx = min(_ox + full, sw) - need
        elif _a == 'w':
            bx = _ox
        else:
            # 居中：中心钉死在「设计整条」的中点，与这一句多长无关
            bx = _ox + _full0 // 2 - need // 2
        bx = max(_vx, min(bx, max(_vx, _vx + sw - need)))
        # cfg['x'] 永远是「整条设计宽度的左边界」；这里只算画在哪，不回写。
        # 高度按实际画了多少行算：折行不会再把最后一句挤掉
        _bottom = 0
        for it in items:
            _bottom = max(_bottom, int(it['y']) + int(it['lineH']))
        rect_h = int(max(self.h, _bottom))
        self._ov_item = {'key': self.key, 'rect': (bx, int(y), need, rect_h),
                         'plate': (12, 18, 28, 0), 'lines': items}
        OVERLAY.render_all(self.parent_items())

    def parent_items(self):
        items = [b._ov_item for b in BARS.values()
                 if getattr(b, '_ov_item', None) and b.cfg.get('on', True)]
        return _resolve_overlap(items)

    def _ov_hide(self):
        self._shown = False
        if getattr(self, '_ov_item', None):
            self._ov_item = dict(self._ov_item, lines=[])
        if OVERLAY is not None:
            OVERLAY.render_all(self.parent_items())

    def _ov_top(self):
        if OVERLAY is not None:
            ctypes.windll.user32.SetWindowPos(OVERLAY.hwnd, -1, 0, 0, 0, 0,
                                              0x0001 | 0x0002 | 0x0010)

    # ---- 内容
    def set_lines(self, lines, hold=None, sticky=False, icons=None):
        if self.config_mode and not sticky:
            return                      # 配置模式只显示示例，不让真实字幕改写
        lines = list(lines)[:len(self.labels)]
        while len(lines) < len(self.labels):
            lines.append(('', 'e'))
        if not any((t or '').strip() for t, _ in lines) and time.monotonic() < self.until:
            return                      # 还有显示时间，忽略空帧，避免一句话中间闪一下
        if lines == self.lines:
            if sticky:
                self.until = 0.0
            elif hold:
                self.until = max(self.until, hold)
            elif any((t or '').strip() for t, _ in lines):
                # 服务端仍在重复这一句 = 还没说完，续上显示时间，不要到点消失
                self.until = max(self.until, time.monotonic() + 1.4)
            return
        self.lines = lines
        self.line_icons = dict(icons or {})   # 普通字幕不传 icons，残留图标一律清掉
        log('set', self.key, '|'.join('%s%s' % ('>' if hl else ' ', (t or '')[:28])
                                      for t, hl in lines))
        self.apply()
        _txt = max((t or '').strip() for t, _ in lines)
        _need = conf['hold'] + min(8.0, len(_txt) * 0.16)
        if sticky:
            self.until = 0.0
        else:
            self.until = hold if hold else max(self.until, time.monotonic() + _need)
        log('until', self.key, 'hold_in=%s' % (('%.1f' % (hold - time.monotonic())) if hold else 'None'),
            'until_in=%.2f' % (self.until - time.monotonic()), 'hold_conf=%s' % conf.get('hold'))
        # 显示交给 tick()：只有游戏在前台才 deiconify。
        # 这里原来无条件 deiconify，后台每来一句就会在桌面上闪 120ms。

    def hide(self):
        """立刻收掉（不走 until 到期那套），用于"信息本身失效"的场合。"""
        self.until = 0.0
        self._dying = 0.0
        self.lines = [('', 'e')] * len(self.labels)
        self.line_icons = {}
        self.apply()
        self.win.withdraw()
        self._shown = False

    def tick(self):
        if self.config_mode:
            # 编辑面板被关掉（Esc / 完成 / 直接 destroy）之后 config_mode 没复位时，
            # 这里每 120ms 对着已销毁的 .!toplevelN 调 deiconify -> TclError 刷屏
            try:
                if not self.win.winfo_exists():
                    raise tk.TclError('gone')
                self.win.deiconify()
                self.win.attributes('-topmost', True)
            except tk.TclError:
                self.config_mode = False
                self._shown = False
            return
        if not conf['visible'] or not self.cfg.get('on', True):
            _v = (bool(conf['visible']), bool(self.cfg.get('on', True)))
            if getattr(self, '_vis_at', None) != _v:
                self._vis_at = _v
                log('hide', self.key, 'visible=%s on=%s' % _v)
            self._ov_hide()
            return
        self._vis_at = None
        if not in_game():
            if not getattr(self, '_nogame_at', 0.0):
                self._nogame_at = time.monotonic()
                log('hide', self.key, 'not in game', front_exe() or '-',
                    repr(front_title()[:48]))
            self._ov_hide()
            return
        self._nogame_at = 0.0
        if not any((t or '').strip() for t, _ in self.lines):
            if getattr(self, '_shown', False):
                log('hide', self.key, 'no text', round(self.until - time.monotonic(), 1))
            self._ov_hide()
            return
        if self.until and time.monotonic() >= self.until:
            if not getattr(self, '_dying', 0.0):
                self._dying = time.monotonic() + 0.35
                self.until = self._dying
                return
            self._dying = 0.0
            log('hide', self.key, 'expired', 'until_in=%.2f' % (self.until - time.monotonic()))
            self.until = 0.0
            self.lines = [('', False)] * len(self.labels)
            self.apply()
            self._ov_hide()
            return
        if not getattr(self, '_shown', False):
            self.apply()
            self._shown = True
            self._lifted = time.monotonic()
            log('show', self.key, (self.lines[0][0] or '')[:24] if self.lines else '')
        elif time.monotonic() - getattr(self, '_lifted', 0.0) > 3.0:
            self._lifted = time.monotonic()
            self._ov_top()

    def bind_drag(self):
        for widget in [self.win, self.panel] + self.labels:
            widget.bind('<ButtonPress-1>', self.on_press)
            widget.bind('<B1-Motion>', self.on_move)
            widget.bind('<ButtonRelease-1>', self.on_release)
            widget.bind('<MouseWheel>', self.on_wheel)

    def on_press(self, ev):
        self.drag = (ev.x_root, ev.y_root, self.win.winfo_x(), self.win.winfo_y())

    def on_move(self, ev):
        if not self.drag:
            return
        dx = ev.x_root - self.drag[0]
        dy = ev.y_root - self.drag[1]
        self.win.geometry('+%d+%d' % (self.drag[2] + dx, self.drag[3] + dy))

    def on_release(self, _ev):
        if not self.drag:
            return
        self.drag = None
        _s = self.s() * float(self.cfg['scale'])
        # 窗口比整条窄时，先把窗口左边还原成「整条左边」再存，
        # 否则下次进设置会被整条宽度重新夹一遍，看着就往左跳。
        _wx = int(self.win.winfo_x())
        _cx = _wx
        if self.full_w > self.w:
            _al = self.align_code()
            if _al == 'e':
                _cx = _wx - (self.full_w - self.w)
            elif _al == 'c':
                _cx = _wx - (self.full_w - self.w) // 2
        self.cfg['x'] = max(0, int(_cx))
        self.cfg['y'] = max(0, int(self.win.winfo_y()))
        try:
            _sw0 = max(1, int(self.root.winfo_screenwidth()))
            _sh0 = max(1, int(self.root.winfo_screenheight()))
            self.cfg['xr'] = self.cfg['x'] / float(_sw0)
            self.cfg['yr'] = self.cfg['y'] / float(_sh0)
            self.cfg['norm'] = 1
        except Exception:
            pass
        self.cfg['h'] = int(self.win.winfo_height())
        # 拖动只改位置：不把窗口宽度写回 cfg['w']。
        # 写回去会两头坏：存收紧后的宽度 → 越拖越窄；存整条设计宽度 → 和 x 的参照系
        # 不一致，右对齐/居中的条一松手就往左跳（警情面板最明显）。宽度只由滚轮改 scale 决定。
        self.cfg['placed'] = True
        try:
            bottom = self.win.winfo_y() + self.win.winfo_height()
            _vx, _vy, _vw, sh = screen_rect(self.cfg.get('x'), self.cfg.get('y'))
            self.cfg['anchor'] = 'bottom' if (_vy + sh) - bottom <= 64 else 'top'
        except tk.TclError:
            self.cfg['anchor'] = 'top'
        save_conf(conf)
        log('move', self.key, self.cfg['x'], self.cfg['y'], self.cfg.get('anchor'))

    def on_wheel(self, ev):
        step = 1.08 if ev.delta > 0 else 1 / 1.08
        self.cfg['scale'] = round(min(3.0, max(0.5, float(self.cfg['scale']) * step)), 3)
        self.layout(auto=False)
        save_conf(conf)
        log('zoom', self.key, self.cfg['scale'])

    def enter_config(self):
        if OVERLAY is not None:
            OVERLAY.clear()
            OVERLAY.hide()
        self.config_mode = True
        self.win.configure(bg=TRANSPARENT, highlightthickness=0)
        self.panel.configure(bg='#161d2b')   # 和行底色一致，底下不再多出一条深色带
        try:
            self.win.attributes('-transparentcolor', '')
        except tk.TclError:
            pass
        self.win.deiconify()
        self.win.attributes('-topmost', True)
        self._shown = True
        self.layout()
        self.bind_drag()
        self.show_sample()

    def show_sample(self):
        base = list(SAMPLE.get(self.key) or [('示例', 'c')])
        want = max(1, min(7, int(self.cfg['lines'])))
        while len(base) < want:
            base.append(('', False))
        self.set_lines(base[:want], sticky=True)

    def leave_config(self):
        self.config_mode = False
        self.panel.configure(bg=TRANSPARENT)
        for lb in self.labels:
            lb.configure(bg=TRANSPARENT)
        for sh in getattr(self, 'shadows', []):
            sh.configure(bg=TRANSPARENT)
        self.win.configure(bg=TRANSPARENT, highlightthickness=0)
        try:
            self.win.attributes('-transparentcolor', TRANSPARENT)
        except tk.TclError:
            pass
        for widget in [self.win, self.panel] + self.labels:
            for seq in ('<ButtonPress-1>', '<B1-Motion>', '<ButtonRelease-1>', '<MouseWheel>'):
                widget.unbind(seq)
        self.drag = None
        self.until = 0.0
        self.lines = [('', False)] * len(self.labels)
        self.apply()
        self.win.withdraw()
        self._shown = False            # 退出设置后交回 tick
        if OVERLAY is not None and BARS:
            OVERLAY.render_all([b._ov_item for b in BARS.values()
                                if getattr(b, '_ov_item', None)])
        self.layout(auto=False)
        log('leave config', self.key, self.win.winfo_ismapped())


# ---------------------------------------------------------------- 全屏配置遮罩

class ConfigScreen:
    """铺满屏幕的半透明遮罩，压住游戏，让三条字幕条浮在上面拖。"""

    HINT = ('拖动字幕条摆位置 · 滚轮等比缩放 · Ctrl+Alt+↑↓ 整体字号 · '
            'Esc 或 Ctrl+F1 完成')

    def __init__(self, app):
        self.app = app
        self.win = tk.Toplevel(app.root)
        self.win.overrideredirect(True)
        self.win.configure(bg='#05070c')
        sw, sh = app.root.winfo_screenwidth(), app.root.winfo_screenheight()
        self.win.geometry('%dx%d+0+0' % (sw, sh))
        self.win.update_idletasks()
        self.win.deiconify()
        try:
            self.win.attributes('-topmost', True)
            self.win.attributes('-alpha', 0.72)
        except tk.TclError:
            pass
        tk.Label(self.win, text='FishSub · 编辑布局', bg='#101a2a', fg='#ffffff',
                 font=(conf['font'], -28, 'bold'), padx=18, pady=8).place(x=50, y=40)
        tk.Label(self.win, text=self.HINT, bg='#101a2a', fg='#9fb0c6',
                 font=(conf['font'], -17), padx=14, pady=6).place(x=50, y=100)
        tk.Label(self.win, text='歌词 / 电台 / 路人 / 电台名 四条各管各的，位置和大小存进 config.json',
                 bg='#101a2a', fg='#7c8b9f',
                 font=(conf['font'], -14), padx=14, pady=5).place(x=50, y=146)
        self.win.bind('<Escape>', lambda _e: app.end_config())
        app.root.bind_all('<Escape>', lambda _e: app.end_config())
        try:
            self.win.focus_force()
        except tk.TclError:
            pass

    def close(self):
        try:
            self.win.destroy()
        except tk.TclError:
            pass


# ---------------------------------------------------------------- 设置面板
class Settings:
    def __init__(self, app):
        self.app = app
        self.win = None

    def show(self):
        if self.win is not None and self.win.winfo_exists():
            self.win.lift()
            self.win.focus_force()
            return
        app = self.app
        self.win = win = tk.Toplevel(app.root)
        win.title('FishSub 设置')
        win.attributes('-topmost', True)
        win.configure(bg='#1e1f22')
        win.geometry('720x430+120+120')

        def row(text, y):
            tk.Label(win, text=text, bg='#1e1f22', fg='#d8dee9',
                     font=(conf['font'], -17)).place(x=22, y=y)

        devices = app.devices or [('auto', '自动（选有声音的那路）', 0, 0)]
        self.dev_map = {(d[1] + '  ' + d[0]): d[0] for d in devices}
        self.dev_map['自动（选有声音的那路）'] = 'auto'
        self.dev_var = tk.StringVar(value=app.device_label)
        row('音频设备', 18)
        ttk.Combobox(win, textvariable=self.dev_var, values=list(self.dev_map),
                     state='readonly', width=32).place(x=150, y=16)

        row('停留（秒）', 62)
        self.hold_var = tk.DoubleVar(value=float(conf['hold']))
        tk.Scale(win, from_=0.8, to=8.0, resolution=0.2, orient='horizontal',
                 variable=self.hold_var, bg='#1e1f22', fg='#d8dee9',
                 highlightthickness=0, length=300, troughcolor='#2b2d31',
                 font=(conf['font'], -14)).place(x=150, y=54)

        row('基础字号', 118)
        self.size_var = tk.IntVar(value=int(conf['size']))
        tk.Scale(win, from_=14, to=72, orient='horizontal', variable=self.size_var,
                 bg='#1e1f22', fg='#d8dee9', highlightthickness=0, length=300,
                 troughcolor='#2b2d31', font=(conf['font'], -14)).place(x=150, y=110)

        row('显示哪几条', 176)
        self.on_vars = {}
        for i, key in enumerate(BAR_KEYS):
            var = tk.BooleanVar(value=bool(conf['bars'][key].get('on', True)))
            self.on_vars[key] = var
            tk.Checkbutton(win, text=BAR_TITLES[key], variable=var, bg='#1e1f22',
                           fg='#d8dee9', selectcolor='#2b2d31', activebackground='#1e1f22',
                           activeforeground='#ffffff', highlightthickness=0,
                           font=(conf['font'], -15)).place(x=140 + i * 88, y=174)

        row('每条大小', 222)
        self.scale_vars = {}
        for i, key in enumerate(BAR_KEYS):
            var = tk.DoubleVar(value=float(conf['bars'][key]['scale']))
            self.scale_vars[key] = var
            tk.Spinbox(win, from_=0.5, to=3.0, increment=0.1, width=4,
                       textvariable=var, font=(conf['font'], -14),
                       bg='#2b2d31', fg='#d8dee9', relief='flat',
                       buttonbackground='#2b2d31').place(x=140 + i * 92, y=220)
            tk.Label(win, text=BAR_TITLES[key], bg='#1e1f22', fg='#7f8a99',
                     font=(conf['font'], -12)).place(x=140 + i * 92, y=250)

        def apply():
            conf['device'] = self.dev_map.get(self.dev_var.get(), 'auto')
            conf['hold'] = round(float(self.hold_var.get()), 1)
            conf['size'] = int(self.size_var.get())
            for key in BAR_KEYS:
                conf['bars'][key]['on'] = bool(self.on_vars[key].get())
                try:
                    conf['bars'][key]['scale'] = round(float(self.scale_vars[key].get()), 3)
                except (tk.TclError, ValueError):
                    pass
            save_conf(conf)
            app.rebuild()

        tk.Button(win, text='编辑布局（Ctrl+F1）', command=app.begin_config, bg='#4c8bf5',
                  fg='white', relief='flat', font=(conf['font'], -16),
                  width=14, activebackground='#3a6fd0').place(x=150, y=286)
        tk.Button(win, text='保存并应用', command=apply, bg='#2b2d31', fg='#d8dee9',
                  relief='flat', font=(conf['font'], -15), width=12).place(x=290, y=286)
        tk.Button(win, text='关闭', command=win.destroy, bg='#2b2d31', fg='#d8dee9',
                  relief='flat', font=(conf['font'], -15), width=7).place(x=414, y=286)
        tk.Label(win, text='Ctrl+F2 启动器   Ctrl+F1 编辑布局   Ctrl+Alt+↑↓ 字号',
                 bg='#1e1f22', fg='#7f8a99',
                 font=(conf['font'], -13)).place(x=22, y=344)
        tk.Label(win, text='编辑布局：拖条移动 · 滚轮等比缩放 · Esc 结束（自动保存）',
                 bg='#1e1f22', fg='#6d7c90',
                 font=(conf['font'], -13)).place(x=22, y=372)
        win.protocol('WM_DELETE_WINDOW', win.destroy)


# ---------------------------------------------------------------- 主程序
class App:
    def __init__(self):
        try:
            os.remove(STOP_FLAG)
        except OSError:
            pass
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.report_callback_exception = self._on_tk_error
        self.root.title('FishSub')
        self.root.configure(bg='#1e1f22')
        self.engine = Engine()
        global OVERLAY
        try:
            import _overlay
            OVERLAY = _overlay.Overlay()
            OVERLAY.allow = in_game            # 只有游戏在前台才许画
        except Exception as e:
            log('overlay init failed', repr(e))
            OVERLAY = None
        self.bars = {key: Bar(self.root, key) for key in BAR_KEYS}
        BARS.clear()
        BARS.update(self.bars)
        self.settings = Settings(self)
        self.config_screen = None
        self.devices = probe_devices()
        self.device_label = self.label_for(conf['device'])
        self.started = time.monotonic()
        self._police_say = []
        self._police_en = ('', 0.0)
        self._last_audio = time.monotonic()      # 最近一次收到任何音频事件
        self._eng_state = ''                     # 引擎自报状态（SEARCHING / LOCKED …）
        self._eng_restart_at = 0.0               # 上次自动重启 worker 的时间
        self._police_keep = {}
        self._police_hud_sig = None
        self._hud_beat = 0.0
        self.engine.start(self.auto_device())
        for bar in self.bars.values():
            bar.win.bind('<Button-3>', lambda _e: self.menu())
        # 电台名不在启动时回填：上一局听的台跟现在无关，等真的认出台标/歌再显示
        threading.Thread(target=self._hotkeys, daemon=True).start()
        threading.Thread(target=self._watch_default_device, daemon=True).start()
        self.root.after(120, self.tick)
        self.root.after(1500, self.toast)

    def _on_tk_error(self, exc, val, tb):
        import traceback
        log('tk error', repr(exc), repr(val),
            ' | '.join(traceback.format_tb(tb)[-4:]))

    def auto_device(self):
        dev = conf['device']
        if str(dev).startswith('loopback:'):
            return dev
        # list_devices() 已把默认播放设备的回环排到第一位
        return self.devices[0][0] if self.devices else 'loopback:0'

    def label_for(self, device):
        for dev, name, _rate, _ch in self.devices:
            if dev == device:
                return name + '  ' + dev
        return '自动（选有声音的那一路）'

    def rebuild(self):
        self.device_label = self.label_for(conf['device'])
        for bar in self.bars.values():
            bar.layout(auto=False)
        self.engine.start(self.auto_device())

    def redetect(self):
        self.devices = probe_devices()
        log('redetect', len(self.devices))
        self.toast('已重新探测 %d 个回环设备' % len(self.devices))

    def toast(self, text=None):
        text = text or ('FishSub 已就位 · 设备 %s' % (self.engine.device or '探测中'))
        log('toast', text)
        self.bars['radio'].set_lines([('', False), (text, True)],
                                     time.monotonic() + 2.5)

    def menu(self):
        m = tk.Menu(self.root, tearoff=0)
        m.add_command(label='打开启动器', command=open_launcher)
        m.add_command(label='重新探测设备', command=self.redetect)
        m.add_separator()
        m.add_command(label='退出', command=self.quit)
        m.tk_popup(self.root.winfo_pointerx(), self.root.winfo_pointery())

    def toggle(self):
        return          # 全局显隐功能已删除，这里只留个空壳免得别处引用报错
        conf['visible'] = not bool(conf['visible'])
        save_conf(conf, ['visible'])
        on = bool(conf['visible'])
        log('toggle visible', on)
        now = time.monotonic()
        if on:
            # 重新显示时把还留着的字续上几秒，别让"打开也没反应"
            for bar in self.bars.values():
                if bar.lines and any((t or '').strip() for t, _ in bar.lines):
                    bar.until = max(bar.until or 0.0, now + 3.0)
        if getattr(self, '_police_status', None) and self.police_wanted():
            if on:
                self._hud_beat = now
                self.fresh_police_hud()
        for bar in self.bars.values():
            bar.tick()

    # ---- 全屏配置
    def begin_config(self):
        if self.config_screen is not None:
            self.end_config()
            return
        log('config begin')
        self.root.withdraw()
        self.config_screen = ConfigScreen(self)
        for bar in self.bars.values():
            try:
                bar.enter_config()
                bar.win.lift()
                log('config bar', bar.key,
                    'mapped=%s' % bool(bar.win.winfo_ismapped()),
                    bar.win.geometry())
            except Exception:
                import traceback
                log('config bar failed', bar.key,
                    ' | '.join(traceback.format_exc().splitlines()[-4:]))

    def end_config(self):
        if self.config_screen is None:
            return
        log('config end')
        self.config_screen.close()
        self.config_screen = None
        try:
            self.root.unbind_all('<Escape>')
        except tk.TclError:
            pass
        for bar in self.bars.values():
            bar.leave_config()
        save_conf(conf)
        try:                    # 焦点还给游戏，别让它落到置顶的启动器上
            self.root.after(150, focus_game)
        except tk.TclError:
            pass

    def quit(self):
        try:
            conf['visible'] = True
            save_conf(conf)
        finally:
            self.engine.stop()
            self.root.quit()

    # 热键
    def restart_self(self, why=''):
        """换声道用：开一个新的自己再退掉 —— 进程内重开回环流会崩，换进程最稳。"""
        log('restart self', why)
        env = dict(os.environ)
        env['FISHSUB_TAKEOVER'] = '1'
        try:
            subprocess.Popen([sys.executable, os.path.abspath(__file__)], cwd=HERE,
                             env=env, creationflags=0x08000000)
        except OSError as exc:
            log('restart failed', repr(exc))
            return
        try:
            self.engine.stop()
        except Exception:                               # noqa: BLE001
            pass
        os._exit(0)

    def _watch_default_device(self):
        """系统默认播放设备一换（插耳机、切 HDMI），自动重启自己跟上。

        只在 conf['device'] 是 auto 时动手：手动钉了某一路就说明用户不跟随。
        """
        last = ''
        try:
            last = default_render_id()
            log('default render', (last or 'n/a')[-24:])
        except Exception:                               # noqa: BLE001
            pass
        while True:
            time.sleep(2.0)
            cur = default_render_id()
            if not cur or cur == last:
                continue
            if not last:
                last = cur
                continue
            log('default device changed', last[-24:], '->', cur[-24:])
            last = cur
            if str(conf.get('device') or 'auto').strip() in ('', 'auto'):
                self.restart_self('default device changed')

    def _hotkeys(self):
        user32 = ctypes.windll.user32
        for name, vk in VK.items():
            if name == 'f2':
                continue        # F2 交给启动器自己注册：字幕没跑时也能开关启动器
            user32.RegisterHotKey(None, hash(name) & 0x7FFF,
                                  VK_MODS.get(name, MOD_CONTROL) | MOD_NOREPEAT, vk)
        log('hotkeys', sorted(VK))
        msg = ctypes.wintypes.MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) != 0:
            if msg.message == WM_HOTKEY:
                for name, vk in VK.items():
                    if (hash(name) & 0x7FFF) == msg.wParam:
                        self.root.after(0, self.on_hotkey, name)
                        break
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))

    def on_hotkey(self, name):
        if name == 'f2':
            open_launcher()          # 没有就拉起来；已经有了就在「显示 / 收进托盘」之间切
        elif name == 'f1':
            self.begin_config()
        elif name in ('up', 'down'):
            conf['size'] = max(14, min(72, int(conf['size']) + (2 if name == 'up' else -2)))
            save_conf(conf, ['size'])
            for bar in self.bars.values():
                bar.layout(auto=False)
        elif name in ('left', 'right') and self.config_screen is None:
            self.toast('改位置请按 Ctrl+F1 进编辑布局')

    # 事件
    def music_lines(self, music):
        if not isinstance(music, dict):
            return None
        aid = music.get('audio_id') or ''
        if getattr(self, 'cue_audio', None) != aid:
            self.cue_audio = aid
            self.cue_cache = {}
        cache = self.cue_cache
        cues = music.get('cues') or []
        for cue in cues:
            idx = cue.get('index')
            zh = (cue.get('translation') or '').strip()
            src = (cue.get('original') or '').strip()
            if idx is not None and (zh or src):
                cache[idx] = (zh, src)

        def get(i):
            return cache.get(i) or ('', '')

        current = music.get('current_index')
        title = (music.get('title') or '').strip()
        # 只显示歌名：电台库给的 title 里常自带「歌名 · 歌手」，砍掉后半截
        if ' · ' in title:
            title = title.split(' · ')[0].strip()
        head = title
        if len(head) > 60:
            head = head[:60]
        if current is not None and current >= 0:
            zh, src = get(current)
            prev_zh, prev_src = get(current - 1)
            nxt_zh, nxt_src = get(current + 1)
            return [(head, 't'),
                    (prev_zh or prev_src, 'e'),
                    (zh or src, 'c'),
                    (src if zh else '', 'e'),
                    (nxt_zh or nxt_src, 'e')]
        return [(head, 't')] + [('', 'e')] * 4

    def caption_lines(self, ev):
        state = (ev.get('state') or '').upper()
        if state and state != 'LOCKED':
            return None
        text = (ev.get('translated_text') or ev.get('translation')
                or ev.get('source_text') or ev.get('source') or '').strip()
        if not text:
            return None
        src = (ev.get('source') or ev.get('source_text') or '').strip()
        en = src if (src and src != text) else ''
        chans = [c for c in (ev.get('channels') or []) if isinstance(c, dict)]
        chan = (chans[0].get('channel') if chans else '') or (ev.get('source_kind') or '')
        lbl = {'radio': '电台', 'npc': '路人', 'music': '歌词', 'police': '警情'}.get(chan, '')
        title = ''
        if chans:
            title = (chans[0].get('title') or '').strip()
        if title and len(title) > 30:
            title = ''
        head = lbl + (' · ' + title if title else '')
        return [(head, 't'), (text, 'c'), (en, 'e')]

    def caption_lines_of(self, item, ev):
        """单个通道自己的那条字幕（多通道同时说时不要互相串味）。"""
        state = (ev.get('state') or '').upper()
        if state and state != 'LOCKED':
            return None
        text = (item.get('translated_text') or item.get('translation')
                or item.get('source_text') or item.get('source') or '').strip()
        if not text:
            return None
        src = (item.get('source_text') or item.get('source') or '').strip()
        en = src if (src and src != text) else ''
        chan = (item.get('channel') or '').lower()
        lbl = {'radio': '电台', 'npc': '路人', 'music': '歌词'}.get(chan, '')
        title = (item.get('title') or '').strip()
        if title and len(title) > 30:
            title = ''
        head = lbl + (' · ' + title if title else '')
        return [(head, 't'), (text, 'c'), (en, 'e')]

    def route_caption(self, ev):
        """按通道分流：电台的进电台条、路人的进路人条，歌词交给音乐条。"""
        chans = [c for c in (ev.get('channels') or []) if isinstance(c, dict)]
        if not chans:
            lines = self.caption_lines(ev)
            if lines:
                bar = self.caption_bar(ev)
                if bar is not None:
                    bar.set_lines(lines, time.monotonic() + conf['hold'])
            return
        for item in chans:
            key = (item.get('channel') or '').lower()
            if key.startswith('police'):
                key = 'police'          # 引擎的通道名是 police_unified
            if key == 'music':
                # 记住此刻在放哪一首，供"台标认出 = 这首歌属于这个台"的学习用
                self._music_aid = (item.get('audio_id') or '').strip()
                self._music_ts = time.monotonic()
            if key in ('radio', 'music'):
                # 电台念白、电台里放歌，两条路都要能定出是哪个台
                self.update_station(item)
            if key == 'music':
                # 音乐条用歌词时间轴的四行样式（上一句/当前/原文/下一句），
                # 不吃单句 caption，否则插播时会顶掉歌词。
                continue
            if key == 'police':
                # 警情只留一块面板：播报原句挂在面板最后一行
                say = self.caption_lines_of(item, ev) or []
                text = police_zh((item.get('audio_id') or '').strip())
                if not text:
                    for t, _ in say:
                        t = (t or '').strip()
                        if t and not t.startswith('警情') and any('\u4e00' <= ch <= '\u9fff' for ch in t):
                            text = t
                            break
                _en0 = ''
                for _t, _k in (say or []):
                    if _kbase(_k) == 'e' and (_t or '').strip():
                        _en0 = _t.strip()
                        break
                # 字幕库查不到中文时 text 是空的，面板就会整行消失；用英文顶上
                if not text and _en0:
                    text = _en0
                if text:
                    _now = time.monotonic()
                    _en = _en0
                    _vl, _vfg = (police_voice(ev, item) or ('', ''))[:2]
                    if not _vl:
                        # 引擎只给了呼号、没给角色时，呼号藏在台词开头：「726 正赶往…」
                        _mc = re.match(r'^(\d{1,5})\s*[，,：:]?\s*', text)
                        if _mc:
                            _vl = '警员 ' + _mc.group(1)
                            _vfg = POLICE_ROLE_FG.get('officer', '')
                            text = text[_mc.end():].strip() or text
                        else:
                            # 库里那 4.4 万条 speaker 为空的台词，从内容认人：
                            # 「调度中心，我们他妈的增援在哪？」= 警员在喊调度；「各单位注意…」才是调度说的
                            if re.match(r'^调度(中心|台)?[，,：:]', text):
                                _vl = '警员'
                                _vfg = POLICE_ROLE_FG.get('officer', '')
                            elif re.match(r'^各(单位|小组|车组)', text):
                                _vl = '调度'
                                _vfg = POLICE_ROLE_FG.get('dispatcher', '')
                    # 警情密集时上一句会被直接顶掉，留两条：最新大字，前一条小字
                    _hist = [r for r in (getattr(self, '_police_say', None) or [])
                             if isinstance(r, tuple) and len(r) == 5]
                    # 同一句 5 秒内不再重播：引擎确认后下一帧还会命中同一句，
                    # 只去重「连续相同」挡不住中间插了别句的情况（日志里 1~2 秒重复过两次）
                    _lk = getattr(self, '_police_last', None)
                    if _lk is None:
                        _lk = self._police_last = {}
                    if _lk.get(text, -1e9) > _now - 5:
                        self.fresh_police_hud()
                        continue
                    _lk[text] = _now
                    if len(_lk) > 64:
                        self._police_last = {k: v for k, v in _lk.items() if v > _now - 60}
                    if _hist and _hist[0][0] == text:
                        _hist = _hist[1:]
                    self._police_say = [(text, _now, _en, _vl, _vfg)] + _hist[:1]
                    self._police_voice = (*police_voice(ev, item), _now)
                    self._police_en = (_en, _now)
                self.fresh_police_hud()
                continue
            bar = self.bars.get(key)
            if bar is None:
                continue
            lines = self.caption_lines_of(item, ev)
            if lines:
                bar.set_lines(lines, time.monotonic() + conf['hold'])

    def police_head(self):
        """警情条第一行：状态 + 在追的单位数，数据来自引擎的 police 事件。"""
        st = getattr(self, '_police_status', None) or {}
        style = ((st.get('wantedStyle') or {}).get('state') or '')
        phase = ((st.get('wantedPhase') or {}).get('state') or '')
        tag = POLICE_TAGS.get(style) or POLICE_TAGS.get(phase) or ''
        units = len(st.get('deployments') or [])
        head = '警情'
        if tag:
            head += ' · ' + tag
        major = st.get('majorEvent') or {}
        if isinstance(major, dict) and str(major.get('label') or '').strip():
            head += ' · ' + str(major['label']).strip()
        sus = st.get('suspects') or {}
        if isinstance(sus, dict) and '多名' in str(sus.get('label') or ''):
            head += ' · ' + str(sus['label']).strip()
        if units:
            head += ' · %d 个单位' % units
        return head

    def _police_reset(self, st, why='', keep_facts=False):
        """换新案子：状态、缓存、世代一起归零，只保留本次事件带来的字段。

        keep_facts=True 时保留外观/衣着/载具：引擎会把同一个嫌疑人拆成多条
        播报（先报「白人男性 · 30多岁 · 健壮」，后报「上装 蓝色 · 下装 …」），
        中途 subject 字符串变一下就当新案子清空，前半段就丢了。"""
        _keep = getattr(self, '_police_keep', None) or {}
        self._police_status = {}
        self._police_subj = ''
        self._police_place = ''
        self._police_keep = ({k: v for k, v in _keep.items()
                              if k in ('appearance', 'appearances', 'clothing',
                                       'mobility', 'threat')}
                             if keep_facts else {})
        self._police_report = ''
        try:
            self._police_clear_stage()
        except Exception:
            pass
        self._police_gen = int(getattr(self, '_police_gen', 0)) + 1
        try:
            self._case_stamp = float(((st or {}).get('lastReport') or {}).get('updatedAt') or 0)
        except Exception:
            self._case_stamp = 0.0
        self._police_units_at = time.monotonic()
        self._police_hud_sig = None
        log('police reset', why)

    def _police_clear_stage(self):
        """新案子开始时清掉上一场残留的单位阶段/搜索状态。"""
        for k in ('units', 'unitStates', 'phases', 'stage', 'search'):
            try:
                st = self._police_status
                if isinstance(st, dict):
                    st.pop(k, None)
            except Exception:
                pass

    def police_keep(self, st):
        """外观/衣着/载具这类事实留着，别被后面一条普通对话刷没了。"""
        keep = getattr(self, '_police_keep', None)
        if keep is None:
            keep = self._police_keep = {}
        now = time.monotonic()
        # 外观是"碎片式"播报：一次说年龄性别，一次说身高衣着。
        # 后到的碎片不能把前面的顶掉，按条目合并保留
        _ap = st.get('appearance')
        if isinstance(_ap, dict) and (_ap.get('description') or '').strip():
            _prev = (keep.get('appearance') or (None, 0))[0] or {}
            _segs = []
            for _src in ((_prev.get('description') or ''), (_ap.get('description') or '')):
                for _seg in _src.split(' · '):
                    _seg = _seg.strip()
                    if _seg and _seg not in _segs:
                        _segs.append(_seg)
            _merged = dict(_ap)
            _merged['description'] = ' · '.join(_segs)
            st = dict(st)
            st['appearance'] = _merged
        # 载具会「退化」：前面报过具体车型（警用车辆 / 深灰色轿车），
        # 后面一条只带 movementDetail 的播报会让引擎拼出「仍在移动 · 未知车辆」，
        # 新值直接把旧值顶掉，面板就从已知车型退化成未知。新的说不清就留旧的
        _mob = st.get('mobility')
        if isinstance(_mob, dict) and _mob:
            _nm = str(_mob.get('description') or '')
            _old = (keep.get('mobility') or (None, 0))[0]
            _om = str((_old or {}).get('description') or '') if isinstance(_old, dict) else ''
            if ('未知' in _nm or not _nm) and _om and '未知' not in _om:
                st = dict(st)
                st['mobility'] = dict(_old)
        # majorEvent 必须跟着留：警员阵亡/被击倒往往只播一次，下一条普通对话
        # 不带这个字段，不留就会被刷没，标题上的红字一闪就消失
        for k in ('appearance', 'appearances', 'clothing', 'mobility', 'location',
                  'suspects', 'threat', 'majorEvent'):
            if st.get(k):
                keep[k] = (st[k], now)
        merged = dict(st)
        for k, (val, ts) in list(keep.items()):
            if now - ts > 90.0:
                keep.pop(k, None)
                continue
            merged.setdefault(k, val)
            if not merged.get(k):
                merged[k] = val
        for k in [k for k, (v, ts) in keep.items() if now - ts > 90.0]:
            keep.pop(k, None)
        return merged

    def police_panel(self):
        """顶部警情面板四行：状态头 / 外观载具 / 单位阶段 / 位置与搜索。"""
        # 30 秒没有新情报 = 这场案子结束，状态清掉，等着下一场从零开始
        _st = getattr(self, '_police_status', None) or {}
        _age = time.monotonic() - (getattr(self, '_police_stamp', 0.0) or 0.0)
        if _st and getattr(self, '_police_stamp', 0.0) and _age > 30.0 and time.monotonic() - getattr(self, '_police_reset_at', 0.0) > 30.0:
            log('police reset idle %.0fs' % _age)
            self._police_reset_at = time.monotonic()
            self._police_reset(_st, 'idle')
        st = self.police_keep(getattr(self, '_police_status', None) or {})

        def clip(text, n=64):
            text = text or ''
            return text if len(text) <= n else text[:n - 1] + '…'

        _maj = st.get('majorEvent') if isinstance(st.get('majorEvent'), dict) else {}
        _hot = 'officer' in str(_maj.get('kind') or '')
        lines = []
        icons = []

        def _add(text, kind, icon=''):
            lines.append((text, kind))
            # icon 可以是单个名字，也可以是列表：一行里能挂多个（外观 + 载具）
            icons.append(list(icon) if isinstance(icon, (list, tuple)) else ([icon] if icon else []))

        _add(self.police_head(), 't|#ff6b6b' if _hot else 't', 'reported')
        items = []
        people = st.get('appearances')
        if not isinstance(people, list) or not people:
            one = st.get('appearance')
            people = [one] if isinstance(one, dict) else (one if isinstance(one, list) else [])
        for person in people[:2]:
            if not isinstance(person, dict):
                continue
            d = (person.get('description') or person.get('label') or '').strip()
            if d:
                items.append(d)
        for person in (st.get('clothing') or [])[:2]:
            if not isinstance(person, dict):
                continue
            for name, part in (person.get('parts') or {}).items():
                d = (part.get('description') or '').strip() if isinstance(part, dict) else str(part)
                if d:
                    items.append('%s %s' % (POLICE_PART_ZH.get(name, name), d))
        mob = st.get('mobility') or {}
        veh = (mob.get('description') or '').strip()
        if not veh:
            veh = ' '.join(x for x in (mob.get('colorKey'), mob.get('vehicleClass'), mob.get('model')) if x)
        if not veh and mob.get('reportedMode'):
            # 引擎把游泳/跳伞/空中移动归一到 foot 并保留原档，面板要显示原档
            veh = {'swimming': '游泳', 'parachute': '跳伞', 'airborne': '空中移动',
                   'train': '列车'}.get(mob['reportedMode'], mob['reportedMode'])
        if not veh and mob.get('mode') == 'foot':
            veh = '徒步'
        # 外观（人）和载具挤在同一行，用 U+FFFC 占位让行内排两个图标：
        # 人这块挂衣服，载具那块挂车/船/飞机/脚。拆成两行会更清楚，但行数一多整个条就散了。
        # 空项会把分隔符留在行尾（「· 圆领上衣 · |」），先滤掉
        items = [x for x in items if x]
        _human = ' · '.join(items)
        if veh:
            _line = ('\ufffc' + _human + ' · ' if _human else '') + '\ufffc载具 ' + veh
            _ilist = (['shirt'] if items else []) + [_mobility_icon(mob)]
        elif _human:
            _line = '\ufffc' + _human
            _ilist = ['shirt']
        else:
            _line = ''
            _ilist = []
        # 外观/身材/着装跟单位、位置同一档小字；只有下面那句"播报"是大字
        _add(clip(_line), 'e', _ilist)
        units = []
        uicons = []
        case_ts = float(getattr(self, '_case_stamp', 0) or 0)
        for dep in (st.get('deployments') or [])[:12]:
            if not isinstance(dep, dict):
                continue
            # 引擎的 updatedAt 只增不减：比本场开始时间还旧的部署，是上一场残留
            if case_ts and float(dep.get('updatedAt') or 0) < case_ts:
                continue
            u = dep.get('label') or POLICE_UNIT_ZH.get(dep.get('unit', ''), dep.get('unit', ''))
            raw = str(dep.get('stage', '') or '')
            stage = POLICE_STAGE_ZH.get(raw) or POLICE_STAGE_ZH.get(raw.replace('_', '')) or ''
            _utxt = ('%s %s' % (u, stage)).strip() if stage else str(u).strip()
            # 占位符和图标必须一一对应：认不出类型的单位不加占位，免得后面对齐错位
            _uic = _unit_icon(u)
            units.append(('\ufffc' if _uic else '') + _utxt)
            if _uic:
                uicons.append(_uic)
        # 不加「单位」前缀：图标已经说明这是单位，标题行也写了「N 个单位」
        _add(clip(' · '.join(units)), 'e', uicons)
        tail = []
        loc = st.get('location') or {}
        place = (loc.get('place') or '').strip() if isinstance(loc, dict) else ''
        if place:
            role = POLICE_LOC_ROLE_ZH.get(str(loc.get('role') or '').strip(), '')
            # 「路障点」这类地名本身就带着角色名，前缀再拼一遍会成「路障点 路障点」
            if role and role in place:
                tail.append(place)
            else:
                tail.append((role + ' ' + place) if role else ('最后位置 ' + place))
        vis = st.get('visual') or {}
        _mid_icons = []
        if isinstance(vis, dict) and str(vis.get('state') or '') in POLICE_VISUAL_ZH:
            _vs = str(vis['state'])  # 值一定在表里；下面还会再过滤一次空文字
            _vic = POLICE_VISUAL_ICON.get(_vs, '')
            _vtxt = POLICE_VISUAL_ZH.get(_vs) or _vs
            tail.append(('\ufffc' if _vic else '') + '视线 ' + _vtxt)
            _mid_icons.append(_vic)
        search = str((st.get('search') or {}).get('state') or '').strip()
        if search and (POLICE_SEARCH_ZH.get(search) or search).strip():
            _sic = POLICE_SEARCH_ICON.get(search, '')
            _stxt = POLICE_SEARCH_ZH.get(search) or search
            tail.append(('\ufffc' if _sic else '') + _stxt)
            _mid_icons.append(_sic)
        threat = str((st.get('threat') or {}).get('label') or '')
        # shots fired 时引擎常常不给 threat（面板那一行整个是空的），
        # 所以「空值」也要参与升级，否则开了枪还是什么都不显示。
        if threat in POLICE_THREAT_UPGRADE or not threat:
            _now = time.monotonic()
            _said = ''.join(r[0] for r in (getattr(self, '_police_say', None) or [])
                            if isinstance(r, tuple) and len(r) >= 5 and _now - r[1] <= 12.0)
            if any(w in _said for w in POLICE_FIRE_WORDS):
                threat = '确认持械'
        # 只剩一个 \ufffc 的项（文字为空）会在行尾留下「· ￼」，先清掉
        tail = [t for t in tail if t.replace('\ufffc', '').strip()]
        _tline = ' · '.join(tail)
        _ticons = []
        # 行首也要留占位符：否则后面的 \ufffc 会把行首图标的槽位吃掉
        if place:
            _tline = '\ufffc' + _tline
        # 行首那根针：兜底出来的「最后位置」用鞋印，事发地/目击点仍是定位针
        if place:
            # 专属角色给专属图标；引擎没给 role 时兜底是「最后位置」→ 鞋印
            _rkey = str(loc.get('role') or '').strip()
            _ticons.append(POLICE_LOC_ICON.get(_rkey)
                           or ('footprint' if (not role or role in ('最后位置', '最后目击', '记录目击'))
                               else 'pin'))
        _ticons.extend(x for x in _mid_icons if x)
        if threat:
            _g = POLICE_THREAT_ICON.get(threat, '')
            # 有枪图标就不再写「威胁」两个字：图标已经把意思说完了
            _tline = (_tline + ' · ' if _tline else '') + ('\ufffc' if _g else '威胁 ') + threat
            if _g:
                _ticons.append(_g)
        _add(clip(_tline), 'e', _ticons)
        # 标题行只挂「警情本身」的图标；视线/搜索的图标已经跟着文字走到位置行
        _mk = str(((st.get('majorEvent') or {}).get('kind') or ''))
        icons[0] = [{'officer_injured': 'casualty_injured',
                     'officer_down': 'casualty_down',
                     'officer_killed': 'casualty_killed'}.get(_mk, 'reported')]
        _nowp = time.monotonic()
        _hist = [r for r in (getattr(self, '_police_say', None) or [])
                 if isinstance(r, tuple) and len(r) == 5]
        for _i, (_t, _ts, _en, _vl, _vfg) in enumerate(_hist):
            if _i == 0:
                if _vl:
                    # 说话方只在播报本身还新鲜时跟：上一句的角色别贴到新一句上
                    _add(clip(_vl + '｜' + _t, 140), 'c|' + _vfg if _vfg else 'c',
                         [_spk] if (_spk := (POLICE_SPK_ICON.get(_vl)
                                             or ('spk_officer' if _vl.startswith('警员 ') else ''))) else '')
                else:
                    _add(clip(_t, 140), 'c', '')
                if _en:
                    _add(clip(_en, 140), 'e', '')
            # 上一条不显示：面板只留当前这一句
        _pairs = [(l, i) for l, i in zip(lines, icons) if (l[0] or '').strip()]
        if not _pairs:
            _pairs = [((self.police_head(), 't'), 'reported')]
        self._police_panel_icons = [i for _l, i in _pairs]
        return [l for l, _i in _pairs]

    def police_wanted(self, st=None):
        """只要引擎还在报这起案子就返回 True，面板要一直挂着。

        引擎给的 wantedStyle.state 共有 reported / responding / pursuit /
        visual_lost / heat_known / heat_unknown / heat / inactive 八种
        （见 app/gamesub/police_ui_metadata.py 的 _STATE 与 police_metadata
        的 _refresh_action）。reported（刚接到报案）与 responding（警力在
        赶来、还没看见你）是整条时间线里最长的一段，以前没放进这个元组，
        结果只有真被目视的那一刻面板才亮一下。
        """
        st = self._police_status if st is None else st
        st = st or {}
        state = ((st.get('wantedStyle') or {}).get('state')
                 or (st.get('wantedPhase') or {}).get('state') or '')
        return state in ('reported', 'responding', 'heat', 'heat_known',
                         'heat_unknown', 'pursuit', 'visual_lost')

    def clear_police_local(self, why=''):
        """引擎整轮清空（status=None / idle_timeout）：本地状态与面板一起清。"""
        log('police cleared', why or 'status=None')
        self._police_status = None
        self._police_stamp = 0.0
        self._police_ui_ts = 0.0
        self._police_keep = {}
        self._police_report = ''
        self._police_say = []
        self._police_en = ('', 0.0)
        self._police_panel_icons = []
        self._police_hud_sig = None
        _hud = self.bars.get('policehud')
        if _hud is not None:
            _hud.hide()

    def fresh_police_hud(self, force=False):
        """合并后的唯一警情面板：有状态就刷新；通缉期间每秒续命一次。"""
        hud = self.bars.get('policehud')
        if hud is None:
            return
        if not getattr(self, '_police_status', None):
            self._police_hud_sig = None
            hud.hide()
            return
        # 只按「状态本身」决定显不显示：通缉/追捕态一直挂着，
        # 没字的时候（警察不说话）就正常到期收起，不清状态——
        # 否则下一句警情会被当成新案子，旧信息就丢了
        lines = self.police_panel()
        _icons = list(getattr(self, '_police_panel_icons', None) or [])
        _icon_map = {i: n for i, n in enumerate(_icons[:len(lines)]) if n}
        now = time.monotonic()
        keep = 15.0          # 一条播报亮 15 秒（原 6 秒，一闪一闪）；不做常驻
        # 去重看「上次渲染的警情文本签名」，不能看 hud.lines：
        # 面板 15 秒到期时 hide() 会把 hud.lines 清空，下一条同内容的事件
        # 就会被当成新内容重新弹出来、还把 120 秒计时重置。
        _sig = (tuple((str(t), str(k)) for t, k in lines),
                tuple(sorted(_icon_map.items())))
        same = (getattr(self, '_police_hud_sig', None) == _sig)
        if not same:
            self._police_hud_sig = _sig
            hud.set_lines(lines, now + keep, False, _icon_map)
            self._police_ui_ts = now          # 面板一变就算新推送，重新计时 120 秒
            self._police_stamp = now
        else:
            # 内容没变：只续显示，不续"情报时间"。
            # 照上游 Veyra 的做法——整卡 30 秒没有新情报就退场，
            # 退场只收起显示，不动后端状态。
            left = 120.0 - (now - float(getattr(self, '_police_ui_ts', now)))
            if left <= 0:
                hud.hide()
                return
            # 内容没变：活到「最后一次情报 + 60 秒」
            hud.until = now + min(keep, left)

    def update_station(self, item):
        """电台名单独一条。念白/台标走电台库 audio_id，是第一手证据；
        放歌时用歌的 title_key 反查电台——匹配不上就直接写"歌曲未匹配电台"，不猜。
        识别库会把附近所有电台素材都认出来，所以任何改名都要"连续两次一致"才提交，
        否则台名会被广告、别人的台标带着乱窜。"""
        aid = (item.get('audio_id') or '').strip()
        chan = (item.get('channel') or '').lower()
        bar = self.bars.get('station')
        if bar is None:
            return
        now = time.monotonic()
        cur = (bar.lines[0][0] if bar.lines else '').strip()
        name = station_map().get(aid, '')
        how = 'radio' if name else ''
        if how and _RADIO_KIND.get(aid) == 'advert':
            # 广告是各台共享的素材，挂哪个台名都会窜——直接写"广告"
            name, how = ADVERT_TEXT, 'advert'
        if not name and chan == 'music':
            mkey = music_key_map().get(aid, '')
            name = song_station_map().get(mkey, '') if mkey else ''
            how = 'song' if name else ''
            if not name:
                if aid not in _STATION_MISSED and len(_STATION_MISSED) < 800:
                    _STATION_MISSED.add(aid)
                    log('station miss', aid, chan)
                name, how = STATION_UNKNOWN, 'unknown'
        if not name:
            if chan == 'radio' and cur:
                # 电台在说话，说明还在这个台上：认不出具体是哪条素材时也别让台名到期
                bar.set_lines(bar.lines, now + STATION_HOLD)
            return
        if how != 'advert':
            name = station_zh(name)
        if name == cur:                      # 同名只续期
            bar.set_lines(bar.lines, now + STATION_HOLD)
            return
        n = getattr(self, '_st_n', 0) + 1 if name == getattr(self, '_st_key', '') else 1
        self._st_key, self._st_n = name, n
        if n < 2:                            # 一次不算，等下一次同样结果
            log('station pend', name, how, aid[:26])
            return
        self._st_n = 2                          # 已确认：同名再来直接续期，不再重新投票
        self._station_aid = aid
        self._station_src = how
        log('station', name, how, aid[:26], 'prev=' + (cur or '-'))
        conf['last_station'] = name
        save_conf(conf, ['last_station'])
        bar.set_lines([(name, 'e' if how == 'advert' else 'c')], now + STATION_HOLD)

    def caption_bar(self, ev):
        only_music = False
        for item in (ev.get('channels') or []):
            if isinstance(item, dict):
                key = (item.get('channel') or '').lower()
                if key == 'music':
                    only_music = True
                    continue
                if key in self.bars:
                    return self.bars[key]
        if only_music:
            return None
        kind = (ev.get('source_kind') or '').lower()
        if any(word in kind for word in ('npc', 'ped', 'street', 'conversation')):
            return self.bars['npc']
        return self.bars['radio']

    def _tick(self):
        if os.path.exists(STOP_FLAG) and (time.time() - os.path.getmtime(STOP_FLAG)) < 30:
            try:
                os.remove(STOP_FLAG)
            except OSError:
                pass
            log('exit', 'stop.flag')
            try:
                self.engine.stop()
            except Exception:
                pass
            self.root.quit()
            self.root.destroy()
            return
        try:
            while True:
                ev = self.engine.events.get_nowait()
                kind = ev.get('event') or 'caption'
                self._last_audio = time.monotonic()
                if kind == 'caption':
                    self._eng_state = str(ev.get('state') or '')
                if kind == 'music':
                    music = ev.get('music') or {}
                    if music.get('audio_id'):
                        self.update_station({'channel': 'music',
                                             'audio_id': music['audio_id']})
                if kind == 'music' and conf.get('music', True):
                    music = ev.get('music') or {}
                    if music.get('audio_id'):
                        # 歌名一出来就有 audio_id，电台名不必等到有人声
                        self.update_station({'channel': 'music',
                                             'audio_id': music['audio_id']})
                    _sig = ((music.get('title') or '')[:40],
                            music.get('current_index'),
                            len(music.get('cues') or []))
                    if _sig != getattr(self, '_music_sig', None):
                        self._music_sig = _sig
                        log('music', _sig[0], 'cur', _sig[1], 'cues', _sig[2])
                    self.music_until = time.monotonic() + 8.0
                    lines = self.music_lines(music)
                    # 只有「这一句真有词」才刷新。current_index=-1（句间空隙/间奏）时
                    # 上游只给邻句、当前句为空，set 上去等于把刚唱的那句抹掉 —— 就是闪。
                    # 空帧直接跳过，让 until(6s) 自然到期，下一句到了再整块替换。
                    if lines and any((t or '').strip()
                                     for t, k in lines if k != 't'):
                        self.last_lyric_at = time.monotonic()
                        self.bars['music'].set_lines(lines, time.monotonic() + 6.0)
                elif kind == 'police':
                    st = ev.get('status')
                    if not isinstance(st, dict):
                        # 上游 idle_timeout / reset：整轮状态已清空，本地跟着清，
                        # 不能留着旧 _police_status 把面板再画回来
                        self.clear_police_local(ev.get('reason') or '')
                        continue
                    # 上游 Veyra 的 30 秒规则：30 秒没有新情报 → 整卡重置（状态清空）；
                    # 有新情报（含警员台词）就一直滚，不重置。
                    _subj = ((st or {}).get('appearance') or {}).get('subjectId')
                    _place = ((st or {}).get('location') or {}).get('place')
                    if _subj:
                        self._police_subj = _subj
                    if _place:
                        self._police_place = _place
                    _prev = getattr(self, '_police_status', None) or {}
                    _merged = dict(_prev) if isinstance(_prev, dict) else {}
                    if isinstance(st, dict):
                        for _k, _v in st.items():
                            if _v not in (None, '', [], {}):
                                _merged[_k] = _v
                    _ct = float(getattr(self, '_case_stamp', 0) or 0)
                    if _ct:
                        # 引擎的状态是累积的（只有 clear 才清），上一场的字段会一直跟着。
                        # 每个字段都带 updatedAt：比本场开始还旧的就是残留，扔掉。
                        for _fk in list(_merged.keys()):
                            _fv = _merged.get(_fk)
                            if isinstance(_fv, dict) and 'updatedAt' in _fv:
                                try:
                                    if float(_fv.get('updatedAt') or 0) < _ct:
                                        _merged.pop(_fk, None)
                                except Exception:
                                    pass
                            elif isinstance(_fv, list) and _fv and isinstance(_fv[0], dict):
                                # 部署/单位这类是数组，每个条目自带 updatedAt。
                                # 引擎的状态跨案子不清，上一场撤走的单位会一直跟着，
                                # 所以比本场开始还旧的条目，逐条剔掉。
                                _kept = []
                                for _it in _fv:
                                    if 'updatedAt' in _it:
                                        try:
                                            if float(_it.get('updatedAt') or 0) < _ct:
                                                continue
                                        except Exception:
                                            pass
                                    _kept.append(_it)
                                if len(_kept) != len(_fv):
                                    _merged[_fk] = _kept
                    _stale = getattr(self, '_police_stale', None) or {}
                    if _stale and time.monotonic() - float(getattr(self, '_police_stale_at', 0.0) or 0.0) < 600.0:
                        for _sk, _sig in list(_stale.items()):
                            _sv = _merged.get(_sk)
                            if _sv is not None and _police_sig(_sv) == _sig:
                                _merged.pop(_sk, None)
                                log('police stale dropped', _sk)
                    self._police_status = _merged or None
                    self._police_stamp = time.monotonic()
                    # 死了 / 被逮捕 / 追捕解除：引擎没给"清空"事件时自己清，
                    # 否则面板会一直挂着上一场追捕的信息继续播报
                    _txt = ''
                    try:
                        _lr = (st or {}).get('lastReport') or {}
                        _txt = ' '.join(str(_lr.get(k) or '') for k in
                                        ('utterance_zh', 'utterance_en', 'translation'))
                    except Exception:
                        pass
                    _END_ZH = ('死亡', '已击毙', '被逮捕', '已逮捕', '拘捕', '解除',
                               '撤离', '追捕结束', '搜索结束', '失去目标', '已落网',
                               '嫌疑人已被控制', '解除警戒', '各单位可撤离')
                    # 英文也要认：GTA 的收尾播报基本是这几句
                    _END_EN = ('suspect down', 'suspect is down', 'suspect in custody',
                               'in custody', 'suspect apprehended', 'taken into custody',
                               'busted', 'lost sight', 'lost the suspect', 'called off',
                               'cancel the search', 'search cancelled', 'search canceled',
                               'all clear', 'you can clear', 'units can clear',
                               'code 4', 'resuming patrol', 'no longer in the area',
                               'suspect fled the area', 'we are clear')
                    _low = _txt.lower()
                    if any(w in _txt for w in _END_ZH) or any(w in _low for w in _END_EN):
                        self._police_status = None
                        self._police_stamp = 0.0
                        self._police_ui_ts = 0.0
                        self._police_hud_sig = None
                    try:
                        st2 = self._police_status or {}
                        lr = st2.get('lastReport') or {}
                        def _v(d, key):
                            v = (d or {}).get(key)
                            return (v or {}).get('state') if isinstance(v, dict) else v
                        brief = {
                            'phase': _v(st2.get('wantedPhase'), 'state'),
                            'style': _v(st2.get('wantedStyle'), 'state'),
                            'place': (st2.get('location') or {}).get('place'),
                            'subj': (st2.get('appearance') or {}).get('subjectId'),
                            'units': len(st2.get('units') or st2.get('unitStates') or []),
                            'depl': len(st2.get('deployments') or []),
                        }
                        log('police st', json.dumps(brief, ensure_ascii=False)[:260],
                            'cand', len(lr.get('candidate_asset_ids') or []),
                            'rule', (lr.get('rule_names') or [''])[0][:36],
                            'say', (lr.get('utterance_en') or '')[:60])
                    except Exception:
                        pass
                    self.fresh_police_hud(force=True)
                    if not self._police_status:
                        hud = self.bars.get('policehud')
                        if hud is not None:
                            hud.hide()
                elif kind == 'caption':
                    if time.monotonic() - getattr(self, 'last_diag', 0) > 20:
                        self.last_diag = time.monotonic()
                        log('diag state=%s conf=%s music=%s channels=%s'
                            % (ev.get('state'), ev.get('confidence'),
                               bool(ev.get('music')),
                               [c.get('channel') for c in (ev.get('channels') or [])
                                if isinstance(c, dict)]))
                    lines = None
                    music = ev.get('music')
                    if music and conf.get('music', True):
                        lines = self.music_lines(music)
                        if lines and any((t or '').strip()
                                         for t, k in lines if k != 't'):
                            self.bars['music'].set_lines(
                                lines, time.monotonic() + 6.0)
                            self.music_until = time.monotonic() + 8.0
                    if conf.get('caption', True):
                        self.route_caption(ev)
                elif kind == 'error':
                    log('engine error', str(ev)[:160])
                elif kind == 'ready':
                    log('engine ready', str(ev)[:140])
                else:
                    self.seen = getattr(self, 'seen', {})
                    if kind in ('credit', 'loopback'):
                        self.seen[kind] = self.seen.get(kind, 0) + 1
                        if self.seen[kind] in (1, 50, 300):
                            log('event', kind, self.seen[kind], str(ev)[:120])
                    elif self.seen.get(kind) != 'logged':
                        self.seen[kind] = 'logged'
                        log('event', kind, str(ev)[:200])
        except queue.Empty:
            pass
        if not self.engine.alive and time.monotonic() - self.started > 3:
            if time.monotonic() - getattr(self, 'last_restart', 0) > 15:
                self.last_restart = time.monotonic()
                log('restart engine')
                self.engine.start(self.auto_device())
        # 60 秒没有任何新情报 → 整场清掉（状态/缓存/台词/面板一起走）。
        try:
            _ui = float(getattr(self, '_police_ui_ts', 0.0) or 0.0)
            if _ui and getattr(self, '_police_status', None) and time.monotonic() - _ui > 120.0:
                log('police case expired', '%.1fs' % (time.monotonic() - _ui))
                # 先留一份快照再清：指纹要从「这一场的内容」取，
                # 清完再取就只剩空了
                _old_status = getattr(self, '_police_status', None) or {}
                self._police_stale = {}
                self._police_stale_at = time.monotonic()
                for _sk in ('appearance', 'appearances', 'threat', 'location', 'clothing', 'mobility',
                            'deployments', 'units', 'unitStates', 'phases', 'stage', 'search', 'suspects',
                            # majorEvent 是后加的：不清它，60 秒过后引擎再把旧状态带回来，
                            # 标题上「警员倒地/警员受伤」那行红字就再也下不去了
                            'majorEvent', 'visual'):
                    _sv = _old_status.get(_sk) if isinstance(_old_status, dict) else None
                    if _sv not in (None, '', [], {}):
                        self._police_stale[_sk] = _police_sig(_sv)
                self._police_status = None
                self._police_say = []
                self._police_en = ('', 0.0)
                self._police_keep = {}
                self._police_report = ''
                self._police_ui_ts = 0.0
                self._police_hud_sig = None
                _hud = self.bars.get('policehud')
                if _hud is not None:
                    _hud.hide()
        except Exception as exc:
            log('police expire failed', repr(exc))
        # 这里原来每 2 秒给面板续命一次（为了治追捕期间的短暂断档），
        # 副作用是面板会一直挂在屏幕上、60 秒无新情报那条也走不到；
        # 按用户要求去掉，回到「只有新播报才刷新」的老行为。
        for bar in self.bars.values():
            bar.tick()

    def reload_conf_if_changed(self):
        """启动器改了 config.json 就热重载：位置/字号/开关立刻生效，不用重启。"""
        global conf
        try:
            m = os.path.getmtime(CONF_PATH)
        except OSError:
            return
        if getattr(self, '_conf_mtime', None) is None:
            self._conf_mtime = m
            return
        if abs(m - self._conf_mtime) < 0.001:
            return
        self._conf_mtime = m
        if abs(m - _CONF_WRITTEN[0]) < 0.02:
            # 是咱们自己刚写的（电台名、显隐这类），别为了它重排所有条：
            # 重排会清掉正在显示的字，屏幕上就是一下黑一下亮。
            # 但启动器可能就在同一毫秒附近也写了颜色，这种要放行。
            try:
                with open(CONF_PATH, encoding='utf-8') as fh:
                    disk = json.load(fh)
                dbars = disk.get('bars') or {}
                for bk, bv in (conf.get('bars') or {}).items():
                    dv = dbars.get(bk) or {}
                    if (dv.get('color') or '') != (bv.get('color') or ''):
                        return_reload = True
                        break
                else:
                    return
            except (OSError, ValueError):
                return
        conf = load_conf()
        log('conf reload')
        for key, bar in self.bars.items():
            keep = list(bar.lines)
            bar.cfg = conf['bars'].get(key, bar.cfg)
            bar.layout(auto=False)
            if any((t or '').strip() for t, _ in keep):
                bar.lines = keep[:len(bar.labels)]
                bar.apply()

    def _watch_engine(self):
        """抓不到声音时自己重开 worker。

        判据：游戏在前台、引擎停在 SEARCHING/空状态、超过 STALL 秒没有任何音频事件。
        只在真的没声音时动手，DJ 说话的间隙不会误触发；每 COOL 秒最多重开一次。
        """
        now = time.monotonic()
        if not in_game():
            self._last_audio = now          # 不在游戏里就不算卡住
            return
        no_res = float(getattr(self.engine, '_no_res_at', 0.0) or 0.0)
        if no_res and now - no_res < 600:
            # 资源包没下：重启也起不来，10 分钟内别再 spawn
            return
        st = (self._eng_state or '').upper()
        if st and st not in ('SEARCHING', ''):
            return
        level = float(getattr(self.engine, 'level', 0.0) or 0.0)
        if level >= 0.01:
            # 有声音却没识别：1.5 秒就重开，5 秒防抖
            STALL, COOL = 1.5, 5.0
        else:
            # 一点声音都没有（过场/暂停/设备被切走）：4 秒重开，8 秒防抖
            STALL, COOL = 4.0, 8.0
        if now - self._last_audio < STALL:
            return
        if now - self._eng_restart_at < COOL:
            return
        self._eng_restart_at = now
        self._last_audio = now
        log('engine restart stuck', 'state=%s' % (self._eng_state or '-'),
            'idle=%.1fs' % STALL, 'level=%.3f' % level)
        try:
            self.engine.start(conf.get('device') or 'auto')
        except Exception as exc:
            log('engine restart failed', repr(exc))

    def tick(self):
        try:
            self.reload_conf_if_changed()
        except Exception as exc:
            log('conf reload failed', repr(exc))
        try:
            self._watch_engine()
        except Exception as exc:
            log('engine watch failed', repr(exc))
        try:
            self._tick()
        except Exception as exc:
            import traceback
            log('tick error', repr(exc))
            log('tb', ' | '.join(traceback.format_exc().strip().splitlines()[-3:]))
        finally:
            self.root.after(120, self.tick)

    def run(self):
        self.root.mainloop()


def main():
    # 进程级崩溃（0xC0000005 这种）不打 traceback，必须开 faulthandler 才抓得到栈。
    try:
        import faulthandler as _fh
        _fp = open(os.path.join(HERE, 'crash.log'), 'a', buffering=1)
        _fh.enable(_fp, all_threads=True)
    except Exception:
        pass
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)
    except (AttributeError, OSError):
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass
    kernel32 = ctypes.windll.kernel32
    # 声明参数类型：不声明时 ctypes 可能把 str 按 ANSI 传，
    # CreateMutexW 会把名字当乱码，启动器 OpenExisting 就打不开。
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
    takeover = os.environ.get('FISHSUB_TAKEOVER') == '1'
    if kernel32.CreateMutexW(None, False, 'FishSub_SingleInstance'):
        if kernel32.GetLastError() == 183:  # ERROR_ALREADY_EXISTS
            if not takeover:
                return
            time.sleep(2.0)                 # 换声道重启：等旧的退场再接管
    app = App()
    if '--settings' in sys.argv:
        app.root.after(900, app.settings.show)
    app.run()


if __name__ == '__main__':
    main()
