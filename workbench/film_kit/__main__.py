import argparse
import json
from pathlib import Path

import core
from . import assemble, manifest


def main():
    parser = argparse.ArgumentParser(description="离线装配工程，默认按 TTS 拆句")
    parser.add_argument("command", choices=["build"])
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--out-id")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--storyboard", action="store_true", help="配合 --dry-run 在录音前估算分镜时长")
    parser.add_argument("--replace", action="store_true")
    parser.add_argument("--mode", choices=["join", "split"])
    parser.add_argument("--regress", action="store_true", help="按 join 重建历史版本，仅写 work/film_kit/regress")
    args = parser.parse_args()
    if args.storyboard and not args.dry_run:
        parser.error("--storyboard 需要 --dry-run")
    m = manifest.load(args.manifest)
    if args.mode:
        m["longLines"]["mode"] = args.mode
    pid = args.out_id or m["id"]
    folder = core.WORK / "film_kit"
    if args.regress:
        if args.replace or args.out_id or args.mode == "split":
            parser.error("回归仅写历史 id 到隔离目录")
        m["longLines"]["mode"] = "join"
        if m["script"]["format"] != "revision":
            pid = m["revisionOf"]
        folder /= "regress"
    elif not args.dry_run:
        assemble.guard(pid, args.replace)
    project, report = assemble.build(m, pid, args.dry_run, args.regress, storyboard=args.storyboard)
    before = sum(len(s["lines"]) for s in project["scenes"])-sum(len(r["ids"])-1 for r in report["splits"])
    print(f"{pid} {report['mode']} {before} → {report['lines']} 句，{report['seconds']} s，"
          f"拆分 {len(report['splits'])}，需人工核对 {len(report['manual'])}，丢弃演出 {len(report['dropped'])}")
    print(json.dumps(report["gates"], ensure_ascii=False))
    if not args.dry_run:
        folder.mkdir(parents=True, exist_ok=True)
        if args.regress:
            core.atomic_json(folder/(pid+".json"), project)
        elif not report["gates"]["breathing"]:
            print(assemble.write_project(project, report, args.replace))
        core.atomic_json(folder/(pid+".report.json"), report)
    return int(bool(report["gates"]["breathing"]))


if __name__ == "__main__":
    raise SystemExit(main())
