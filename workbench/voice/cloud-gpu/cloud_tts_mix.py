"""Local-first speech queue with two speculative g1 GPU candidates."""
from __future__ import annotations

from collections import defaultdict, deque
from concurrent.futures import Future, ThreadPoolExecutor
from io import BytesIO
import json
import os
from queue import Queue, Empty
from threading import Event
import re
import shutil
import subprocess
import sys
import time
import urllib.request

from cloud_tts_quota import (CloudError, ROOT, account_quota, atomic_json, atomic_write,
                             estimate_job, file_lock, read_json, task_units)
from cloud_tts_worker import spec_hash, join_audio, sha256_file, trim_wav_bounds, wav_duration, wav_name


def duration(value):
    match = re.fullmatch(r"([0-9]+)([smh]?)", value)
    if not match or int(match[1]) <= 0:
        raise ValueError("invalid timeout")
    return int(match[1]) * {"": 1, "s": 1, "m": 60, "h": 3600}[match[2]]


def mix_plan(tasks, accounts, ledger, readiness, *, cache=None, dry_run=False,
             timeout=2400, batch=20, margin=2):
    if batch < 1 or margin < 0 or timeout <= 0:
        raise CloudError("批量和排队时限必须为正，会合余量不能为负")
    account = next((a for a in accounts if a.id == "g1"), None)
    if not account:
        raise CloudError("mix 仅支持 g1")
    info = readiness.get("g1", {})
    quota = account_quota(account, ledger, info)
    history = {"runs": [r for r in ledger["runs"] if r["account_id"] == "g1"]}
    comparison, shards, skipped = {}, [], {}
    for name in ("local", "kaggle", "colab"):
        cost = comparison[name] = estimate_job(tasks, name, ledger=history, account_id="g1",
            uploads=(cache or {}).get((name, "g1")), base_ready=info.get("kaggle_base_ready"))
        if name == "local":
            cost["synthesis_seconds"] = cost["wall_seconds"] = cost["synthesis_units"] * cost["seconds_per_unit"]
            cost["gpu_minutes"] = cost["wall_seconds"] / 60
        else:
            window = quota[name]
            minutes = window["available_hours"] * 60 if name == "kaggle" else window["available_minutes"]
            auth = "kaggle_key_ready" if name == "kaggle" else "colab_auth_ready"
            if not window["enabled"] or not (dry_run or quota[auth]):
                skipped[name] = "未启用或授权未就绪"
            elif name in quota["busy_backends"] or window.get("cooldown"):
                skipped[name] = "忙碌或冷却中"
            elif minutes < cost["gpu_minutes"]:
                skipped[name] = "预算不足"
            if name in skipped:
                continue
        order = tasks if name == "local" else list(reversed(tasks))
        if tasks:
            shards.append(dict(backend=name, account_id=None if name == "local" else "g1",
                               line_ids=[t["id"] for t in order], estimate=cost,
                               characters=sorted({t["character"] for t in tasks})))
    plan = dict(mix=True, comparison=comparison, quotas=[quota], skipped=skipped, shards=shards,
                queue_timeout=timeout, colab_batch=batch, meeting_margin=margin,
                reason="；".join(f"g1 {k} 已放弃（{v}）" for k, v in skipped.items()),
                wall_seconds=comparison["local"]["wall_seconds"])
    plan["scenarios"] = timeline(plan, tasks)
    return plan


def half_by_role(tail):
    """Give Colab half of the unclaimed lines. Preserve tail order within that share."""
    groups = defaultdict(list)
    for t in tail:
        groups[t["character"]].append(t["id"])
    left, chosen = (len(tail) + 1) // 2, set()
    for group in groups.values():
        if len(group) <= left:
            chosen.update(group)
            left -= len(group)
    if left:
        chosen.update(next(group for group in groups.values() if group[0] not in chosen)[:left])
    return chosen


