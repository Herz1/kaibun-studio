"""离线额度账本与角色分片。所有公开状态只使用 g1/g2/g3。"""
from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from itertools import combinations
import json
import math
import os
from pathlib import Path
import re
import tempfile
import time

MODULE_DIR = Path(__file__).resolve().parent
ROOT = MODULE_DIR.parents[1]
WORK = ROOT / "work/cloud-tts"
LEDGER = WORK / "ledger.json"
ACCOUNT_IDS = ("g1", "g2", "g3")
LORA_PACKS = {
    "p1": ("mano", "hiori", "meguru", "hazuki", "amai", "producer-nlow"),
    "p2": ("luca", "hana", "haruki", "fuyuko", "asahi"),
    "p3": ("toru", "madoka", "koito", "hinana", "mei"),
    "p4": ("kogane", "mamimi", "sakuya", "yuika", "kiriko"),
    "p5": ("kaho", "chiyoko", "juri", "rinze", "natsuha"),
    "p6": ("amana", "tenka", "chiyuki", "nichika", "mikoto"),
}
EXTRA_PACK = "p7"
_ROLE_PACK = {role: pack for pack, roles in LORA_PACKS.items() for role in roles}
RATES = {"local": (0, 16.5, .9), "colab": (210, 5.8, 1.5), "kaggle": (240, 3.1, 1.5)}


def lora_pack(character):
    return _ROLE_PACK.get("producer-nlow" if character in {"producer", "producer-nref", "producer-nmid"}
                          else character, EXTRA_PACK)


def task_packs(tasks):
    return sorted({pack for task in tasks if (pack := lora_pack(task["character"])) != EXTRA_PACK
                   or task.get("adapter")})


class CloudError(Exception):
    """调用方可以安全显示的固定消息。"""


@dataclass(frozen=True)
class Colab:
    enabled: bool
    config_path: Path = field(repr=False)
    keyring_slot: str = field(repr=False)
    daily_gpu_budget_minutes: float = 180
    cooldown_hours: float = 12


@dataclass(frozen=True)
class Kaggle:
    enabled: bool
    config_dir: Path = field(repr=False)
    username: str = field(default="", repr=False)
    weekly_gpu_budget_hours: float = 30
    safety_reserve_hours: float = 3
    accelerator: str = "nvidiaTeslaT4x2"
    lora_dataset_slug: str = field(default="", repr=False)


@dataclass(frozen=True)
class Account:
    id: str
    colab: Colab
    kaggle: Kaggle
    example: bool = False


def read_json(path, default=None):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        if default is not None:
            return default
        raise


def atomic_write(path, writer, *, binary=False):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    options = {} if binary else {"encoding": "utf-8", "newline": "\n"}
    with tempfile.NamedTemporaryFile(mode="wb" if binary else "w", dir=path.parent,
                                     delete=False, **options) as stream:
        pending = Path(stream.name)
        try:
            writer(stream)
            stream.flush()
            os.fsync(stream.fileno())
            stream.close()
            os.replace(pending, path)
        finally:
            stream.close()
            pending.unlink(missing_ok=True)


def atomic_json(path, value):
    atomic_write(path, lambda stream: json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False))


@contextmanager
def file_lock(path, *, wait=30):
    """锁文件长期保留，避免各进程在不同文件句柄上同时持锁。"""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a+b") as stream:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        deadline = time.monotonic() + wait
        while True:
            try:
                stream.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except (BlockingIOError, PermissionError, OSError):
                if time.monotonic() >= deadline:
                    raise CloudError("另一进程正在使用该作业、账号或账本") from None
                time.sleep(.1)
        try:
            yield
        finally:
            stream.seek(0)
            if os.name == "nt":
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def number(value, *, positive=False):
    value = float(value)
    if not math.isfinite(value) or value < 0 or (positive and value == 0):
        raise ValueError("invalid numeric setting")
    return value


