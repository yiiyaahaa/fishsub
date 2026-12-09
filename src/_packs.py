# -*- coding: utf-8 -*-
"""检查 GameSub 下的资源包是否齐全。
用法: python _packs.py      输出 radio=ok / music=missing 这样的行"""
import io
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
GS = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'GameSub')
FIELDS = ('database', 'index', 'track_index', 'templates',
          'spectral_templates', 'config', 'police_metadata')
BAR = {'radio': 'radio', 'music': 'music', 'npc': 'npc', 'police_unified': 'policehud'}


def write_available(conf, oks):
    """把"装了的包"写成精简清单，缺包时引擎就不会去开那个库。"""
    keep = []
    for r in conf.get('resources') or []:
        if oks.get(r.get('id')):
            keep.append(r)
    out = dict(conf)
    out['resources'] = keep
    dst = os.path.join(GS, 'resources.available.json')
    with io.open(dst, 'w', encoding='utf-8') as fh:
        json.dump(out, fh, ensure_ascii=False, indent=1)
    return dst, len(keep)


def _has_distribution(rid):
    """上游便携包没展开时不叫缺，叫「装好了但还没 prepare」。"""
    prefix = {'police_unified': 'police', 'npc': 'npc'}.get(rid)
    if not prefix:
        return False
    d = os.path.join(GS, '.distribution', prefix)
    return os.path.isdir(d) and any(os.scandir(d))

def main():
    try:
        conf = json.load(io.open(os.path.join(GS, 'resources.json'), encoding='utf-8'))
    except Exception as exc:                       # noqa: BLE001
        sys.stdout.write('error=%s\n' % exc)
        return 1
    out = []
    oks = {}
    for r in conf.get('resources') or []:
        rid = r.get('id') or ''
        need = []
        for f in FIELDS:
            v = r.get(f)
            if isinstance(v, str) and v:
                need.append(v)
        subs = r.get('subtitles') or {}
        if isinstance(subs, dict):
            for v in subs.values():
                if isinstance(v, str) and v:
                    need.append(v)
                    break
        miss = [p for p in need if not os.path.exists(os.path.join(GS, p.replace('/', os.sep)))]
        oks[rid] = not miss
        state = 'ok' if not miss else ('needs-prepare' if _has_distribution(rid) else 'missing')
        out.append('%s=%s' % (BAR.get(rid, rid), state))
        if miss:
            out.append('# %s missing %d: %s' % (rid, len(miss), ', '.join(miss[:3])))
    dst, n = write_available(conf, oks)
    out.append('available=%d' % n)
    out.append('# wrote %s' % os.path.basename(dst))
    sys.stdout.write('\n'.join(out) + '\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