class Dispatch:
    """Only the event loop mutates these claims. Kaggle's submitted spec is immutable."""
    def __init__(self, plan, tasks, done):
        self.plan, self.tasks, self.done = plan, tasks, done
        self.by_id = {t["id"]: t for t in tasks}
        self.keys = take_keys(tasks)
        self.local = None
        self.batch = set()
        self.share = None
        self.kaggle_start = None
        self.kaggle_done = 0
        self.kaggle_tasks = list(reversed(tasks))
        self.meeting = False

    def remaining(self):
        return [t for t in self.tasks if t["id"] not in self.batch and
                (not self.local or t["id"] != self.local[0]) and
                any((t["id"], i) not in self.done for i in range(1, t["takes"] + 1))]

    def split(self, now=None):
        if self.share is None:
            covered = self.covered(self.kaggle_start if now is None else now)
            available = [t for t in reversed(self.remaining()) if t["id"] not in covered]
            self.share = half_by_role(available)

    def covered(self, now):
        if self.kaggle_start is None:
            return set()
        rate = self.plan["comparison"]["kaggle"]["seconds_per_unit"]
        units = max(0, now - self.kaggle_start) / rate
        covered = set()
        takes = 0
        for t in self.kaggle_tasks:
            takes += t["takes"]
            if units < task_units(t) and takes > self.kaggle_done:
                break
            units -= task_units(t)
            covered.add(t["id"])
        return covered

    def next_local(self, now):
        candidate = next((k for k in self.keys if k not in self.done and k[0] not in self.batch
                          and k[0] not in (self.share or ())), None)
        if candidate and self.kaggle_start is not None:
            free = [t for t in self.remaining() if t["id"] not in (self.share or ())]
            covered = self.covered(now)
            if candidate[0] in covered or sum(t["id"] not in covered for t in free) <= self.plan["meeting_margin"]:
                self.meeting = True
                return None
        self.meeting = False
        self.local = candidate
        return candidate

    def next_batch(self, now):
        covered = self.covered(now)
        tail = [t for t in reversed(self.remaining()) if t["id"] not in covered
                and (self.share is None or t["id"] in self.share)
                and all((t["id"], i) not in self.done for i in range(1, t["takes"] + 1))]
        selected = tail[:self.plan["colab_batch"]]
        self.batch = {t["id"] for t in selected}
        return selected


def timeline(plan, tasks):
    # Arrival times mean first inference, so startup and upload are already included.
    rates = {name: cost["seconds_per_unit"] for name, cost in plan["comparison"].items()}
    units = sum(map(task_units, tasks))
    results = {}
    for name, k, c in (("local", None, None), ("kaggle10", 600, None),
                       ("kaggle30", 1800, None), ("colab5", None, 300), ("timeout", None, None)):
        done = set()
        race = Dispatch(plan, tasks, done)
        now, local, batch = 0, set(), []
        inf = float("inf")
        k = k if k and k < plan["queue_timeout"] else inf
        c = c if c and c < plan["queue_timeout"] else inf
        local_end = batch_end = inf
        while len(done) < len(race.keys) or batch or race.local:
            if now == local_end:
                done.add(race.local)
                local.add(race.local[0])
                race.local, local_end = None, inf
            if now == batch_end:
                done.update(take_keys(batch))
                batch, batch_end = [], inf
                race.batch.clear()
                c = now
            if now == k:
                race.kaggle_start = now
                k = inf
            if now == c:
                batch = race.next_batch(now)
                if batch:
                    batch_end = now + sum(map(task_units, batch)) * rates["colab"]
                c = inf
            if not race.local and race.next_local(now):
                local_end = now + len(race.by_id[race.local[0]]["chunks"]) * rates["local"]
            if race.kaggle_start is not None and not race.local:
                now = max(now, race.kaggle_start + units * rates["kaggle"])
                break
            if not race.local and not batch:
                break
            now = min(local_end, batch_end, k, c)
        results[name] = dict(seconds=round(now, 2), local_lines=len(local),
                             duplicates=len(local) if race.kaggle_start is not None else 0)
    return results


