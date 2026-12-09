# -*- coding: utf-8 -*-
"""把暂存目录打成发行 zip。

用 Python 的 zipfile 而不是 .NET 的 CreateFromDirectory：后者写中文文件名时
不设 UTF-8 标志位（general purpose bit 11），Windows 资源管理器解压会按系统
代码页解释，`FishSub启动器.exe`、`使用说明.txt` 会变成乱码。zipfile 遇到
非 ASCII 名会自动置位，解压出来就是原名。

用法：python tools/pack_zip.py <暂存目录> <输出 zip>
"""
import os
import sys
import zipfile


def main():
    if len(sys.argv) != 3:
        raise SystemExit("用法: python pack_zip.py <src_dir> <out.zip>")
    root, out = os.path.abspath(sys.argv[1]), os.path.abspath(sys.argv[2])
    if not os.path.isdir(root):
        raise SystemExit("找不到暂存目录: %s" % root)
    os.makedirs(os.path.dirname(out), exist_ok=True)
    if os.path.exists(out):
        os.remove(out)

    count = 0
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for base, dirs, files in os.walk(root):
            dirs.sort()
            for name in sorted(files):
                full = os.path.join(base, name)
                rel = os.path.relpath(full, root).replace(os.sep, "/")
                z.write(full, rel)
                count += 1
    size = round(os.path.getsize(out) / 1048576, 1)
    print("打包完成：%d 个文件 → %s (%s MB)" % (count, out, size))


if __name__ == "__main__":
    main()
