"""Standalone v11 production CLI."""
import ctypes
import os
import sys


def _memory():
    if os.name == "nt":
        class MemoryStatus(ctypes.Structure):
            _fields_ = [("length", ctypes.c_ulong), ("load", ctypes.c_ulong),
                        *[(name, ctypes.c_ulonglong) for name in
                          ("total", "available", "pageTotal", "pageAvailable", "virtualTotal", "virtualAvailable", "extended")]]

        status = MemoryStatus()
        status.length = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            return {"totalBytes": status.total, "availableBytes": status.available, "loadPercent": status.load}
    if hasattr(os, "sysconf"):
        try:
            page = os.sysconf("SC_PAGE_SIZE")
            return {"totalBytes": page * os.sysconf("SC_PHYS_PAGES"),
                    "availableBytes": page * os.sysconf("SC_AVPHYS_PAGES")}
        except (ValueError, OSError):
            pass
    return {"totalBytes": None, "availableBytes": None}


def main():
    cmd = sys.argv[1:2]
    if cmd == ["prod"]:
        from kbs.cli import main as prod
        return prod(sys.argv[2:])
    if cmd == ["assets"]:
        from assets_setup import main as assets
        return assets(sys.argv[2:])
    print("Usage: python -B gws.py <prod|assets> --help", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
