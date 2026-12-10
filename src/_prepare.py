# -*- coding: utf-8 -*-
"""把上游游戏字幕包从「便携下载形态」展开成可用形态。

上游 release 里的 zip 长这样：

    GameSub/.distribution/police/unified.tracks.sqlite.zst
    GameSub/.distribution/police/unified.track-postings.delta.zlib
    GameSub/.distribution/police/unified.postings.index.json
    GameSub/.distribution/recipe.json
    GameSub/prepare-needed.txt
    GameSub/police/unified.dct.*             （这些是明文）
    GameSub/police/unified.spectral.*

直接解压到 GameSub 只能拿到 .zst / .delta，`police/unified.tracks.sqlite` 和
`police/unified.postings.packed.npy` 根本不存在，所以 _packs.py 一律判 missing。

这里照上游 scripts/gamesub/python/gamesub/prepare_resources.py 的做法把它展开：
  1. zstd 解 .zst            -> police/*.sqlite、police-metadata.sqlite
  2. 解 track-postings.delta.zlib（u32 长度 + zlib 块，块内是 256 条 track 的增量编码）
     -> police/unified.track-postings.packed.npy
  3. 由完整 track 索引重建 postings.counts/offsets/packed.npy
  4. 校验 recipe.json 里的每个 sha256，最后写 prepare-ready.txt

用法：
    runtime\\python.exe _prepare.py GameSub

上游用 numba 加速 rebuild_candidate，这里改成 numpy（按 track 分块），
结果一致，慢一些但不用额外装 40 MB 的 llvmlite。
"""
import argparse
import hashlib
import json
import re
import shutil
import stat
import struct
import sys
import zlib
from pathlib import Path
from tempfile import TemporaryDirectory

DISTRIBUTION = '.distribution'
REQUEST = 'prepare-needed.txt'
READY = 'prepare-ready.txt'
RECIPE = 'recipe.json'
RESOURCE_MANIFEST = 'resources.json'
BLOCK_TRACKS = 256
HASH_BITS = 20
HASHES = 1 << HASH_BITS
MASK = HASHES - 1
RECORD = struct.Struct('<I')
PREFIXES = ('police/unified.', 'police/dispatch.', 'police/officers.',
            'police/supplement.', 'npc/')
SQLITE_FILES = ('police/unified.tracks.sqlite',
                'police/unified.subtitles.zh-Hans.sqlite',
                'police/dispatch.tracks.sqlite',
                'police/dispatch.subtitles.zh-Hans.sqlite',
                'police/police-metadata.sqlite')
TRACK = ('track-postings.index.json', 'track-postings.offsets.npy',
         'track-postings.packed.npy')
CANDIDATE = ('postings.index.json', 'postings.counts.npy',
             'postings.offsets.npy', 'postings.packed.npy')
POSTING_FILES = TRACK + CANDIDATE
COPIED = (TRACK[0], TRACK[1], CANDIDATE[0])
DELTA = 'track-postings.delta.zlib'


def log(msg):
    sys.stdout.write(msg + '\n')
    sys.stdout.flush()


def plain(path, *, directory=False):
    """不通过 junction / symlink 读写。"""
    mode = path.lstat()
    attrs = getattr(mode, 'st_file_attributes', 0)
    if attrs & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0x400):
        raise ValueError('resource path is a reparse point: %s' % path)
    if directory and not stat.S_ISDIR(mode.st_mode):
        raise ValueError('expected directory: %s' % path)
    if not directory and not stat.S_ISREG(mode.st_mode):
        raise ValueError('expected file: %s' % path)
    return path


def file_spec(path):
    plain(path)
    h = hashlib.sha256()
    with path.open('rb') as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
    return dict(bytes=path.stat().st_size, sha256=h.hexdigest())


def verify(path, expected):
    got = file_spec(path)
    if got != expected:
        raise ValueError('GameSub 资源校验和不符：%s' % path.name)


def token(data):
    return hashlib.sha256(data).hexdigest().encode('ascii') + b'\n'


def block_ranges(offsets):
    for first in range(0, len(offsets) - 1, BLOCK_TRACKS):
        end = min(first + BLOCK_TRACKS, len(offsets) - 1)
        yield first, end, int(offsets[first]), int(offsets[end])


def decode_track(source, packed, offsets):
    """delta.zlib -> 完整 track 索引（每个 track 的 postings 起点）。"""
    import numpy as np
    with source.open('rb') as stream:
        for first, end, lo, hi in block_ranges(offsets):
            expected = 4 * (hi - lo)
            size, = RECORD.unpack(stream.read(RECORD.size))
            if not 1 <= size <= expected + expected // 100 + 1024:
                raise ValueError('delta 块长度异常')
            decoder = zlib.decompressobj()
            decoded = decoder.decompress(stream.read(size), expected + 1)
            if len(decoded) != expected or not decoder.eof or decoder.unused_data:
                raise ValueError('delta 块内容异常')
            if lo == hi:
                continue
            d = np.frombuffer(decoded, dtype='u1').reshape(4, -1).T.copy().view('<u4').ravel()
            starts = offsets[first:end].astype(np.int64) - lo
            starts = np.unique(starts[starts < len(d)])
            total = np.cumsum(d, dtype='<u4')
            correction = np.r_[np.uint32(0), total[starts[1:] - 1]]
            packed[lo:hi] = total - np.repeat(correction,
                                              np.diff(np.r_[starts, len(d)]))
        if stream.read(1):
            raise ValueError('delta 尾部有残留数据')


