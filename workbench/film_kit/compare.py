"""Recursive comparison of a freshly assembled project to a reviewed one."""
import argparse
import json
from pathlib import Path
import sys
from itertools import zip_longest

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import core

DERIVED = {"updatedAt", "createdAt", "renderedAt", "envelope", "audioPlayback"}
ABSENT = object()


def differences(left, right, path=()):
    if isinstance(left, dict) and isinstance(right, dict):
        for k in sorted((left.keys() | right.keys()) - DERIVED):
            yield from differences(left.get(k, ABSENT), right.get(k, ABSENT), path+(k,))
    elif isinstance(left, list) and isinstance(right, list):
        for i, (a, b) in enumerate(zip_longest(left, right, fillvalue=ABSENT)):
            yield from differences(a, b, path+(i,))
    elif left != right or isinstance(left, bool) != isinstance(right, bool):
        yield path, left, right


def lookup(data, path):
    try:
        for k in path:
            data = data[k]
        return data
    except (IndexError, TypeError, KeyError):
        return ABSENT


def evidence(original, path, a, b, revisions):
    if len(path) < 5 or path[0] != "scenes" or path[2] != "lines":
        return None
    lid = lookup(original, (*path[:4], "id"))
    for revision in revisions:
        for ch in revision.get("changes", []):
            if ch.get("line") != lid or ch.get("field") != path[4]:
                continue
            if (lookup(ch.get("before"), path[5:]) == a and lookup(ch.get("after"), path[5:]) == b):
                return revision["id"]
    return None


def compare(rebuilt, original):
    pid = core.safe_id(original["id"])
    revisions = core.read_json(core.WORK/"review"/pid/"revisions.json", [])
    result = dict(project=pid, human=[], defects=[])
    for path, a, b in differences(rebuilt, original):
        proof = evidence(original, path, a, b, revisions)
        row = dict(path=".".join(map(str, path)), rebuilt="<missing>" if a is ABSENT else a,
                   original="<missing>" if b is ABSENT else b, evidence=proof)
        result["human" if proof else "defects"].append(row)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("rebuilt", type=Path)
    parser.add_argument("original", type=Path)
    args = parser.parse_args()
    result = compare(core.read_json(args.rebuilt), core.read_json(args.original))
    print(result["project"], "人工/审片台", len(result["human"]), "装配器缺陷", len(result["defects"]))
    for k in ("human", "defects"):
        for item in result[k]:
            print(k, json.dumps(item, ensure_ascii=False))
    return int(bool(result["defects"]))


if __name__ == "__main__":
    raise SystemExit(main())
