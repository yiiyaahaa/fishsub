# -*- coding: utf-8 -*-
"""检查 GameSub 下的资源包是否齐全。
用法: python _packs.py      输出 radio=ok / music=missing 这样的行"""
import io
import json
import shutil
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
    """上游便携包没展开时不叫缺，叫「装好了但还没 prepare」。
    2.2.5 起警情库有版本子目录（.distribution/police/2026.12.8-communications/），
    只要 police 下有任何层级内容就算「待展开」。"""
    prefix = {'police_unified': 'police', 'npc': 'npc'}.get(rid)
    if not prefix:
        return False
    d = os.path.join(GS, '.distribution', prefix)
    if not os.path.isdir(d):
        return False
    for dirpath, _dirs, files in os.walk(d):
        if files:
            return True
    return False

def _flatten():
    """有人把上游包解成了 GameSub\\GameSub\\...，多一层就什么都不认。
    这里把内层内容提到 GameSub 根上，再整个删掉空壳。"""
    inner = os.path.join(GS, 'GameSub')
    if not os.path.isdir(inner):
        return
    if not (os.path.exists(os.path.join(inner, 'prepare-needed.txt'))
            or os.path.isdir(os.path.join(inner, '.distribution'))):
        return
    for name in os.listdir(inner):
        src = os.path.join(inner, name)
        dst = os.path.join(GS, name)
        if os.path.isdir(src) and os.path.isdir(dst):
            for dirpath, _dirs, files in os.walk(src):
                rel = os.path.relpath(dirpath, src)
                target = os.path.normpath(os.path.join(dst, rel))
                if not os.path.isdir(target):
                    os.makedirs(target)
                for fn in files:
                    s2 = os.path.join(dirpath, fn)
                    if not os.path.exists(os.path.join(target, fn)):
                        shutil.move(s2, os.path.join(target, fn))
        elif os.path.isdir(src):
            shutil.move(src, dst)
        elif not os.path.exists(dst):
            shutil.move(src, dst)
    shutil.rmtree(inner, ignore_errors=True)


def _load_conf():
    """上游便携包只在 .distribution 里带一份 resources.json。
    手动解压的人根目录没有这份，借 .distribution 的用，别当成「包坏了」。"""
    for p in (os.path.join(GS, 'resources.json'),
              os.path.join(GS, '.distribution', 'resources.json')):
        try:
            return json.load(io.open(p, encoding='utf-8'))
        except Exception:                          # noqa: BLE001
            continue
    return None


def main():
    _flatten()
    conf = _load_conf()
    if conf is None:
        sys.stdout.write('error=GameSub/resources.json 与 .distribution/resources.json 都读不到\n')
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
