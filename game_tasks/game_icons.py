"""从自选程序资源读取 PNG 图标。只读取资源，不执行程序或 DLL。"""
from __future__ import annotations

import ctypes
import io
import os
import struct
from functools import lru_cache
from pathlib import Path

from PIL import Image

ICONS = {}


def resource_icon(path: Path) -> bytes:
    """读取首组 RT_GROUP_ICON 中最大的图标，重建单幅 ICO 文件头。"""
    if os.name != "nt":
        raise OSError("Windows icon resource required")
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    ptr, dword = ctypes.c_void_p, ctypes.c_uint32
    callback = ctypes.WINFUNCTYPE(ctypes.c_int, ptr, ptr, ptr, ctypes.c_ssize_t)
    kernel.LoadLibraryExW.argtypes = [ctypes.c_wchar_p, ptr, dword]
    kernel.LoadLibraryExW.restype = ptr
    kernel.EnumResourceNamesW.argtypes = [ptr, ptr, callback, ctypes.c_ssize_t]
    kernel.FindResourceW.argtypes = [ptr, ptr, ptr]
    kernel.FindResourceW.restype = ptr
    kernel.SizeofResource.argtypes = [ptr, ptr]
    kernel.SizeofResource.restype = dword
    kernel.LoadResource.argtypes = [ptr, ptr]
    kernel.LoadResource.restype = ptr
    kernel.LockResource.argtypes = [ptr]
    kernel.LockResource.restype = ptr
    kernel.FreeLibrary.argtypes = [ptr]
    module = kernel.LoadLibraryExW(str(path), None, 0x02 | 0x20)
    if not module:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        def resource(name, kind):
            ref = kernel.FindResourceW(module, name, kind)
            size = kernel.SizeofResource(module, ref) if ref else 0
            if not 0 < size <= 8_388_608:
                raise ValueError("图标资源异常")
            data = kernel.LockResource(kernel.LoadResource(module, ref))
            if not data:
                raise ValueError("无法读取图标")
            return ctypes.string_at(data, size)

        groups = []

        @callback
        def collect(handle, kind, name, extra):
            if name <= 65535:
                groups.append(name)
            else:
                groups.append(ctypes.create_unicode_buffer(ctypes.wstring_at(name)))
            return 0

        kernel.EnumResourceNamesW(module, 14, collect, 0)
        if not groups:
            raise ValueError("没有图标资源")
        group = resource(groups[0], 14)
        _, kind, count = struct.unpack_from("<HHH", group)
        if kind != 1 or count < 1 or len(group) < 6 + count * 14:
            raise ValueError("无效图标组")
        entries = [struct.unpack_from("<BBBBHHIH", group, 6 + i * 14) for i in range(count)]
        entry = max(entries, key=lambda r: (r[0] or 256, r[5]))
        data = resource(entry[-1], 3)
        return struct.pack("<HHHBBBBHHII", 0, 1, 1, *entry[:6], len(data), 22) + data
    finally:
        kernel.FreeLibrary(module)


@lru_cache(maxsize=96)
def read_icon(path: Path, modified_ns: int) -> bytes:
    source = io.BytesIO(resource_icon(path)) if path.suffix.lower() == ".exe" else path
    with Image.open(source, formats=("PNG", "ICO")) as im:
        if not 0 < min(im.size) or max(im.size) > 2048:
            raise ValueError("图标尺寸异常")
        data = io.BytesIO()
        im.save(data, format="PNG")
        return data.getvalue()


def icon_png(key, extra=None):
    fallback = extra
    for path in (ICONS.get(key), fallback.launcher if fallback else None):
        if not path:
            continue
        path = Path(path)
        try:
            return read_icon(path, path.stat().st_mtime_ns)
        except (OSError, ValueError, struct.error, SyntaxError):
            continue
    return None
