"""Standalone v11 production CLI."""
import argparse
import ctypes
import json
import os
import socket
import sys


def _port(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=.4):
            return True
    except OSError:
        return False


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
    if cmd == ["score"]:
        import nscore
        return nscore.main(sys.argv[2:])
    parser = argparse.ArgumentParser(usage="%(prog)s {prod,assets,score,media-qa,precheck} ...")
    commands = parser.add_subparsers(required=True, dest="command")
    media = commands.add_parser("media-qa")
    media.add_argument("file")
    media.add_argument("--expected", type=float)
    media.add_argument("--json", action="store_true")
    check = commands.add_parser("precheck")
    check.add_argument("project")
    check.add_argument("--v11", action="store_true")
    args = parser.parse_args()
    if args.command == "media-qa":
        import media_qa
        result = media_qa.verify_media(args.file, expected_seconds=args.expected)
        print(json.dumps(result, ensure_ascii=False) if args.json else media_qa.format_report(result))
        return int(not result["passed"])
    import core
    pid = core.safe_id(args.project)
    if args.v11 or (not (core.PROJECTS / (pid + ".json")).exists()
                    and (core.ROOT / "productions" / pid / "storyboard.json").exists()):
        from kbs import api
        from kbs.agents import render
        result = render.precheck(api.load_folder(pid))
    else:
        import review
        result = review.export_precheck(pid)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return int(not result["ok"])


if __name__ == "__main__":
    raise SystemExit(main())
