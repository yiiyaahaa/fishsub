# -*- coding: utf-8 -*-
"""把当前目录打成发布 zip（不含字幕库、日志、配置、备份文件）。"""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {'__pycache__', '.prepare-', '_incoming', 'libs_224', 'gamesub_224'}
SKIP_NAMES = {'stop.flag', 'config.json', 'fishsub.log', 'launcher.log', 'engine.err', 'pack_zip.py',
              '_readme_head.md', '_readme_new.md', '_usage.txt', '_usage_new.txt', 'split_packs.py',
              '_bili_pin.txt', 'crash.log', 'overlay_err.log'}
SKIP_EXT = ('.pyc', '.log', '.tmp')
SKIP_PREFIX = ('.bak', '_release_body', '_relnotes', '_rel_tmp', 'libs_', 'gamesub_')
DB_EXT = ('.sqlite', '.sqlite3', '.db', '.index.json', '.npy', '.bin', '.zst', '.zlib')


def wanted(path, name):
    if name in SKIP_NAMES or name.startswith(SKIP_PREFIX) or '.bak' in name or name.endswith('_new.exe') or name.endswith('.err.log'):
        return False
    if name.lower().endswith(SKIP_EXT) or name.lower().endswith('.zip'):
        return False
    rel = os.path.relpath(path, HERE).replace('\\', '/')
    if rel.startswith('GameSub/'):
        return False
    return True


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'FishSub-win64.zip'
    tmp = out + '.tmp'
    n = 0
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        # GameSub 一定要在包里：空目录也写条目，两份清单在就一起带上
        z.writestr('GameSub/', '')
        for f in ('resources.json', 'resources.available.json'):
            fp = os.path.join(HERE, 'GameSub', f)
            if os.path.exists(fp):
                z.write(fp, 'GameSub/' + f)
                n += 1
        for root, dirs, files in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and d != 'GameSub']
            for f in files:
                p = os.path.join(root, f)
                if not wanted(p, f):
                    continue
                arc = os.path.relpath(p, HERE).replace('\\', '/')
                z.write(p, arc)
                n += 1
    os.replace(tmp, out)
    print('%s  %d entries  %.1f MB' % (out, n, os.path.getsize(out) / 1048576))


if __name__ == '__main__':
    main()
