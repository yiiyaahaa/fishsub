# -*- coding: utf-8 -*-
"""启动器用的小工具：读写 config.json 里那几项会动的设置。

用法：
    python _conf.py dump            -> 输出 key=value 若干行（给 C# 启动器读）
    python _conf.py set k=v k=v ... -> 写回 config.json（utf-8）

支持的键：
    hold            停留秒数（float）
    size            基础字号（int）
    on_music / on_radio / on_npc / on_station / on_policehud   0/1
    color_music / color_radio / ...    #rrggbb（空串=恢复默认白）
    auto_follow     0/1
    device          auto / loopback:N   （dump 里给原值；devices 子命令列清单）
    gta             GTA 启动程序的完整路径（exe / bat / cmd / lnk，空串=未设置）
    scale_music / scale_radio / scale_npc / scale_station / scale_policehud   float
"""
import io
import json
import os
import sys

try:
    sys.stdout.reconfigure(encoding='utf-8')     # C# 端按 UTF-8 读，别让控制台代码页改成 GBK
except Exception:
    pass

HERE = os.path.dirname(os.path.abspath(__file__))
CONF = os.path.join(HERE, 'config.json')

BARS = ('music', 'radio', 'npc', 'station', 'policehud')


def load():
    with io.open(CONF, encoding='utf-8') as fh:
        return json.load(fh)


def save(c):
    with io.open(CONF, 'w', encoding='utf-8') as fh:
        json.dump(c, fh, ensure_ascii=False, indent=1)


def dump():
    c = load()
    out = ['hold=%s' % c.get('hold', 3.4),
           'size=%s' % c.get('size', 26),
           'device=%s' % (c.get('device') or 'auto'),
           'gta=%s' % (c.get('gta') or ''),
           'game_only=%d' % (1 if c.get('game_only', True) else 0)]
    for k in BARS:
        b = c.get('bars', {}).get(k, {})
        out.append('on_%s=%d' % (k, 1 if b.get('on', True) else 0))
        out.append('scale_%s=%s' % (k, b.get('scale', 1.0)))
        out.append('align_%s=%s' % (k, b.get('align') or ('e' if k == 'music' else 'c')))
    sys.stdout.write('\n'.join(out) + '\n')


def list_devices():
    """给启动器的下拉框：第一行 auto，其余每台回环一行（raw \t 名字）。"""
    rows = [('auto', '自动（跟着系统默认）')]
    try:
        import pyaudiowpatch as pya
        pya_ = pya.PyAudio()
        try:
            dflt = ''
            try:
                dflt = 'loopback:%d' % pya_.get_default_wasapi_loopback()['index']
            except Exception:
                pass
            for d in pya_.get_loopback_device_info_generator():
                raw = 'loopback:%d' % d['index']
                name = ' '.join(str(d.get('name') or '').split())
                rows.append((raw, name + ('  （默认）' if raw == dflt else '')))
        finally:
            pya_.terminate()
    except Exception as exc:
        sys.stderr.write('device enum failed: %r\n' % (exc,))
    for raw, name in rows:
        sys.stdout.write('%s\t%s\n' % (raw, name))


def apply_pairs(pairs):
    c = load()
    bars = c.setdefault('bars', {})
    for item in pairs:
        if '=' not in item:
            continue
        k, v = item.split('=', 1)
        k = k.strip()
        try:
            if k == 'hold':
                c['hold'] = round(float(v), 2)
            elif k == 'size':
                c['size'] = max(8, min(80, int(float(v))))
            elif k.startswith('on_'):
                name = k[3:]
                if name in bars:
                    bars[name]['on'] = v.strip() not in ('0', 'false', 'False')
            elif k.startswith('scale_'):
                name = k[6:]
                if name in bars:
                    bars[name]['scale'] = round(float(v), 3)
            elif k.startswith('color_'):
                name = k[6:]
                if name in bars:
                    vv = v.strip()
                    if vv == '' or (len(vv) == 7 and vv[0] == '#'):
                        bars[name]['color'] = vv
            elif k.startswith('align_'):
                name = k[6:]
                if name in bars:
                    vv = v.strip()
                    if vv in ('w', 'c', 'e'):
                        bars[name]['align'] = vv
            elif k == 'device':
                vv = v.strip()
                if vv == '' or vv == 'auto' or vv.startswith('loopback:'):
                    c['device'] = vv or 'auto'
            elif k == 'gta':
                c['gta'] = v.strip()
            elif k == 'auto_follow':
                c['auto_follow'] = v.strip() not in ('0', 'false', 'False')
            elif k == 'game_only':
                c['game_only'] = v.strip() not in ('0', 'false', 'False')
        except ValueError:
            pass
    save(c)


if __name__ == '__main__':
    if len(sys.argv) < 2:
        dump()
    elif sys.argv[1] == 'dump':
        dump()
    elif sys.argv[1] == 'devices':
        list_devices()
    elif sys.argv[1] == 'set':
        apply_pairs(sys.argv[2:])
        sys.stdout.write('ok\n')
    elif sys.argv[1] == 'dumpgta':
        c = load()
        io.open(sys.argv[2], 'w', encoding='utf-8').write(c.get('gta') or '')
        sys.stdout.write('ok\n')
    elif sys.argv[1] == 'setgta':
        # 路径里有中文，走命令行会被系统代码页吃掉，这里改从 UTF-8 文件读
        c = load()
        c['gta'] = io.open(sys.argv[2], encoding='utf-8').read().strip()
        save(c)
        sys.stdout.write('ok\n')
