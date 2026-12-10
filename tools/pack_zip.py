# -*- coding: utf-8 -*-
"""把当前目录打成发布 zip（不含字幕库、日志、配置、备份文件）。"""
import os
import sys
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
SKIP_DIRS = {'__pycache__', '.prepare-', '_incoming', 'libs_224', 'gamesub_224'}
SKIP_NAMES = {'stop.flag', 'config.json', 'fishsub.log', 'launcher.log', 'engine.err', 'pack_zip.py'}
SKIP_EXT = ('.pyc', '.log', '.tmp')
# 别用 '_rel' 这种宽前缀：scipy/stats/_relative_risk.py 会被一起排掉，
# 引擎每次启动都 ModuleNotFoundError，字幕进程就变成「反复重启」。
SKIP_PREFIX = ('.bak', '_release_body', '_relnotes', '_rel_tmp', 'libs_', 'gamesub_')
DB_EXT = ('.sqlite', '.sqlite3', '.db', '.index.json', '.npy', '.bin', '.zst', '.zlib')


def wanted(path, name):
    if name in SKIP_NAMES or name.startswith(SKIP_PREFIX) or '.bak' in name or name.endswith('_new.exe') or name.endswith('.err.log'):
        return False
    if name.lower().endswith(SKIP_EXT) or name.lower().endswith('.zip'):
        return False
    rel = os.path.relpath(path, HERE).replace('\\', '/')
    # GameSub 里只带两份清单：资源库本体、用户丢进去的 zip 一律不进发布包
    if rel == 'GameSub/resources.json' or rel == 'GameSub/resources.available.json':
        return True
    if rel.startswith('GameSub/'):
        return False
    return True


def main():
    out = sys.argv[1] if len(sys.argv) > 1 else 'FishSub-v1.7.4-win64.zip'
    tmp = out + '.tmp'
    n = 0
    with zipfile.ZipFile(tmp, 'w', zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, dirs, files in os.walk(HERE):
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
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