def local_take(task, take, refs, path):
    """Use the same resolved voices, chunks, PCM and trim as the remote job."""
    ensure_local()
    import soundfile as sf
    parts = []
    for i, chunk in enumerate(task["chunks"]):
        params = dict(num_steps=task["steps"], cfg_scale_text=2.6, cfg_scale_caption=task["cfgCaption"],
                      cfg_scale_speaker=task["cfgSpeaker"], cfg_guidance_mode="independent", deess=.5,
                      seed=task["seed"] + (take - 1) * 101 + i * 7, use_voice_defaults=False)
        if task["caption"] is not None:
            params["caption"] = task["caption"]
        if task.get("durationScale"):
            params["duration_scale"] = task["durationScale"]
        if task["no_ref"]:
            params["no_ref"] = True
        else:
            params["ref_wavs"] = [str(refs[key].path) for key in task["refs"]]
        body = dict(model="irodori-tts", input=chunk, voice=task["voice"], response_format="wav",
                    speed=1., irodori=params)
        req = urllib.request.Request("http://127.0.0.1:8088/v1/audio/speech", json.dumps(body).encode(),
                                     {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as response:
            y, sr = sf.read(BytesIO(response.read()))
        if sr != 48000:
            raise CloudError("本机采样率无效")
        parts.append(trim_wav_bounds(y, sr))
    path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(path, join_audio(parts), sr, subtype="PCM_16")
    wav_duration(path)
    return path


def take_keys(tasks):
    return [(t["id"], k) for t in tasks for k in range(1, t["takes"] + 1)]


class Arrivals:
    """Serialize committed candidates and remember the original take across restarts."""
    def __init__(self, root, plan, tasks, force):
        self.root, self.project, self.job = root, plan["project"], plan["job_id"]
        self.audio = root / "work/audio"
        self.path = root / "work/fish-v10" / f"{self.project}-lora.json"
        self.lock = self.path.with_suffix(".cloud-tts.lock")
        self.tasks, self.force = {t["id"]: t for t in tasks}, force
        self.done, self.pending = set(), deque()
        self.seen = set()
        self.cloud_audits = 0
        self.fallbacks = 0
        self.duplicates = set()
        for lid, row in read_json(self.path, {}).items():
            if lid not in self.tasks:
                continue
            for item in row.get("mixTakes", []):
                if item["job"] != self.job:
                    continue
                path = self.audio / item["file"]
                if path.is_file() and sha256_file(path) == item["sha256"]:
                    self.register(lid, item)

    def register(self, lid, item):
        if (lid, item["take"]) in self.done:
            self.duplicates.add(lid)
        self.done.add((lid, item["take"]))
        self.seen.add((lid, item["take"], item["source"], item["sha256"]))
        if item["audit"]["passed"] is None:
            self.pending.append((lid, item["file"]))
            if item["source"] == "kaggle":
                self.fallbacks += 1
        elif item["audit"].get("qaHost") == "kaggle":
            self.cloud_audits += 1

    def accept(self, source, results):
        # results are already verified or freshly synthesized locally.
        added = []
        with file_lock(self.lock):
            table = read_json(self.path, {})
            for (lid, take), path, audit in results:
                task = self.tasks[lid]
                digest = sha256_file(path)
                if (lid, take, source, digest) in self.seen:
                    continue
                row = table.setdefault(lid, {})
                old = row.get("mixTakes", [])
                same = [r for r in old if r["job"] == self.job and (self.audio / r["file"]).is_file()]
                protected = not self.force and (row.get("audit") or {}).get("passed") is True
                index = take
                if (lid, take) in self.done or (self.audio / wav_name(self.project, lid, index)).exists():
                    index = task["takes"] + 1
                    while (self.audio / wav_name(self.project, lid, index)).exists():
                        index += 1
                name = wav_name(self.project, lid, index)
                with path.open("rb") as stream:
                    atomic_write(self.audio / name, lambda dst: shutil.copyfileobj(stream, dst), binary=True)
                if not (source == "kaggle" and isinstance(audit, dict) and type(audit.get("passed")) is bool
                        and audit.get("qaHost") == "kaggle" and isinstance(audit.get("issues"), list)
                        and isinstance(audit.get("similarity"), (float, int)) and isinstance(audit.get("transcript"), str)):
                    audit = dict(passed=None, similarity=0., transcript="", issues=[])
                item = dict(job=self.job, take=take, source=source, file=name, sha256=digest, audit=audit)
                if not protected and not same:
                    row.update(file=name, text=task["text"], speed=1., audit=audit,
                               request={k: task.get(k) for k in ("voice", "caption", "cfgCaption")})
                row.setdefault("mixTakes", []).append(item)
                added.append((lid, item))
            if added:
                atomic_json(self.path, table)
        for lid, item in added:
            self.register(lid, item)

    def audited(self, lid, name, audit):
        with file_lock(self.lock):
            table = read_json(self.path)
            row = table[lid]
            for item in row["mixTakes"]:
                if item["file"] == name and item["job"] == self.job:
                    item["audit"] = audit
            if row["file"] == name and row["audit"]["passed"] is None:
                row["audit"] = audit
            atomic_json(self.path, table)


def qa_allowed(synthesizing, available=None):
    if not synthesizing:
        return True
    if available is None:
        from gws import _memory
        available = _memory().get("availableBytes") or 0
    return available >= 4 * 1024**3


def local_audit(task, name):
    from gws import _port
    from produce_lora_film import call_qa
    from speech_review import lora_audit
    if not _port(7864):
        # Only called from a real run, after the memory gate. Never start 7863.
        with file_lock(ROOT / "work/cloud-tts/locks/qa-start.lock", wait=150):
            if not _port(7864):
                proc = subprocess.Popen([sys.executable, "-B", str(ROOT / "speech_qa_server.py")],
                    cwd=ROOT, env=dict(os.environ, SC_QA_DEVICE="cpu", NO_PROXY="127.0.0.1,localhost"),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                deadline = time.monotonic() + 120
                while not _port(7864):
                    if proc.poll() is not None or time.monotonic() >= deadline:
                        raise CloudError("本机 QA 未就绪")
                    time.sleep(.5)
    qa = call_qa(name, task.get("expected", task["text"]), task["text"])
    if qa.get("warning"):
        raise CloudError("本机 QA 无响应")
    return lora_audit(qa, "local")



class Candidate:
    """Thread-safe boundary between a blocking platform CLI and the coordinator."""
    def __init__(self, name, timeout, events=None, *, clock=time.monotonic):
        self.name, self.clock, self.events = name, clock, events
        self.submitted = clock()
        self.deadline = self.submitted + timeout
        self.stage, self.start, self.end = "prepare", None, None
        self.reason, self.released = "", None
        self.cancel_time = None
        self.cancelled = Event()
        self.counts = {}
        self.received, self.target = 0, 0
        self.gpu_minutes = 0

    def cancel(self, reason):
        if not self.reason:
            self.reason = reason
            self.cancel_time = self.clock()
        self.cancelled.set()

    def check(self):
        if self.start is None and self.clock() >= self.deadline:
            self.cancel("排队超时")
        if self.cancelled.is_set():
            raise CloudError(self.reason)

    def limit(self, seconds):
        self.check()
        return seconds if self.start is not None else max(.01, min(seconds, self.deadline - self.clock()))

    def pause(self, seconds):
        self.cancelled.wait(self.limit(seconds))
        self.check()

    def started(self):
        if self.start is None and not self.reason and self.clock() < self.deadline:
            self.start = self.clock()
            if self.events is not None:
                self.events.put(("start", self.name))

    def progress(self, log):
        for gpu, done in re.findall(r"SC_PROGRESS gpu=(\d+) done=(\d+)", log):
            self.counts[gpu] = max(self.counts.get(gpu, 0), int(done))

    def ask(self, action, value=None):
        self.check()
        reply = Future()
        self.events.put((action, (reply, value)))
        while not reply.done():
            self.check()
            try:
                return reply.result(timeout=.5)
            except TimeoutError:
                continue
        return reply.result()

    def request_batch(self):
        return self.ask("batch")

    def deliver(self, directory, result):
        self.ask("deliver", (directory, result))

    def receipt(self):
        end = self.end if self.end is not None else self.clock()
        stop = self.cancel_time if self.cancel_time is not None else end
        wait = (self.start if self.start is not None else min(stop, self.deadline)) - self.submitted
        state = "已放弃" if self.reason else "已完成" if self.end is not None else (
            "已接手" if self.start is not None else "排队中")
        return dict(account="g1", backend=self.name, state=state, stage=self.stage,
                    reason_code="queue-timeout" if self.reason == "排队超时" else self.reason,
                    wait_seconds=round(wait, 2), received=self.received, reason=self.reason,
                    release_confirmed=self.released, gpu_minutes=round(self.gpu_minutes, 3))


def ensure_local():
    """Start only when an actual local take is requested. Leave user services alone."""
    from gws import _port
    if _port(8088):
        return
    work = ROOT / "work"
    with file_lock(work / "cloud-tts/locks/local-start.lock", wait=300):
        if _port(8088):
            return
        (work / "tmp").mkdir(parents=True, exist_ok=True)
        env = dict(os.environ, HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1",
                   NO_PROXY="127.0.0.1,localhost", PYTHONUTF8="1")
        env.pop("CUDA_VISIBLE_DEVICES", None)
        for key, folder in (("TEMP", "tmp"), ("TMP", "tmp"), ("HF_HOME", "huggingface"),
                            ("TORCH_HOME", "torch"), ("XDG_CACHE_HOME", "cache"),
                            ("TRITON_CACHE_DIR", "triton")):
            env[key] = str(work / folder)
        proc = subprocess.Popen([sys.executable,
                                 "-B", str(ROOT / "voice/local/irodori_lora_server.py")],
            env=env, cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        deadline = time.monotonic() + 300
        while not _port(8088):
            if proc.poll() is not None or time.monotonic() >= deadline:
                raise CloudError("8088 启动失败")
            time.sleep(.5)


def heartbeat(race, controls, count, seconds, pending, now):
    total = len(race.keys)
    rate = seconds / count if count else race.plan["comparison"]["local"]["seconds_per_unit"]
    eta = max(0, total - len(race.done)) * rate
    fields = [f"本机 {count}/{total} {rate:.1f}s/条" + (" 等回传" if race.meeting else "")]
    for name in ("kaggle", "colab"):
        ctl = controls.get(name)
        if not ctl:
            fields.append(f"g1/{name} 已放弃 0/0")
            continue
        row = ctl.receipt()
        progress = ctl.received if ctl.end is not None else ctl.received + sum(ctl.counts.values())
        fields.append(f"g1/{name} {row['state']} 等{row['wait_seconds']/60:.1f}m {progress}/{ctl.target}")
        if ctl.end is None and ctl.start is not None and not ctl.reason:
            cost = race.plan["comparison"][name]
            if name == "kaggle":
                eta = max(0, cost["synthesis_seconds"] - (now - ctl.start))
            elif race.kaggle_start is None:
                eta /= 1 + rate / cost["seconds_per_unit"]
    print(" · ".join(fields) + f" · QA 排队 {pending} · 预计合成还需 {eta/60:.1f} min", flush=True)


def aggregate_batches(batches):
    cards = defaultdict(list)
    for batch in batches:
        for card in batch.get("gpu_stats", []):
            cards[card["gpu"]].append(card)
    stats = []
    for group in cards.values():
        row = dict(max(group, key=lambda g: g["peak_vram_gib"]))
        samples = sum(g.get("util_samples", 0) for g in group)
        if samples:
            row["avg_gpu_util_pct"] = round(sum((g.get("avg_gpu_util_pct") or 0) *
                g.get("util_samples", 0) for g in group) / samples, 1)
            row["max_gpu_util_pct"] = max(g.get("max_gpu_util_pct") or 0 for g in group)
        row["batch_max"] = max(g.get("batch_max", 1) for g in group)
        row["takes_done"] = sum(g.get("takes_done", 0) for g in group)
        row["sec_per_take"] = sum(g.get("active_seconds", 0) for g in group) / max(1, row["takes_done"])
        stats.append(row)
    return dict(gpu_stats=stats, records=[r for b in batches for r in b["records"]],
                run_seconds=sum(b["run_seconds"] for b in batches))


def run_mix(plan, tasks, job, accounts, adapters, refs, work, catalog, force, *,
            root=ROOT, clock=time.monotonic):
    from cloud_tts import run_one, task_spec, show_run_report
    from cloud_tts_backends import kaggle_control
    shards = {s["backend"]: s for s in plan["shards"]}
    if plan["dry_run"]:
        for name, shard in shards.items():
            if name != "local":
                run_one(accounts["g1"], plan, shard, task_spec(plan, shard, tasks),
                        job / shard["shard_id"], adapters, refs, work=work, catalog=catalog, dry_run=True)
            print(f"{shard['shard_id']} {name} 离线清单就绪")
        return 0

    store = Arrivals(root, plan, tasks, force)
    race = Dispatch(plan, tasks, store.done)
    events, controls, manifests = Queue(), {}, {}
    active = set()
    start = clock()
    local_started = start
    synth_finished = None
    beat = start + 60
    local_count, local_seconds, local_failed = 0, 0., False
    qa_key, qa_failed, batch_no = None, False, 0
    cloud_shards = []
    colab_records = []
    pool = ThreadPoolExecutor(max_workers=4)

    def run_cloud(*args, control, **kwargs):
        token = kaggle_control.set(control if control.name == "kaggle" else None)
        try:
            return run_one(*args, control=control, **kwargs)
        finally:
            kaggle_control.reset(token)

    def submit(name, fn, *args, **kwargs):
        future = pool.submit(fn, *args, **kwargs)
        future.add_done_callback(lambda f: events.put((name, f)))

    def schedule_local():
        nonlocal local_started
        if local_failed or race.local:
            return
        if qa_key and not qa_allowed(True):
            return
        key = race.next_local(clock())
        if key:
            local_started = clock()
            lid, take = key
            path = job / shards["local"]["shard_id"] / wav_name(plan["project"], lid, take)
            submit("local", local_take, race.by_id[lid], take, refs, path)

    def commit(name, directory, manifest):
        from cloud_tts_worker import verified_record, expected_outputs
        spec = read_json(directory.parent / "spec.json")
        fingerprint = spec_hash(spec)
        expected = expected_outputs(spec)
        if manifest["spec_sha256"] != fingerprint or any(
                not verified_record(r, directory, expected, fingerprint) for r in manifest["records"]):
            raise CloudError("分片校验失败")
        store.accept(name, [((r["line_id"], r["take"]), directory / r["filename"], r.get("audit"))
                            for r in manifest["records"]])
        controls[name].received += len(manifest["records"])

    def handle_claim(action, value):
        nonlocal batch_no
        if action == "snapshot":
            race.kaggle_tasks = [t for t in reversed(tasks) if any((t["id"], k) not in store.done
                                 for k in range(1, t["takes"] + 1))]
            return race.kaggle_tasks
        if action == "deliver":
            folder, result = value
            commit("colab", folder, result)
            colab_records.append(result)
            controls["colab"].counts.clear()
            race.batch.clear()
            print(f"g1 Colab 第 {batch_no} 批已校验并回写 {len(result['records'])} 条", flush=True)
            return
        if race.kaggle_start is not None:
            race.split(clock())
        selected = race.next_batch(clock())
        if selected:
            batch_no += 1
            sid = f"b{batch_no:04d}-{spec_hash(selected)[:12]}"
            shard = dict(shards["colab"], line_ids=[t["id"] for t in selected], shard_id=sid)
            controls["colab"].target = controls["colab"].received + len(take_keys(selected))
            return task_spec(plan, shard, selected)

    def finish_cloud(name, future):
        active.remove(name)
        ctl, shard = controls[name], shards[name]
        sid = shard["shard_id"]
        folder = job / sid / "candidate" / "verified"
        manifest = None
        if name == "kaggle":
            if not future.exception():
                manifest = future.result()
            elif (folder / "manifest.json").exists():
                manifest = read_json(folder / "manifest.json")
            if manifest:
                try:
                    commit(name, folder, manifest)
                except (OSError, ValueError, KeyError, CloudError):
                    ctl.cancel("校验失败")
                    manifest = None
            race.kaggle_start = None
            race.share = None
        else:
            if colab_records:
                manifest = aggregate_batches(colab_records)
            race.batch.clear()
            race.share = None
        if manifest:
            manifests[sid] = manifest
        if future.exception() and not ctl.reason:
            from cloud_tts_backends import CommandError
            exc = future.exception()
            ctl.cancel("部分完成" if manifest else (exc.reason if isinstance(exc, CommandError) else "执行失败"))
        if name == "colab":
            shard["estimate"] = dict(shard["estimate"], takes=ctl.target if batch_no else 0)
        ctl.end = clock()
        if ctl.start is None and ctl.received:
            ctl.start = max(ctl.submitted, ctl.end - manifest.get("run_seconds", 0))
        row = ctl.receipt()
        atomic_json(job / sid / "candidate.json", row)
        print(f"g1 {name} {row['state']} · 等待 {row['wait_seconds']/60:.2f} min · "
              f"{ctl.stage} {ctl.reason} · 已回写 {ctl.received} 条", flush=True)

    try:
        schedule_local()
        for name, shard in shards.items():
            if name == "local" or len(store.done) == len(race.keys):
                continue
            ctl = controls[name] = Candidate(name, plan["queue_timeout"], events, clock=clock)
            ctl.target = len(race.keys)
            active.add(name)
            cloud_shards.append(shard)
            submit(name, run_cloud, accounts["g1"], plan, shard, task_spec(plan, shard, tasks),
                   job / shard["shard_id"] / "candidate", adapters, refs, work=work, catalog=catalog,
                   dry_run=False, control=ctl)
        while True:
            now = clock()
            if synth_finished is None and len(store.done) == len(race.keys):
                synth_finished = now
            wake = beat
            for name in active:
                ctl = controls[name]
                if not ctl.reason and ctl.start is None:
                    if now >= ctl.deadline:
                        ctl.cancel("排队超时")
                    elif len(store.done) == len(race.keys):
                        ctl.cancel("本轮已完成")
                    else:
                        wake = min(wake, ctl.deadline)
            if "kaggle" in active:
                race.kaggle_done = sum(controls["kaggle"].counts.values())
            schedule_local()
            if not qa_key and store.pending and not qa_failed and qa_allowed(bool(race.local)):
                qa_key = store.pending.popleft()
                submit("qa", local_audit, race.by_id[qa_key[0]], qa_key[1])
            if not (active or race.local or qa_key):
                break
            if now >= beat:
                heartbeat(race, controls, local_count, local_seconds, len(store.pending), now)
                beat = now + 60
                wake = min(beat, wake if wake > now else beat)
            try:
                name, data = events.get(timeout=max(.01, wake-now))
            except Empty:
                continue
            if name == "start":
                if data == "kaggle":
                    race.kaggle_start = controls[data].start
                if all(n in active and controls[n].start is not None for n in ("kaggle", "colab")):
                    race.split(clock())
            elif name in ("snapshot", "batch", "deliver"):
                reply, value = data
                try:
                    reply.set_result(handle_claim(name, value))
                except Exception as exc:
                    reply.set_exception(exc)
            elif name == "local":
                local_seconds += clock() - local_started
                if data.exception():
                    local_failed = True
                    print("8088 合成失败，未完成项保留在队列中", flush=True)
                else:
                    store.accept("local", [(race.local, data.result(), None)])
                    local_count += 1
                race.local = None
            elif name == "qa":
                if data.exception():
                    qa_failed = True
                    store.pending.appendleft(qa_key)
                else:
                    store.audited(*qa_key, data.result())
                qa_key = None
            else:
                finish_cloud(name, data)
    finally:
        for name in active:
            controls[name].cancel("调度中断")
        pool.shutdown(wait=True, cancel_futures=True)

    elapsed = clock() - start
    missing = set(race.keys) - store.done
    pending = len(store.pending)
    baseline = plan["scenarios"]["local"]["seconds"]
    synth_elapsed = (synth_finished if synth_finished is not None else clock()) - start
    saved = baseline - synth_elapsed if not missing else None
    fallback = f"回退 · Kaggle 有 {store.fallbacks} 条缺有效自检，已排入本机 QA" if store.fallbacks else ""
    if qa_failed:
        fallback += f" 本机 QA 不可用，保留 {pending} 条待自检"
    print(fallback.strip() or "none")
    show_run_report(dict(plan, shards=cloud_shards), manifests, list(accounts.values()), work, work)
    rows = {name: c.receipt() for name, c in controls.items()}
    for name, why in plan["skipped"].items():
        rows[name] = dict(state="已放弃", wait_seconds=0, reason=why)
    for name, row in rows.items():
        print(f"g1 {name} {row['state']} · 等待 {row['wait_seconds']/60:.2f} min · "
              f"{row.get('stage','')} {row['reason']}" +
              (" · 释放未确认" if row.get("release_confirmed") is False else ""))
    summary = dict(total=len(race.keys), completed=len(store.done), pending_qa=pending,
                   cloud_qa=store.cloud_audits, fallback=store.fallbacks, duplicate_lines=len(store.duplicates),
                   local_count=local_count, local_seconds=local_seconds, wall_seconds=elapsed,
                   synthesis_seconds=synth_elapsed, saved_seconds=saved, candidates=rows)
    atomic_json(job / "mix-summary.json", summary)
    saving = f"{saved/60:+.2f} min" if saved is not None else "未完成"
    print(f"mix {len(store.done)}/{len(race.keys)} · 墙钟 {elapsed/60:.2f} min · "
          f"本机 {local_count} 条 {local_seconds/60:.2f} min · 重复 {len(store.duplicates)} 句 · "
          f"Kaggle 自检 {store.cloud_audits} · 待自检 {pending} · 合成 {synth_elapsed/60:.2f} min · 相对纯本机估计节省 {saving}")
    return 1 if missing or pending or any(c.released is False for c in controls.values()) else 0