def rebuild_candidate(packed, by_track, meta, output, prefix):
    """由完整 track 索引重建候选倒排（postings.*）。"""
    import numpy as np
    total = len(packed)
    counts = np.zeros(HASHES, dtype='<u4')
    for lo in range(0, total, 1 << 22):
        seg = np.asarray(packed[lo:lo + (1 << 22)], dtype='<u4')
        counts += np.bincount((seg & np.uint32(MASK)).astype(np.int64),
                              minlength=HASHES).astype('<u4')
    full = bool(meta.get('full_postings'))
    cap = int(meta.get('cap') or 0)
    hot = (counts > cap) if (not full and cap) else np.zeros(HASHES, dtype=bool)
    offsets = np.empty(HASHES + 1, dtype='<u8')
    offsets[0] = 0
    np.cumsum(np.where(hot, 0, counts), dtype=np.uint64, out=offsets[1:])
    bits = int(meta['frame_bits'])
    if int(offsets[-1]) != int(meta['stored_rows']):
        raise ValueError('候选索引行数与 recipe 不符')
    if (len(by_track) - 2).bit_length() + bits > 32:
        raise ValueError('候选索引位宽超出 u32')
    np.save(output / (prefix + CANDIDATE[1]),
            counts.astype('<u2' if full and counts.max() <= 65535 else '<u4'))
    np.save(output / (prefix + CANDIDATE[2]),
            offsets.astype('<u4' if full and offsets[-1] <= 0xFFFFFFFF else '<u8'))

    result = np.lib.format.open_memmap(output / (prefix + CANDIDATE[3]), mode='w+',
                                       dtype='<u4', shape=(int(offsets[-1]),))
    positions = offsets[:-1].copy()
    ntrack = len(by_track) - 1
    shift = np.uint64(bits)
    for t in range(ntrack):
        lo = int(by_track[t])
        hi = int(by_track[t + 1])
        if hi <= lo:
            continue
        seg = np.asarray(packed[lo:hi], dtype='<u4')
        h = (seg & np.uint32(MASK)).astype(np.int64)
        fr = (seg >> np.uint32(HASH_BITS)).astype(np.int64)
        keep = ~hot[h]
        if not keep.any():
            continue
        h = h[keep]
        fr = fr[keep]
        order = np.argsort(h, kind='stable')
        h = h[order]
        fr = fr[order]
        uniq, starts, cnts = np.unique(h, return_index=True, return_counts=True)
        rank = np.arange(h.size, dtype=np.int64) - np.repeat(starts, cnts)
        target = np.repeat(positions[uniq], cnts).astype(np.int64) + rank
        result[target] = ((np.uint64(t) << shift) | fr.astype(np.uint64)).astype('<u4')
        positions[uniq] += cnts.astype(np.uint64)
    if not np.array_equal(positions, offsets[1:]):
        raise ValueError('候选索引未写满')
    result.flush()
    del result


def restore_postings(payload, scratch, prefix, spec):
    import numpy as np
    parent = Path(prefix).parent
    plain(payload / parent, directory=True)
    (scratch / parent).mkdir(parents=True, exist_ok=True)
    blob = payload / (prefix + DELTA)
    verify(blob, spec['blob'])
    for name in COPIED:
        source = payload / (prefix + name)
        verify(source, spec['files'][name])
        shutil.copyfile(source, scratch / (prefix + name))
    offsets = np.load(scratch / (prefix + TRACK[1]), mmap_mode='r', allow_pickle=False)
    meta = json.loads((scratch / (prefix + CANDIDATE[0])).read_text('utf-8'))
    if (offsets.dtype != np.dtype('<u4') or offsets.ndim != 1 or len(offsets) < 2
            or int(offsets[0]) != 0 or int(offsets[-1]) != int(meta['source_rows'])
            or np.any(offsets[1:] < offsets[:-1])
            or not 1 <= int(meta['frame_bits']) <= 12):
        raise ValueError('完整 track 索引的 offsets 不合法')
    packed = np.lib.format.open_memmap(scratch / (prefix + TRACK[2]), mode='w+',
                                       dtype='<u4', shape=(int(offsets[-1]),))
    decode_track(blob, packed, offsets)
    packed.flush()
    rebuild_candidate(packed, offsets, meta, scratch, prefix)
    del packed


