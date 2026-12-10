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


def _load_confs():
    """根目录和 .distribution 各有一份 resources.json，内容跟着库版本走。
    上游便携包里只有 .distribution 那份；换了库版本（12.7 换 12.8）时两份会对不上，
    所以两份都读，后面挑「缺得最少」的那份用。"""
    out = []
    for p in (os.path.join(GS, 'resources.json'),
              os.path.join(GS, '.distribution', 'resources.json')):
        try:
            conf = json.load(io.open(p, encoding='utf-8'))
        except Exception:                          # noqa: BLE001
            continue
        if isinstance(conf, dict) and conf.get('resources'):
            out.append((p, conf))
    return out


def _need_list(r):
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
    return need


def _count_missing(conf):
    miss = 0
    for r in conf.get('resources') or []:
        for p in _need_list(r):
            if not os.path.exists(os.path.join(GS, p.replace('/', os.sep))):
                miss += 1
    return miss


def main():
    _flatten()
    confs = _load_confs()
    if not confs:
        sys.stdout.write('error=GameSub/resources.json 与 .distribution/resources.json 都读不到\n')
        return 1
    # 挑最贴近磁盘的那份：换了库版本之后，根目录那份可能还是上一个库的
    conf_path, conf = min(confs, key=lambda it: _count_missing(it[1]))
    root_conf = os.path.join(GS, 'resources.json')
    if os.path.abspath(conf_path) != os.path.abspath(root_conf):
        try:
            shutil.copyfile(conf_path, root_conf)
        except OSError:
            pass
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