def safe_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,119}", value):
        raise CloudError("项目、角色、台词或作业 ID 格式无效")
    if value.upper() in {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(10)),
                         *(f"LPT{i}" for i in range(10))}:
        raise CloudError("ID 使用了系统保留名称")
    return value


def load_accounts(path=None):
    # 真实配置只在用户启动运行时打开，调用者仅使用脱敏 Account 对象。
    if path is None:
        path = WORK / "accounts.local.json"
        if not path.is_file():
            path = MODULE_DIR / "accounts.example.json"
    path = Path(path)
    example = path.name.casefold() == "accounts.example.json"
    accounts = []
    try:
        doc = read_json(path)
        if doc.get("version", 1) != 1:
            raise ValueError
        for row in doc["accounts"]:
            aid = row["id"]
            if aid not in ACCOUNT_IDS:
                raise ValueError
            c, k = row.get("colab", {}), row.get("kaggle", {})
            slot = c.get("keyring_slot", f"oauth_token_{aid}")
            username = k.get("username") or ""
            slug = k.get("lora_dataset_slug") or ""
            accelerator = k.get("accelerator", "nvidiaTeslaT4x2")
            if (slot != f"oauth_token_{aid}"
                    or (username and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", username))
                    or (slug and not re.fullmatch(r"[A-Za-z0-9_-]{1,100}/[A-Za-z0-9_-]{1,100}", slug))
                    or not re.fullmatch(r"[A-Za-z][A-Za-z0-9]{2,40}", accelerator)
                    or type(c.get("enabled", False)) is not bool or type(k.get("enabled", False)) is not bool):
                raise ValueError
            cpath = (ROOT / c.get("config_path", f"work/cloud-tts/colab/{aid}/sessions.json")).resolve()
            kpath = (ROOT / k.get("config_dir", f"work/cloud-tts/kaggle/{aid}")).resolve()
            accounts.append(Account(aid,
                Colab(c.get("enabled", False), cpath, slot, number(c.get("daily_gpu_budget_minutes", 180)),
                      number(c.get("cooldown_hours", 12))),
                Kaggle(k.get("enabled", False), kpath, username, number(k.get("weekly_gpu_budget_hours", 30)),
                       number(k.get("safety_reserve_hours", 3)), accelerator, slug), example))
        for keys in ([a.id for a in accounts], [os.path.normcase(str(a.colab.config_path)) for a in accounts],
                     [os.path.normcase(str(a.kaggle.config_dir)) for a in accounts]):
            if len(set(keys)) != len(keys):
                raise ValueError
        if not accounts:
            raise ValueError
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        raise CloudError("账号配置缺失、格式无效或隔离路径重复") from None
    return sorted(accounts, key=lambda account: account.id)


def utcnow():
    return datetime.now(timezone.utc)


def timestamp(value):
    parsed = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


def empty_ledger():
    return {"version": 1, "runs": [], "cooldowns": {}}


def read_ledger(path=LEDGER):
    return read_json(path, empty_ledger())


def update_ledger(path, update):
    path = Path(path)
    with file_lock(path.with_suffix(".lock")):
        data = read_ledger(path)
        result = update(data)
        atomic_json(path, data)
        return result


def mark_cooldown(account_id, hours, *, path=LEDGER, now=None):
    if account_id not in ACCOUNT_IDS:
        raise CloudError("账号 ID 无效")
    now = now or utcnow()
    until = now + timedelta(hours=number(hours))
    def update(data):
        cooldowns = data["cooldowns"]
        # 明确指定 0 小时可解除冷却。
        previous = timestamp(cooldowns[account_id]) if account_id in cooldowns else now
        cooldowns[account_id] = (max(previous, until) if hours else now).isoformat()
        return cooldowns[account_id]
    return update_ledger(path, update)


def spent_minutes(runs, account_id, backend, now):
    since = now - timedelta(days=7 if backend == "kaggle" else 1)
    total = 0.0
    for row in runs:
        if row["account_id"] != account_id or row["backend"] != backend:
            continue
        start = timestamp(row["started_at"])
        if row.get("status") == "running":
            # 进程异常终止且未回收的预约，在租期届满后按计划用量保守入账。
            expiry = timestamp(row["reserved_until"])
            if since < start <= expiry <= now:
                total += number(row.get("gpu_minutes", 0))
            continue
        end = timestamp(row["ended_at"])
        if start > now or end <= since:
            continue
        duration = (end - start).total_seconds()
        fraction = max(0.0, (min(end, now) - max(since, start)).total_seconds() / duration) if duration > 0 else 1.0
        total += number(row["gpu_minutes"]) * fraction
    return total


def account_quota(account, ledger, ready=None, now=None):
    now = now or utcnow()
    k, c = account.kaggle, account.colab
    kg = spent_minutes(ledger["runs"], account.id, "kaggle", now)
    co = spent_minutes(ledger["runs"], account.id, "colab", now)
    until = ledger["cooldowns"].get(account.id)
    cooling = bool(until and timestamp(until) > now)
    active = [row for row in ledger["runs"] if row["account_id"] == account.id
              and row.get("status") == "running" and timestamp(row["reserved_until"]) > now]
    reserved = defaultdict(float)
    for row in active:
        reserved[row["backend"]] += number(row["gpu_minutes"])
    ready = ready or {}
    return {"account_id": account.id, "colab_auth_ready": bool(ready.get("colab_auth_ready")),
            "kaggle_key_ready": bool(ready.get("kaggle_key_ready")), "busy": bool(active),
            "busy_backends": sorted({row["backend"] for row in active}),
            "kaggle": {"enabled": k.enabled, "used_hours": kg / 60,
                       "available_hours": max(0, k.weekly_gpu_budget_hours - k.safety_reserve_hours
                                              - (kg + reserved["kaggle"]) / 60),
                       "budget_hours": k.weekly_gpu_budget_hours, "reserve_hours": k.safety_reserve_hours},
            "colab": {"enabled": c.enabled, "used_minutes": co,
                      "available_minutes": max(0, c.daily_gpu_budget_minutes - co - reserved["colab"]),
                      "budget_minutes": c.daily_gpu_budget_minutes,
                      "cooldown": cooling, "cooldown_until": until if cooling else None}}


def task_units(task):
    return len(task["chunks"]) * int(task["takes"])


def historical_rate(ledger, backend, account_id=None):
    rates = [(number(r.get("avg_sec_per_unit") or r["avg_sec_per_take"], positive=True),
              min(200, r.get("synthesis_units", r["takes_done"])))
             for r in ledger.get("runs", [])[-100:] if r["backend"] == backend and r["status"] == "complete"
             and (account_id is None or r["account_id"] == account_id)
             and r.get("takes_done", 0) and r.get("avg_sec_per_take", 0) > 0]
    weight = sum(count for _, count in rates)
    if weight:
        return sum(rate * count for rate, count in rates) / weight
    return historical_rate(ledger, backend) if account_id is not None else RATES[backend][1]


def estimate_job(tasks, backend, *, ledger=None, account_id=None, uploads=None, cached=(), base_ready=False):
    """合成量按分块计；额度按账号的 VM 分钟计，Kaggle 双卡折算已包含在速率中。"""
    startup, _, switch = RATES[backend]
    if backend == "kaggle" and base_ready:
        startup = 30
    rate = historical_rate(ledger or {}, backend, account_id)
    roles = {t["character"] for t in tasks}
    upload_mb = 0 if backend == "local" else sum((uploads or {}).get(c, 0) for c in roles.difference(cached))
    transfer = upload_mb / 10
    units = sum(map(task_units, tasks))
    synthesis = units * rate + len(roles) * switch
    startup = startup if units else 0
    return {"lines": len(tasks), "takes": sum(t["takes"] for t in tasks), "synthesis_units": units,
            "upload_mb": upload_mb, "startup_seconds": startup, "transfer_seconds": transfer, "synthesis_seconds": synthesis,
            "gpu_minutes": (startup + synthesis + (transfer if backend == "colab" else 0)) / 60,
            "wall_seconds": startup + synthesis + transfer, "seconds_per_unit": rate}


def plan_shards(tasks, accounts, ledger, readiness, *, backend="auto", parallel=None,
                uploads=None, cache=None, dry_run=False):
    now = utcnow()
    quotas = {a.id: account_quota(a, ledger, readiness.get(a.id), now) for a in accounts}
    estimates = {b: estimate_job(tasks, b, ledger=ledger, uploads=uploads) for b in RATES}
    result = {"comparison": estimates, "quotas": list(quotas.values()), "shards": [], "reason": ""}
    def local(reason):
        result["reason"] = reason
        result["wall_seconds"] = estimates["local"]["wall_seconds"]
        if tasks:
            result["shards"] = [{"backend": "local", "account_id": None, "line_ids": [t["id"] for t in tasks],
                                 "characters": sorted({t["character"] for t in tasks}), "estimate": estimates["local"]}]
        return result
    if not tasks:
        result.update(reason="无需合成", wall_seconds=0)
        return result
    if backend == "local" or (backend == "auto" and parallel is None and estimates["local"]["takes"] <= 35):
        return local("本机估算")
    roles = defaultdict(list)
    for task in tasks:
        roles[task["character"]].append(task)
    ordered = sorted(roles, key=lambda role: (-sum(map(task_units, roles[role])), role))
    choices = []
    for a in accounts:
        q = quotas[a.id]
        for name, auth in (("kaggle", "kaggle_key_ready"), ("colab", "colab_auth_ready")):
            window = q[name]
            if (backend not in ("auto", name) or not window["enabled"] or (not q[auth] and not dry_run)
                    or name in q["busy_backends"] or window.get("cooldown")):
                continue
            remaining = window["available_hours"] * 60 if name == "kaggle" else window["available_minutes"]
            ceiling = (window["budget_hours"] * 60 if name == "kaggle" else window["budget_minutes"])
            if remaining:
                choices.append((name, a.id, remaining, ceiling))
    choices.sort(key=lambda c: (c[0] != "kaggle", -c[2], c[1]))
    limit = min(len(roles), len(accounts))
    target = min(limit, parallel or (limit if estimates["colab"]["wall_seconds"] > 45 * 60 else 1))

    def estimate(lines, route):
        name, account_id, *_ = route
        cached = (cache or {}).get((name, account_id), ())
        base_ready = readiness.get(account_id, {}).get("kaggle_base_ready", False)
        if isinstance(cached, dict):
            return estimate_job(lines, name, ledger=ledger, account_id=account_id, uploads=cached, base_ready=base_ready)
        return estimate_job(lines, name, ledger=ledger, account_id=account_id, uploads=uploads, cached=cached,
                            base_ready=base_ready)

    def distribute(routes):
        # 放入预计最早完成且额度够的一组。贪心遇到容量碎片时用有限回溯修正。
        buckets = [[] for _ in routes]
        failed = set()
        attempts = 0
        def place(index):
            nonlocal attempts
            if index == len(ordered):
                return all(buckets)
            attempts += 1
            if attempts > 10000:
                return False
            state = (index, tuple(tuple(group) for group in buckets))
            if state in failed:
                return False
            candidates = []
            for i, route in enumerate(routes):
                group = buckets[i] + [ordered[index]]
                cost = estimate([t for role in group for t in roles[role]], route)
                if cost["gpu_minutes"] <= route[2] + 1e-9:
                    candidates.append((cost["wall_seconds"], i))
            for _, i in sorted(candidates):
                buckets[i].append(ordered[index])
                if place(index + 1):
                    return True
                buckets[i].pop()
            failed.add(state)
            return False
        return buckets if place(0) else None

    # 优先满足并发目标，先尝试全 Kaggle，再混合或回退；避免一个账号同时跑两个后端。
    counts = [target] if parallel is not None else list(range(target, limit + 1)) + list(range(target - 1, 0, -1))
    if parallel is not None:
        counts += list(range(target - 1, 0, -1))
    for size in counts:
        routes_list = [group for group in combinations(choices, size) if len({c[1] for c in group}) == size]
        routes_list.sort(key=lambda group: sum(c[0] == "colab" for c in group))
        for routes in routes_list:
            groups = distribute(routes)
            if groups is None:
                continue
            for route, group in zip(routes, groups):
                lines = [t for role in group for t in roles[role]]
                cost = estimate(lines, route)
                name, account_id, available, budget = route
                result["shards"].append({"backend": name, "account_id": account_id, "characters": sorted(group),
                    "line_ids": [t["id"] for t in lines], "estimate": cost,
                    "remaining_percent": round(max(0, available - cost["gpu_minutes"]) / budget * 100, 2)})
            result["wall_seconds"] = max(s["estimate"]["wall_seconds"] for s in result["shards"])
            return result
    if backend == "auto":
        return local("云端账号未就绪或可用额度不足")
    result.update(reason="指定后端没有可容纳分片的账号", wall_seconds=0)
    return result


def reserve_run(path, account, shard, job_id, *, now=None):
    now = now or utcnow()
    backend, estimate = shard["backend"], shard["estimate"]
    def update(data):
        existing = next((row for row in reversed(data["runs"])
                         if row["account_id"] == account.id and row["backend"] == backend
                         and row["job_id"] == job_id and row.get("shard_id") == shard["shard_id"]
                         and row["status"] == "running"), None)
        if existing is not None:
            existing["reserved_until"] = (now + timedelta(hours=13)).isoformat()
            return dict(existing)
        quota = account_quota(account, data, now=now)
        window = quota[backend]
        available = window["available_hours"] * 60 if backend == "kaggle" else window["available_minutes"]
        if backend in quota["busy_backends"] or window.get("cooldown") or estimate["gpu_minutes"] > available + 1e-9:
            raise CloudError(f"{account.id} {backend} 当前额度不足、冷却中或已有作业")
        row = {"job_id": job_id, "shard_id": shard["shard_id"], "account_id": account.id,
               "backend": backend, "started_at": now.isoformat(), "ended_at": None,
               "reserved_until": (now + timedelta(hours=13)).isoformat(),
               "gpu_minutes": estimate["gpu_minutes"], "lines_done": 0, "takes_done": 0,
               "status": "running", "avg_sec_per_take": None}
        data["runs"].append(row)
        return dict(row)
    return update_ledger(path, update)


def finish_run(path, reservation, *, status, gpu_minutes, records=(), synthesis_seconds=0,
               synthesis_units=0, started_at=None, ended_at=None):
    def update(data):
        row = next(r for r in data["runs"] if all(r[k] == reservation[k] for k in
                   ("job_id", "shard_id", "account_id", "started_at")))
        row.setdefault("submitted_at", row["started_at"])
        row.update(started_at=(started_at or timestamp(row["started_at"])).isoformat(),
                   ended_at=(ended_at or utcnow()).isoformat(), status=status,
                   gpu_minutes=number(gpu_minutes), lines_done=len({r["line_id"] for r in records}),
                   takes_done=len(records), synthesis_units=synthesis_units,
                   avg_sec_per_take=synthesis_seconds / len(records) if records and synthesis_units else None,
                   avg_sec_per_unit=synthesis_seconds / synthesis_units if synthesis_units else None)
        row.pop("reserved_until", None)
    update_ledger(path, update)