def restore_zst(payload, scratch, name, spec):
    """把 .distribution 下的 <name>.zst 解成 <name>。
    version 2 里 sqlite 和 dct.packets.bin 都是这个形态（spec 带 file/blob 两份尺寸）。"""
    import zstandard
    dst = scratch / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    source = payload / (name + '.zst')
    verify(source, spec['blob'])
    remaining = int(spec['file']['bytes'])
    with zstandard.open(source, 'rb') as inp, (scratch / name).open('xb') as out:
        while True:
            chunk = inp.read(1 << 20)
            if not chunk:
                break
            remaining -= len(chunk)
            if remaining < 0:
                raise ValueError('解压后比预期大：%s' % name)
            out.write(chunk)
    if remaining:
        raise ValueError('解压后比预期小：%s' % name)


def prepare(root):
    root = plain(root.absolute(), directory=True)
    payload = plain(root / DISTRIBUTION, directory=True)
    request = plain(root / REQUEST).read_bytes()
    if not re.fullmatch(rb'[0-9a-f]{64}\n', request):
        raise ValueError('prepare-needed.txt 格式不对')
    raw = plain(payload / RECIPE).read_bytes()
    if token(raw) != request:
        raise ValueError('recipe.json 与 prepare-needed.txt 不匹配')
    recipe = json.loads(raw)
    def _safe(rel):
        # 上游 2.2.5 起把警情库放进版本子目录（police/2026.12.8-communications/unified.…），
        # 不再能按固定白名单校验；改成「必须落在 police/ 或 npc/ 下、且不含 ..」。
        rel = str(rel).replace('\\', '/')
        return ('..' not in rel) and rel.startswith(('police/', 'npc/'))

    if (recipe.get('version') not in (1, 2) or recipe.get('block_tracks') != BLOCK_TRACKS
            or not recipe.get('postings')
            or not all(_safe(p) for p in recipe['postings'])
            or not all(_safe(n) for n in (recipe.get('sqlite') or {}))):
        raise ValueError('不支持的资源清单版本')

    outputs = {}
    for prefix, entry in recipe['postings'].items():
        if set(entry['files']) != set(POSTING_FILES):
            raise ValueError('倒排索引清单不完整')
        outputs.update({prefix + name: spec for name, spec in entry['files'].items()})
    for name, entry in (recipe.get('sqlite') or {}).items():
        outputs[name] = entry['file']
    # version 2 新增：zstd 里是大的明文包（dct.packets.bin），direct 是随包直给的明文
    for name, entry in (recipe.get('zstd') or {}).items():
        outputs[name] = entry['file']
    for name, entry in (recipe.get('direct') or {}).items():
        outputs[name] = entry
    outputs[RESOURCE_MANIFEST] = recipe['manifest']

    existing = set()
    for name, spec in outputs.items():
        dst = root / name
        plain(dst.parent, directory=True)
        try:
            verify(dst, spec)
        except (FileNotFoundError, ValueError):
            # 缺了、或者内容跟 recipe 对不上（换过库版本）都当“要重建”，
            # 不能直接抛：用户把旧包的 .distribution 解压进来时，根目录的
            # resources.json 还是新库那份，一校验就炸，整个展开就废了。
            continue
        existing.add(name)

    ready = root / READY
    if ready.exists() or ready.is_symlink():
        plain(ready)

    with TemporaryDirectory(prefix='.prepare-', dir=str(root)) as directory:
        scratch = Path(directory)
        if len(existing) < len(outputs):
            log('首次准备字幕资源，请稍候（要解 2 GB 左右的数据）…')
            for prefix, spec in recipe['postings'].items():
                if not all(prefix + name in existing for name in POSTING_FILES):
                    log('  展开倒排索引 %s' % prefix.rstrip('./'))
                    restore_postings(payload, scratch, prefix, spec)
            for name, spec in (recipe.get('sqlite') or {}).items():
                if name not in existing:
                    log('  解压 %s' % name)
                    restore_zst(payload, scratch, name, spec)
            for name, spec in (recipe.get('zstd') or {}).items():
                if name not in existing:
                    log('  解压 %s' % name)
                    restore_zst(payload, scratch, name, spec)
            if RESOURCE_MANIFEST not in existing:
                shutil.copyfile(plain(payload / RESOURCE_MANIFEST), scratch / RESOURCE_MANIFEST)
            for name, spec in outputs.items():
                if name not in existing:
                    verify(scratch / name, spec)
            for name in outputs:
                if name not in existing:
                    (scratch / name).replace(root / name)
        (scratch / READY).write_bytes(request)
        (scratch / READY).replace(ready)
    log('资源准备完成。')


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('root', type=Path)
    args = ap.parse_args()
    try:
        prepare(args.root)
    except Exception as exc:                       # noqa: BLE001
        sys.stderr.write('GameSub: %s\n' % exc)
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
