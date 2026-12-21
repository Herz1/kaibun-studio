"""云端 Irodori 配音总控，离线规划、运行、校验与结果表回写。"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from uuid import uuid4
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "local"))

import cloud_tts_backends as backends
from cloud_tts_quota import (ACCOUNT_IDS, EXTRA_PACK, LORA_PACKS, ROOT, WORK, CloudError, account_quota, atomic_json, atomic_write,
    estimate_job, file_lock, finish_run, load_accounts, mark_cooldown, plan_shards, read_json, read_ledger, reserve_run,
    lora_pack, safe_id, task_packs, timestamp)
from cloud_tts_mix import Candidate, duration, mix_plan, run_mix
from cloud_tts_worker import BASE_SLUG, expected_outputs, sha256_file, spec_hash, split_text, validate_spec

EMAIL = re.compile(r"[\w.+-]+@[\w.-]+\.[a-zA-Z]{2,}")
PRODUCER = {"producer", "producer-nref", "producer-nlow", "producer-nmid"}


class PrivateParser(argparse.ArgumentParser):
    def error(self, _message):
        self.exit(2, "cloud-tts · 参数无效，请查看 --help\n")


def adapter_id(path):
    return safe_id(f"{path.parent.name}-{path.name}")


def voice_catalog():
    # 使用服务器的注册表与 resolver，不实例化引擎、不启动服务。
    from irodori_lora_server import LEGACY_VOICES, PACKS, load_voices
    return load_voices(PACKS, LEGACY_VOICES), PACKS, LEGACY_VOICES


def add_ref(path, refs, hash_cache):
    path = Path(path).resolve()
    if path.suffix.casefold() != ".wav" or not path.is_file():
        raise CloudError("参考音缺失或并非 WAV 文件")
    if path not in hash_cache:
        hash_cache[path] = sha256_file(path)
    digest = hash_cache[path]
    name = f"refs/{digest}.wav"
    refs[name] = backends.Asset(path, digest)
    return name


def catalog_pack(catalog, pack):
    snapshot, pack_root, _ = catalog
    registry, fallback, _ = snapshot
    adapters, refs, digests = {}, {}, {}
    for detail in registry["voices"].values():
        path = (pack_root / detail["lora_dir"]).resolve()
        character = detail.get("character", path.parent.name)
        aid = adapter_id(path)
        if lora_pack(character) != pack:
            continue
        adapters[aid] = path
        for value in detail["ref_wavs"]:
            add_ref(pack_root / value, refs, digests)
    if pack == "p1" and "producer-nlow" in fallback:
        for value in (fallback["producer-nlow"].ref_wavs or ())[:3]:
            add_ref(value, refs, digests)
    return adapters, refs


def build_tasks(project, captions=None, *, script=None, takes=1, root=ROOT, catalog=None, skip=()):
    from produce_lora_film import prep_irodori_text, resolve_explicit_voice
    from irodori_lora_server import legacy, resolve_voice

    catalog = catalog or voice_catalog()
    snapshot, pack_root, legacy_root = catalog
    registry = snapshot[0]
    if script:
        source = read_json(script)
        lines = source if isinstance(source, list) else source["lines"]
    else:
        source = read_json(Path(root) / "projects" / f"{safe_id(project)}.json")
        lines = (dict(line, scene=n) for n, scene in enumerate(source["scenes"], 1) for line in scene["lines"])
    configs = read_json(captions) if captions else None
    options_root = Path(captions or script or root).resolve()
    options_root = options_root.parent if not options_root.is_dir() else options_root
    tasks, adapters, refs, digests, adapter_versions = [], {}, {}, {}, {}
    for ordinal, line in enumerate(lines, 1):
        lid = safe_id(line["id"])
        text = line.get("text") or (line.get("ja") if script else "") or ""
        if (lid in skip or line.get("skipTts") or line.get("silentLine") or text.strip() in ("", "……")
                or (not script and (configs is None or lid not in configs))):
            continue
        config = (line | ((configs or {}).get(lid, {}))) if script else configs[lid]
        who = line.get("who") or line.get("speaker") or line.get("character") or ""
        voice = config.get("voice") or resolve_explicit_voice(who, line.get("emotion"), line.get("persona"))
        # 不把授权标识、邮箱或机器路径写入 spec 或合成输出。
        if not isinstance(voice, str) or EMAIL.search(text) or EMAIL.search(str(config.get("caption") or "")):
            raise CloudError(f"台词 {lid} 的合成文本或音色格式无效")
        spoken = prep_irodori_text(text, voice=voice)
        reference = config.get("ref_wavs", config.get("ref_wav"))
        if isinstance(reference, str):
            reference = [reference]
        overrides = {}
        if reference:
            overrides["ref_wavs"] = []
            for value in reference:
                path = (options_root / value).resolve()
                if not any(path.is_relative_to(allowed) for allowed in (options_root, pack_root, legacy_root)):
                    raise CloudError(f"台词 {lid} 的参考音不在授权输入目录")
                if path.suffix.casefold() != ".wav":
                    raise CloudError(f"台词 {lid} 的参考音必须为 WAV")
                overrides["ref_wavs"].append(str(path))
        if config.get("no_ref"):
            overrides = {"no_ref": True}
        if script:
            overrides.update({k: line[k] for k in ("emotion", "persona") if line.get(k)})
        try:
            request = legacy.SpeechRequest(model="irodori-tts", input=spoken, voice=voice, irodori=overrides)
            resolved, adapter, defaults = resolve_voice(request, snapshot, pack_root, legacy_root)
        except (ValueError, OSError):
            raise CloudError(f"台词 {lid} 的音色或参考音解析失败") from None
        if any(getattr(resolved, key, None) for key in ("ref_latent", "ref_latents", "ref_embed")):
            raise CloudError(f"台词 {lid} 需要可移植的 WAV 参考")
        resolved_id = safe_id(resolved.voice_id)
        aid = adapter_id(adapter) if adapter else None
        detail = registry["voices"].get(resolved_id, {})
        character = detail.get("character") or (adapter.parent.name if adapter else resolved_id)
        character = "producer" if character in PRODUCER else safe_id(character)
        if aid and aid not in adapters:
            adapters[aid] = adapter
            adapter_versions[aid] = spec_hash(backends.adapter_fingerprints({aid: adapter})[aid])
        row_refs = [] if resolved.no_ref else [add_ref(p, refs, digests) for p in
                    (resolved.ref_wavs or ((resolved.ref_wav,) if resolved.ref_wav else ()))]
        caption = config.get("caption")
        if caption is None:
            caption = defaults.get("caption") if resolved.no_ref or script else None
        tasks.append({"id": lid, "scene": line.get("scene", 1), "expected": text, "character": character, "voice": resolved_id, "adapter": aid,
            "adapter_version": adapter_versions.get(aid),
            "text": spoken, "chunks": split_text(spoken), "takes": int(config.get("takes", takes)) if script else takes,
            "seed": int(config.get("seed", 2026 + ordinal * 17)), "steps": int(config.get("steps", 40)),
            "caption": caption, "cfgCaption": float(config.get("cfgCaption", 1.8)),
            "cfgSpeaker": float(config.get("cfgSpeaker", 3.0)), "durationScale": config.get("durationScale"),
            "no_ref": bool(resolved.no_ref), "refs": row_refs})
    if tasks:
        validate_spec({"version": 1, "project": project, "job_id": "validation", "shard_id": "validation",
                       "tasks": tasks})
    return tasks, adapters, refs


def estimates_context(tasks, adapters, refs, accounts, work, *, colab_drive=False):
    int8_sizes = {name: backends.int8_upload_mb(path) for name, path in adapters.items()}
    sizes = ({name: backends.estimate_adapter_mb(path) for name, path in adapters.items()}
             if colab_drive else int8_sizes)
    versions = backends.adapter_fingerprints(adapters)
    uploads, roles = {}, {}
    for task in tasks:
        role = roles.setdefault(task["character"], {"adapters": set(), "refs": set()})
        if task.get("adapter"):
            role["adapters"].add(task["adapter"])
        role["refs"].update(task["refs"])
    for character, assets in roles.items():
        uploads[character] = (sum(sizes[key] for key in assets["adapters"])
                              + sum(refs[key].path.stat().st_size for key in assets["refs"]) / 1_000_000)
    caches = {}
    for account in accounts:
        for backend, weights in (("kaggle", int8_sizes), ("colab", sizes)):
            estimates = {}
            for role, assets in roles.items():
                pack = lora_pack(role) if backend == "kaggle" else None
                receipt = (backends.cache_receipt(work, backend, account, pack)
                           if not account.example and (backend == "kaggle" or colab_drive) else {})
                estimates[role] = sum(weights[key] for key in assets["adapters"]
                                      if versions[key] != receipt.get("adapters", {}).get(key))
                estimates[role] += sum(refs[key].path.stat().st_size for key in assets["refs"]
                                       if key not in receipt.get("refs", ())) / 1_000_000
            caches[backend, account.id] = estimates
    return uploads, caches


def show_quotas(quotas):
    print("账号  Colab OAuth  Kaggle Key  Kaggle 7日用 / 可用(h)  Colab 24h用 / 可用(min)  冷却")
    for q in quotas:
        k, c = q["kaggle"], q["colab"]
        print(f'{q["account_id"]}    {"就绪" if q["colab_auth_ready"] else "未就绪":<8}'
              f'{"就绪" if q["kaggle_key_ready"] else "未就绪":<8}'
              f'{k["used_hours"]:6.2f} / {k["available_hours"]:6.2f}        '
              f'{c["used_minutes"]:6.2f} / {c["available_minutes"]:6.2f}    '
              f'{c["cooldown_until"] or "无"}' + (" 运行中" if q["busy"] else ""))
        packs = k["packs"]
        extras = " · p7 就绪" if EXTRA_PACK in packs else ""
        print(f'      底座 {"就绪" if k["base_ready"] else "未就绪"} · '
              f'Packs: {",".join(pack for pack in packs if pack in LORA_PACKS) or "—"} '
              f'({sum(pack in LORA_PACKS for pack in packs)}/{len(LORA_PACKS)}){extras}')


def show_run_report(plan, shard_manifests, accounts, ledger_work, work):
    """每次云端 T4 运行结束统一汇报：进度、显存/GPU 使用率、本周剩余额度（使用时间）。"""
    total_expected = sum(s["estimate"]["takes"] for s in plan["shards"])
    total_done = sum(len(m.get("records", ())) for m in shard_manifests.values() if isinstance(m, dict))
    pct = (100.0 * total_done / total_expected) if total_expected else 100.0
    max_wall = max((float(m.get("run_seconds") or 0.0) for m in shard_manifests.values() if isinstance(m, dict)), default=0.0)
    print("\n=== 云端 GPU 运行汇报（进度 / 使用率 / 本周剩余额度）===")
    rate = f" · 等效 {max_wall / total_done:.1f}s/条 ({total_done / (max_wall / 60):.1f} 条/min)" if total_done and max_wall > 0 else ""
    if plan.get("mix"):
        print(f"云端回传 {total_done} 条 · 最长车道 {max_wall / 60:.2f} min{rate}")
    else:
        print(f"进度：{total_done}/{total_expected} 条（{pct:.1f}%）· 远端墙钟 {max_wall / 60:.2f} min{rate}")
    for shard in plan["shards"]:
        sid = shard["shard_id"]
        manifest = shard_manifests.get(sid) or {}
        nvme = float(manifest.get("stage_nvme_seconds") or 0.0)
        nvme_txt = f" · NVMe 预拷 {nvme:.1f}s" if nvme > 0 else ""
        recs = manifest.get("records") or ()
        print(f"分片 {sid}（{shard['account_id']} / {shard['backend']}）："
              f"{len(recs)}/{shard['estimate']['takes']} 条 · 耗时 {float(manifest.get('run_seconds') or 0.0) / 60:.2f} min{nvme_txt}")
        if plan.get("mix") and not manifest.get("gpu_stats"):
            print("  未收到 GPU 采样")
        for gs in manifest.get("gpu_stats") or ():
            util_txt = (f"算力均/峰 {gs['avg_gpu_util_pct']}%/{gs['max_gpu_util_pct']}%"
                        if gs.get("avg_gpu_util_pct") is not None else "算力采样 —")
            fp16_txt = f" · fp16回退 {gs['dit_fp16_fallbacks']}" if gs.get("dit_fp16_fallbacks") else ""
            print(f"  GPU{gs['gpu']}（{gs.get('name') or 'GPU'}）| {gs.get('mode') or '-'} | "
                  f"峰值显存 {gs['peak_vram_gib']:.2f}/{gs['total_vram_gib']:.2f} GiB ({gs['peak_vram_pct']:.1f}%) | "
                  f"{util_txt} | max_batch={gs.get('batch_max', 1)} | "
                  f"产出 {gs.get('takes_done', 0)} 条 ({gs.get('sec_per_take', 0):.1f}s/条){fp16_txt}")
    ledger = read_ledger(ledger_work / "ledger.json")
    used_ids = {s["account_id"] for s in plan["shards"] if s.get("account_id")}
    for account in accounts:
        if account.id not in used_ids and not plan.get("mix"):
            continue
        q = account_quota(account, ledger)
        k, c = q["kaggle"], q["colab"]
        k_cap = max(account.kaggle.weekly_gpu_budget_hours - account.kaggle.safety_reserve_hours, 0.01)
        k_rem_pct = 100.0 * k["available_hours"] / k_cap
        acct_min = sum(float((shard_manifests.get(s["shard_id"]) or {}).get("run_seconds") or 0.0) / 60.0
                       for s in plan["shards"] if s.get("account_id") == account.id)
        if plan.get("mix"):
            minutes = {backend: sum(r["gpu_minutes"] for r in ledger["runs"] if
                r["job_id"] == plan["job_id"] and r["account_id"] == account.id
                and r["backend"] == backend and r["status"] != "running") for backend in ("kaggle","colab")}
            acct_min = sum(minutes.values())
            print(f"本轮账本 · Kaggle {minutes['kaggle']:.2f} min · Colab {minutes['colab']:.2f} min")
        print(f"额度（{account.id}）：本轮实耗约 {acct_min:.2f} min | "
              f"Kaggle 本周已用 {k['used_hours']:.2f} h / 可用上限 {k_cap:.2f} h（官限 {account.kaggle.weekly_gpu_budget_hours:.0f}h 留 {account.kaggle.safety_reserve_hours:.0f}h 余量）| "
              f"本周剩余 {k['available_hours']:.2f} h（{k_rem_pct:.1f}%）| Colab 24h 余 {c['available_minutes']:.0f} min")


def show_plan(plan):
    comparison = plan["comparison"]
    baseline = comparison["local"]
    print(f'{plan["project"]} · {baseline["lines"]} 句 / {baseline["takes"]} takes / '
          f'{baseline["synthesis_units"]} 次分块推理')
    if plan["reason"]:
        print(plan["reason"])
    print("平台       单账号墙钟(min)   GPU/本机计算(min)   冷缓存上传(min)")
    for name, cost in comparison.items():
        print(f'{name:8s} {cost["wall_seconds"]/60:11.2f} {cost["gpu_minutes"]:19.2f} '
              f'{cost["transfer_seconds"]/60:15.2f}')
    colab_costs = [s["estimate"] for s in plan["shards"] if s["backend"] == "colab"]
    if colab_costs and all("upload_mb" in cost for cost in colab_costs):
        mode = "Drive BF16" if plan.get("colab_drive") else "VM INT8"
        print(f"Colab · {mode} · 预计上传 {sum(cost['upload_mb'] for cost in colab_costs):.1f} MB")
    if plan.get("mix"):
        print(f'本机正序立即开始，g1 双候选倒序 · 等待 {plan["queue_timeout"]/60:g} min · '
              f'Colab 每批 {plan["colab_batch"]} 句 · 会合余量 {plan["meeting_margin"]} 句（候选范围重叠）')
    if plan["shards"]:
        print("分片   账号  后端      角色  句数  GPU(min)  墙钟(min)  执行后剩余")
    for shard in plan["shards"]:
        cost = shard["estimate"]
        remaining = f'{shard["remaining_percent"]:.2f}%' if "remaining_percent" in shard else "—"
        print(f'{shard["shard_id"]:6s} {shard["account_id"] or "—":4s} {shard["backend"]:7s} '
              f'{len(shard["characters"]):4d} {cost["lines"]:5d} {cost["gpu_minutes"]:8.2f} '
              f'{cost["wall_seconds"]/60:9.2f} {remaining:>12}')
        if shard["backend"] == "kaggle":
            print(f'       分包 {",".join(shard["lora_packs"]) or "—"} · '
                  f'底座 {"已缓存" if shard["kernel_sources"] else "联网加载"}')
    if plan.get("mix"):
        print("首句推理起点假设 · 预计合成墙钟（不含自检与回传）")
        for key, row in plan["scenarios"].items():
            print(f'{key:10s} {row["seconds"]/60:.2f} min · 本机 {row["local_lines"]} 句 · 重复 {row["duplicates"]} 句')
        return
    print(f'计划总墙钟 {plan["wall_seconds"]/60:.2f} min · 本机 {baseline["wall_seconds"]/60:.2f} min')


def task_spec(plan, shard, tasks):
    by_id = {t["id"]: t for t in tasks}
    ids = set(shard["line_ids"])
    selected = ([by_id[lid] for lid in shard["line_ids"]] if plan.get("mix")
                else [task for task in tasks if task["id"] in ids])
    return {"version": 1, "project": plan["project"], "job_id": plan["job_id"], "shard_id": shard["shard_id"],
            **({"mix": True} if plan.get("mix") else {}),
            "quant": plan["quant"], "tasks": selected}


def shard_files(spec, adapters, refs):
    adapter_ids = {t["adapter"] for t in spec["tasks"] if t.get("adapter")}
    ref_ids = {name for t in spec["tasks"] for name in t["refs"]}
    chosen = {key: adapters[key] for key in adapter_ids}
    versions = {aid: spec_hash(value) for aid, value in backends.adapter_fingerprints(chosen).items()}
    if any(versions[t["adapter"]] != t["adapter_version"] for t in spec["tasks"] if t.get("adapter")):
        raise CloudError("LoRA 已在计划后变更，请重新计划")
    return chosen, {key: refs[key] for key in ref_ids}



def downloaded_archive(directory, *, partial=False):
    for folder in (directory / "download", directory):
        for name in ("out_shard.zip", "out.zip", "partial_shard.zip") if partial else ("out_shard.zip", "out.zip"):
            path = folder / name
            if path.is_file():
                return path
    return None


def result_path(root, project):
    return Path(root) / "work/fish-v10" / f"{safe_id(project)}-lora.json"


def import_results(job_dir, project, *, root=ROOT, force=False, allow_partial=False):
    project = safe_id(project)
    job_dir = Path(job_dir)
    specs = [job_dir / "spec.json"] if (job_dir / "spec.json").is_file() else sorted(job_dir.glob("*/spec.json"))
    if not specs:
        raise CloudError("作业目录缺少 spec.json")
    audio = Path(root) / "work/audio"
    result = result_path(root, project)
    merged, protected = 0, 0
    # 先校验所有分片，再碰生产结果。文件备份用于回滚一次发布中断的替换。
    with tempfile.TemporaryDirectory(prefix="sc-tts-import-", dir=backends.temp_root(WORK)) as scratch:
        scratch = Path(scratch)
        rows = {}
        for index, path in enumerate(specs):
            spec = validate_spec(read_json(path))
            if spec["project"] != project:
                raise CloudError("导入项目与云端任务项目不同")
            archive = downloaded_archive(path.parent, partial=allow_partial)
            if archive is None:
                if allow_partial:
                    continue
                raise CloudError("分片缺少完整的云端 ZIP")
            destination = scratch / str(index)
            manifest = backends.verify_archive(archive, spec, destination, require_complete=not allow_partial)
            tasks = {task["id"]: task for task in spec["tasks"]}
            grouped = {}
            for record in manifest["records"]:
                grouped.setdefault(record["line_id"], []).append(record)
            for lid, records in grouped.items():
                if lid.casefold() in rows:
                    raise CloudError("导入分片重复包含同一台词")
                rows[lid.casefold()] = (lid, tasks[lid], sorted(records, key=lambda r: r["take"]), destination)
        if not rows:
            if allow_partial:
                return 0, 0
            raise CloudError("结果包没有可导入的 WAV")
        with file_lock(result.with_suffix(".cloud-tts.lock")):
            table = read_json(result, {})
            backup = scratch / "backup"
            backup.mkdir()
            replaced = []
            audio.mkdir(parents=True, exist_ok=True)
            try:
                for lid, task, records, destination in rows.values():
                    if not force and (table.get(lid, {}).get("audit") or {}).get("passed") is True:
                        protected += 1
                        continue
                    for row in records:
                        name = row["filename"]
                        target = audio / name
                        old = backup / name if target.is_file() else None
                        if old:
                            backends.link_or_copy(target, old)
                        with (destination / name).open("rb") as stream:
                            atomic_write(target, lambda dest: shutil.copyfileobj(stream, dest), binary=True)
                        replaced.append((target, old))
                    table[lid] = {"file": records[0]["filename"], "text": task["text"], "speed": 1.0,
                                  "request": {k: task.get(k) for k in ("voice", "caption", "cfgCaption")},
                                  "audit": records[0].get("audit") or
                                           {"passed": None, "similarity": 0.0, "transcript": "", "issues": []}}
                    merged += 1
                if merged:
                    atomic_json(result, table)
            except BaseException:
                for target, backup_path in reversed(replaced):
                    if backup_path:
                        with backup_path.open("rb") as stream:
                            atomic_write(target, lambda dest: shutil.copyfileobj(stream, dest), binary=True)
                    else:
                        target.unlink(missing_ok=True)
                raise
    return merged, protected


def run_one(account, plan, shard, spec, directory, adapters, refs, *, work, catalog, dry_run, control=None):
    name = shard["backend"]
    chosen, references = shard_files(spec, adapters, refs)
    packs = task_packs(spec["tasks"]) if name == "kaggle" else []
    if dry_run:
        if name == "kaggle":
            cached_refs = {ref for pack in packs for ref in backends.cache_receipt(work, name, account, pack).get("refs", ())}
            return backends.run_kaggle_shard(account, spec, directory, work=work, refs=references,
                                             cached_refs=cached_refs, dry_run=True, packs=packs)
        return backends.run_colab_shard(account, spec, directory, work=work, dry_run=True)

    ledger_path = work / "ledger.json"
    with backends.account_lock(work, account, name):
        if control and name == "kaggle" and (directory / "kaggle-run.json").is_file():
            spec = read_json(directory / "spec.json")
        previous = downloaded_archive(directory)
        if previous:
            try:
                completed = backends.verify_archive(previous, spec, directory / "verified", require_archive_hash=True)
            except (CloudError, OSError, ValueError, KeyError, zipfile.BadZipFile):
                completed = None
        else:
            completed = None
        if completed:
            for row in reversed(read_ledger(ledger_path)["runs"]):
                if (row["job_id"], row.get("shard_id"), row["status"]) == (
                        plan["job_id"], shard["shard_id"], "running"):
                    elapsed = completed["run_seconds"]
                    end = timestamp(completed["started_at"])
                    if name == "kaggle":
                        from datetime import timedelta
                        end += timedelta(seconds=elapsed)
                    else:
                        end = None
                    finish_run(ledger_path, row, status="complete", gpu_minutes=elapsed / 60,
                               records=completed["records"], ended_at=end)
                    break
            return completed
        if control:
            control.stage = "auth"
            control.check()
            if not backends.credential_readiness(account, backend=name)[
                    "kaggle_key_ready" if name == "kaggle" else "colab_auth_ready"]:
                control.cancel("授权未就绪")
                control.check()
        cached_refs = set()
        if control:
            control.stage = "prepare"
        if name == "kaggle":
            identity = backends.kaggle_identity(account)
            for pack in packs:
                receipt = backends.cache_receipt(work, name, account, pack)
                required = {t["adapter"]: chosen[t["adapter"]] for t in spec["tasks"]
                            if t.get("adapter") and lora_pack(t["character"]) == pack}
                versions = backends.adapter_fingerprints(required)
                if (receipt.get("identity") != spec_hash(backends.pack_slug(identity[0], pack))
                        or any(receipt.get("adapters", {}).get(k) != v for k, v in versions.items())):
                    bundled, bundled_refs = catalog_pack(catalog, pack)
                    bundled.update(required)
                    receipt = backends.sync_kaggle_loras(account, bundled, bundled_refs, pack=pack,
                        work=work, identity=identity, dtype=receipt.get("dtype", "int8"))
                cached_refs.update(receipt.get("refs", ()))
        if control:
            control.check()
            if name == "kaggle":
                # Freeze the reverse snapshot after any pack sync, immediately before submission.
                if (directory / "kaggle-run.json").is_file():
                    spec = read_json(directory / "spec.json")
                else:
                    remaining = control.ask("snapshot")
                    if not remaining:
                        control.cancel("本轮已完成")
                        control.check()
                    spec = dict(spec, tasks=remaining)
                control.target = sum(t["takes"] for t in spec["tasks"])
                shard["estimate"] = estimate_job(spec["tasks"], name, ledger=read_ledger(ledger_path),
                                                 account_id=account.id, base_ready=backends.base_ready(work, account))
                chosen, references = shard_files(spec, adapters, refs)
                packs = task_packs(spec["tasks"])
        # Direct runs use the same deadline and withdrawal logic, without a mix
        # coordinator, reverse snapshots or interactive Colab batch requests.
        if control is None:
            control = Candidate(name, plan.get("queue_timeout", 2400))
        stats = backends.Stats(control=control)
        reservation = reserve_run(ledger_path, account, shard, plan["job_id"])
        status = "failed"
        try:
            if name == "kaggle":
                manifest = backends.run_kaggle_shard(account, spec, directory, work=work, refs=references,
                                  cached_refs=cached_refs, stats=stats, identity=identity, packs=packs)
            else:
                manifest = backends.run_colab_shard(account, spec, directory, work=work, adapters=chosen,
                                                   refs=references, stats=stats, drive=plan.get("colab_drive", False))
            status = "complete"
            return manifest
        except CloudError:
            if control.reason == "排队超时":
                release = {True: "已撤回", False: "释放未确认", None: "未确认提交"}[control.released]
                raise CloudError(f"{name} 排队超时 (queue-timeout) · {release}") from None
            raise
        finally:
            manifest = stats.manifest or {}
            records = manifest.get("records", ())
            durations = {t["id"]: len(t["chunks"]) for t in spec["tasks"]}
            units = sum(durations[r["line_id"]] for r in records)
            seconds_by_device = {}
            for row in records:
                gpu = row.get("gpu", 0)
                seconds_by_device[gpu] = seconds_by_device.get(gpu, 0) + row["elapsed_sec"]
            seconds = max(seconds_by_device.values(), default=0)
            control.gpu_minutes = stats.gpu_minutes
            if control.reason:
                status = "cancelled"
            if records and status != "complete":
                status = "partial"
            if not stats.pending or plan.get("mix") or control.reason:
                finish_run(ledger_path, reservation, status=status, gpu_minutes=stats.gpu_minutes,
                           records=records, synthesis_seconds=seconds, synthesis_units=units,
                           started_at=stats.started_at, ended_at=stats.ended_at)


def parser_for_cli():
    ap = PrivateParser(description=__doc__)
    ap.add_argument("--accounts-file", type=Path)
    ap.add_argument("--work-dir", type=Path)
    sub = ap.add_subparsers(dest="command", required=True)
    sub.add_parser("quota")
    auth = sub.add_parser("auth-colab")
    auth.add_argument("--account", choices=ACCOUNT_IDS, required=True)
    cooldown = sub.add_parser("mark-cooldown")
    cooldown.add_argument("--account", choices=ACCOUNT_IDS, required=True)
    cooldown.add_argument("--backend", choices=("colab",), default="colab")
    cooldown.add_argument("--hours", type=float, default=None)
    base = sub.add_parser("build-kaggle-base")
    base.add_argument("--account", choices=ACCOUNT_IDS, required=True)
    base.add_argument("--dry-run", action="store_true")
    sync = sub.add_parser("sync-kaggle-loras")
    sync.add_argument("--account", choices=ACCOUNT_IDS, required=True)
    selection = sync.add_mutually_exclusive_group()
    selection.add_argument("--chars")
    selection.add_argument("--all", action="store_true")
    selection.add_argument("--packs")
    sync.add_argument("--lora-dtype", choices=("int8", "bf16"), default="int8")
    sync.add_argument("--workers", type=int, default=4)
    sync.add_argument("--chunk-mb", type=int, choices=range(4, 17), default=8)
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--force", action="store_true")
    for name in ("plan", "run"):
        command = sub.add_parser(name)
        command.add_argument("--project", required=True)
        command.add_argument("--captions", type=Path)
        command.add_argument("--script", type=Path)
        command.add_argument("--takes", type=int, default=1)
        command.add_argument("--backend", choices=("auto", "mix", "kaggle", "colab", "local") if name == "plan"
                             else ("auto", "mix", "kaggle", "colab"), default="mix")
        command.add_argument("--queue-timeout", type=duration, default=2400)
        command.add_argument("--colab-drive", action="store_true", help="挂载 Drive 复用 BF16 缓存，可能需要浏览器授权")
        command.add_argument("--colab-batch", type=int, default=20)
        command.add_argument("--meeting-margin", type=int, default=2)
        command.add_argument("--accounts")
        command.add_argument("--parallel", type=int)
        command.add_argument("--quant", choices=("auto", "none", "int8"), default="auto")
        if name == "plan":
            command.add_argument("--out", type=Path)
        else:
            command.add_argument("--dry-run", action="store_true")
            command.add_argument("--job-id")
            command.add_argument("--force", action="store_true")
    imp = sub.add_parser("import")
    imp.add_argument("--job-dir", type=Path, required=True)
    imp.add_argument("--project", required=True)
    imp.add_argument("--force", action="store_true")
    imp.add_argument("--allow-partial", action="store_true")
    return ap


def dispatch(args):
    if args.command == "import":
        merged, protected = import_results(args.job_dir, args.project, force=args.force, allow_partial=args.allow_partial)
        print(f"已回写 {merged} 句，保留 {protected} 句已通过 QA 的录音")
        return 0
    accounts = load_accounts(args.accounts_file)
    account_map = {a.id: a for a in accounts}
    ledger_work = args.work_dir or WORK
    work = ledger_work
    demo = all(a.example for a in accounts)
    if args.work_dir is None and ((demo and args.command in {"plan", "run"}) or
            (getattr(args, "dry_run", False) and args.command in {"sync-kaggle-loras", "build-kaggle-base"})):
        # 离线预演留在工作区临时目录，避免覆盖待推送的生产入口或账本。
        work = Path(tempfile.mkdtemp(prefix="sc-cloud-tts-", dir=backends.temp_root(WORK)))
    ledger_path = ledger_work / "ledger.json"
    if args.command == "quota":
        ledger = read_ledger(ledger_path) if not demo or args.work_dir else {"runs": [], "cooldowns": {}}
        quotas = []
        for account in accounts:
            q = account_quota(account, ledger)
            q["kaggle"].update(base_ready=backends.base_ready(work, account),
                               packs=[p for p in (*LORA_PACKS, EXTRA_PACK)
                                      if backends.cache_receipt(work, "kaggle", account, p).get("pack") == p])
            quotas.append(q)
        show_quotas(quotas)
        return 0
    aid = getattr(args, "account", None)
    if aid and aid not in account_map:
        raise CloudError("指定账号未配置")
    if args.command == "auth-colab":
        backends.auth_colab_account(account_map[aid], work=work)
        print(f"{aid} Colab OAuth 已写入独立槽位")
        return 0
    if args.command == "mark-cooldown":
        account = account_map[aid]
        if demo and args.work_dir is None:
            raise CloudError("示例配置的冷却演练需要指定 --work-dir")
        hours = account.colab.cooldown_hours if args.hours is None else args.hours
        until = mark_cooldown(aid, hours, path=ledger_path)
        print(f"{aid} Colab 冷却到 {until}")
        return 0
    if args.command in {"build-kaggle-base", "sync-kaggle-loras"}:
        account = account_map[aid]
        if account.example and not args.dry_run:
            raise CloudError(f"{aid} 示例配置仅可离线使用")
        lock_ctx = (file_lock(work / "locks" / f"{account.id}-upload.lock", wait=0)
                    if args.command == "sync-kaggle-loras" else backends.account_lock(work, account))
        with lock_ctx:
            if args.command == "build-kaggle-base":
                directory = backends.build_kaggle_base(account, work=work, dry_run=args.dry_run)
                print(f"{aid} 底座{'离线预演' if args.dry_run else '就绪'} · {safe_output_path(directory)}")
            else:
                sync_packs(args, account, work)
        return 0
    return plan_or_run(args, accounts, ledger_work, work, demo)


def sync_packs(args, account, work):
    if args.workers < 1:
        raise CloudError("workers 必须大于零")
    if args.chars:
        packs = sorted({lora_pack(safe_id(s.strip())) for s in args.chars.split(",")})
    elif args.packs and args.packs != "all":
        packs = sorted({p.strip() for p in args.packs.split(",")})
        if not set(packs).issubset((*LORA_PACKS, EXTRA_PACK)):
            raise CloudError("packs 必须为 p1–p7 或 all")
    else:
        packs = list(LORA_PACKS)
    catalog = voice_catalog()
    identity = backends.kaggle_identity(account, dry_run=args.dry_run)
    for pack in packs:
        adapters, refs = catalog_pack(catalog, pack)
        if pack == EXTRA_PACK and not adapters and not refs:
            print(f"{account.id} {pack} 暂无新增角色")
            continue
        receipt = backends.sync_kaggle_loras(account, adapters, refs, pack=pack, work=work, identity=identity,
            dry_run=args.dry_run, force=args.force, dtype=args.lora_dtype, workers=args.workers, chunk_mb=args.chunk_mb)
        size = f" · 权重估算 {receipt['estimated_weight_bytes'] / 1e6:.1f} MB" if args.dry_run else ""
        print(f"{account.id} {pack} {args.lora_dtype} {'离线预演' if args.dry_run else '同步完成'} · "
              f"{len(receipt['adapters'])} 套 LoRA · {len(receipt['refs'])} 段参考音{size}")
    if args.dry_run:
        print(f"预演目录 {safe_output_path(work / 'datasets' / account.id)}")



def safe_output_path(path):
    # 绝对目录可能包含本机用户名。只公开不含账号配置的相对路径。
    path = Path(path)
    if path.is_relative_to(ROOT):
        return EMAIL.sub("[redacted]", path.relative_to(ROOT).as_posix())
    temp = Path(tempfile.gettempdir()).resolve()
    if path.is_relative_to(temp):
        return EMAIL.sub("[redacted]", f"临时目录/{path.relative_to(temp).as_posix()}")
    return EMAIL.sub("[redacted]", "/".join(path.parts[-2:]))


def plan_or_run(args, accounts, ledger_work, work, demo):
    project = safe_id(args.project)
    if not args.captions and not args.script:
        raise CloudError("需要 --captions 或 --script")
    if any(path is not None and not path.is_file() for path in (args.captions, args.script)):
        raise FileNotFoundError
    if not 1 <= args.takes <= 100 or (args.parallel is not None and not 1 <= args.parallel <= len(ACCOUNT_IDS)):
        raise CloudError("takes 必须为 1–100，parallel 必须为 1–3")
    if args.backend == "mix":
        if args.accounts and args.accounts.strip() != "g1":
            raise CloudError("mix 仅支持 g1")
        args.accounts = "g1"
    if args.accounts:
        selected = {a.strip() for a in args.accounts.split(",")}
        if not selected.issubset({a.id for a in accounts}):
            raise CloudError("指定账号未配置")
        accounts = [a for a in accounts if a.id in selected]
    account_map = {a.id: a for a in accounts}
    dry = getattr(args, "dry_run", False)
    resuming = bool(getattr(args, "job_id", None))
    real = args.command == "run" and not dry
    if real and demo:
        raise CloudError("示例配置仅用于 quota、plan 或 --dry-run")
    job_id = safe_id(args.job_id) if resuming else uuid4().hex[:16]
    job = work / "jobs" / job_id
    ledger = {"runs": [], "cooldowns": {}} if demo and work != ledger_work and args.backend != "mix" else read_ledger(ledger_work / "ledger.json")
    skip = set()
    if real and not resuming and not args.force:
        current = read_json(result_path(ROOT, project), {})
        skip = {lid for lid, row in current.items() if (row.get("audit") or {}).get("passed") is True}
    with redirect_stdout(StringIO()), redirect_stderr(StringIO()):
        catalog = voice_catalog()
        tasks, adapters, refs = build_tasks(project, args.captions, script=args.script, takes=args.takes,
                                              catalog=catalog, skip=skip)
        if args.backend != "mix":
            for task in tasks:
                task.pop("expected", None)
                task.pop("scene", None)
        uploads, caches = estimates_context(tasks, adapters, refs, accounts, work, colab_drive=args.colab_drive)
    # Mix probes credentials inside each candidate thread so 8088 never waits for OAuth.
    readiness = {a.id: {**({} if demo or dry or (real and args.backend == "mix") else backends.credential_readiness(a)),
                       "kaggle_base_ready": backends.base_ready(work, a)} for a in accounts}
    fingerprint = spec_hash(tasks)
    if resuming:
        plan = read_json(job / "plan.json")
        if (plan["job_id"] != job_id or plan["project"] != project or plan["dry_run"] != dry
                or plan["quant"] != args.quant):
            raise CloudError("续跑参数与已保存计划不一致")
        planned_ids = {lid for shard in plan["shards"] for lid in shard["line_ids"]}
        tasks = [t for t in tasks if t["id"] in planned_ids]
        fingerprint = spec_hash(tasks)
        if plan["task_fingerprint"] != fingerprint:
            raise CloudError("台词、候选参数、参考音或角色映射已变化，请创建新作业")
        if any(shard["account_id"] and shard["account_id"] not in account_map for shard in plan["shards"]):
            raise CloudError("续跑缺少计划所需账号")
    else:
        if args.backend == "mix":
            plan = mix_plan(tasks, accounts, ledger, readiness, cache=caches, dry_run=demo or dry or real,
                            timeout=args.queue_timeout, batch=args.colab_batch, margin=args.meeting_margin)
            if demo:
                print("示例配置模拟所选云端均已授权、本机已启动，沿用历史速率与冷缓存估算。")
        else:
            plan = plan_shards(tasks, accounts, ledger, readiness, backend=args.backend, parallel=args.parallel,
                               uploads=uploads, cache=caches, dry_run=dry or (demo and args.command == "plan"))
        plan.update(project=project, job_id=job_id, quant=args.quant, dry_run=dry, task_fingerprint=fingerprint)
        for i, shard in enumerate(plan["shards"], 1):
            shard["shard_id"] = f"s{i:02d}"
    # Consent is per invocation, including retries of old jobs.
    by_id = {task["id"]: task for task in tasks}
    if resuming and args.colab_drive != plan.get("colab_drive", True):
        for shard in plan["shards"]:
            if shard["backend"] == "colab":
                shard["estimate"] = estimate_job(
                    [by_id[lid] for lid in shard["line_ids"]], "colab", ledger=ledger,
                    account_id=shard["account_id"], uploads=caches["colab", shard["account_id"]])
        plan["comparison"]["colab"] = estimate_job(tasks, "colab", ledger=ledger, uploads=uploads)
        if not plan.get("mix") and plan["shards"]:
            plan["wall_seconds"] = max(s["estimate"]["wall_seconds"] for s in plan["shards"])
    plan["colab_drive"] = args.colab_drive
    if not plan.get("mix"):
        plan["queue_timeout"] = args.queue_timeout
    for shard in plan["shards"]:
        if shard["backend"] == "kaggle":
            aid = shard["account_id"]
            packs = task_packs(by_id[line] for line in shard["line_ids"])
            shard.update(lora_packs=packs, dataset_sources=[backends.pack_slug(aid, pack) for pack in packs],
                         kernel_sources=[f"{aid}/{BASE_SLUG}"] if readiness[aid]["kaggle_base_ready"] else [])
    show_plan(plan)
    if args.command == "plan":
        path = args.out or work / "plan.json"
        atomic_json(path, plan)
        print(f"计划已写入 {safe_output_path(path)}")
        return 0 if plan["shards"] or not tasks else 2
    if not tasks:
        return 0
    shards = plan["shards"]
    if not shards or (not plan.get("mix") and any(s["backend"] == "local" for s in shards)):
        print("本次无需开启云端作业，强制上云请指定 --backend kaggle 或 colab。")
        return 2
    with file_lock(job / "job.lock", wait=0):
        if not resuming:
            atomic_json(job / "plan.json", plan)
        print(f"作业 {job_id} · {safe_output_path(job)}")
        failures = 0
        for shard in shards:
            spec = task_spec(plan, shard, tasks)
            directory = job / shard["shard_id"]
            path = directory / "spec.json"
            if path.is_file() and read_json(path) != spec:
                raise CloudError("本地分片 spec 与计划不匹配")
            atomic_json(path, spec)
        if plan.get("mix"):
            return run_mix(plan, tasks, job, account_map, adapters, refs, work, catalog, args.force)
        shard_manifests = {}
        with ThreadPoolExecutor(max_workers=len(shards)) as pool:
            futures = {}
            for shard in shards:
                spec = task_spec(plan, shard, tasks)
                account = account_map[shard["account_id"]]
                auth = "kaggle_key_ready" if shard["backend"] == "kaggle" else "colab_auth_ready"
                directory = job / shard["shard_id"]
                if real and not (downloaded_archive(directory) or readiness[account.id][auth]):
                    print(f"{account.id} {shard['backend']} 凭证未就绪")
                    failures += 1
                    continue
                task = pool.submit(run_one, account, plan, shard, spec, directory, adapters, refs,
                                   work=work, catalog=catalog, dry_run=dry)
                futures[task] = shard
            for task in as_completed(futures):
                shard = futures[task]
                try:
                    result = task.result()
                    if isinstance(result, dict):
                        shard_manifests[shard["shard_id"]] = result
                    print(f"{shard['account_id']} {shard['shard_id']} {'离线打包完成' if dry else '结果已校验'}")
                except Exception as exc:
                    failures += 1
                    detail = str(exc) if isinstance(exc, CloudError) else type(exc).__name__
                    print(f"{shard['account_id']} {shard['shard_id']} {detail}", file=sys.stderr)
                    verified = job / shard["shard_id"] / "verified" / "manifest.json"
                    if verified.is_file():
                        shard_manifests[shard["shard_id"]] = read_json(verified, {})
        if real:
            merged, protected = import_results(job, project, force=args.force, allow_partial=bool(failures))
            print(f"已回写 {merged} 句，保留 {protected} 句已通过 QA 的录音")
            show_run_report(plan, shard_manifests, accounts, ledger_work, work)
    return 1 if failures else 0


def main(argv=None):
    args = parser_for_cli().parse_args(argv)
    try:
        return dispatch(args)
    except CloudError as exc:
        print(f"cloud-tts · {exc}", file=sys.stderr)
    except FileNotFoundError:
        print("cloud-tts · 缺少配置、项目、字幕或任务文件", file=sys.stderr)
    except KeyboardInterrupt:
        print("cloud-tts · 用户中断", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"cloud-tts · {type(exc).__name__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    raise SystemExit(main())

