"""Colab 和 Kaggle 的隔离运行器、输入打包与结果校验。"""
from __future__ import annotations

import base64
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import timedelta
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from threading import Thread
import time
import zipfile
import zlib

from cloud_tts_quota import (CloudError, MODULE_DIR, ROOT, WORK, EXTRA_PACK, LORA_PACKS, atomic_json, atomic_write, file_lock,
                             mark_cooldown, number, read_json, safe_id, timestamp, utcnow)
from cloud_tts_worker import (BASE_FILES, BASE_SLUG, CODEC, LORA_INT8, MODEL, RUNTIME_PACKAGES, SILENTCIPHER, TOKENIZER,
                             UPSTREAM, expected_outputs, pack_adapter_int8, sha256_file, spec_hash,
                             validate_spec, verified_record)

CLI_HOME = Path(os.environ.get("KAIBUN_CLI_HOME", ROOT / "tools/colab-cli/.venv/Scripts"))
COLAB_PYTHON = CLI_HOME / "python.exe"
KAGGLE_EXE = CLI_HOME / "kaggle.exe"
SLOT_EXEC = MODULE_DIR / "colab_slot_exec.py"
WORKER = MODULE_DIR / "cloud_tts_worker.py"
FAST_UPLOAD = MODULE_DIR / "kaggle_fast_upload.py"
DRIVE = "/content/drive/MyDrive/kaibun-irodori"
DEFAULT_DATASET = "sc-irodori-lora-bf16"
MAX_KERNEL_BYTES = 8 * 1024**2
COLAB_PART_BYTES = 24 * 1024**2
DATASET_PROBE_TIME = 1800
KERNEL_WAIT = 12 * 3600
USERNAME_PATTERN = r"[a-zA-Z0-9_-]{1,100}"
UPLOAD_PROGRESS = re.compile(r"\[upload\] \d+\.\d/\d+\.\d MiB \(\d+\.\d%\) · \d+\.\d{2} MiB/s · files \d+/\d+")
KAGGLE_STATES = ("COMPLETE", "ERROR", "CANCEL_ACKNOWLEDGED", "CANCELLED", "RUNNING", "QUEUED",
                  "CANCEL_REQUESTED", "INACTIVE")


@dataclass
class Asset:
    path: Path = field(repr=False)
    digest: str = ""


@dataclass
class Stats:
    control: object = None
    started_at: object = None
    ended_at: object = None
    gpu_minutes: float = 0
    manifest: dict | None = None
    pending: bool = False


class CommandError(CloudError):
    def __init__(self, account_id, backend, operation, kind="failed"):
        self.kind = self.reason = kind
        super().__init__(f"{account_id} {backend} {operation} "
                         + {"timeout": "超时", "limited": "资源限流", "missing": "远端资源不存在",
                            "forbidden": "权限受限或资源不存在", "failed": "失败",
                            "drive-consent-timeout": "Drive 授权超时 (drive-consent-timeout)",
                            "allocation-limited": "分配被拒 (allocation-limited)",
                            "base_source": "底座挂载校验失败"}[kind])


def emit(message):
    print(message, flush=True)


def colab_env(account, extras=None):
    env = dict(os.environ, SC_COLAB_KEYRING_SLOT=account.colab.keyring_slot, PYTHONUTF8="1")
    env.pop("SC_COLAB_DRIVE_CONSENT", None)
    env.update(extras or {})
    return env


def kaggle_env(account, startup_dir=None):
    # 避免继承 KAGGLE_USERNAME、KAGGLE_KEY、API token、verbose 与默认平台覆盖。
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("KAGGLE_") and k.upper() not in {"VERBOSE", "VERBOSE_OUTPUT", "PYTHONPATH"}}
    env.update(KAGGLE_CONFIG_DIR=str(account.kaggle.config_dir), PYTHONUTF8="1", PYTHONUNBUFFERED="1")
    if startup_dir is not None:
        env["PYTHONPATH"] = str(startup_dir)
    return env


_colab_control = ContextVar("colab_control", default=None)
kaggle_control = ContextVar("kaggle_control", default=None)


def run_command(args, *, env, timeout, stdin=None):
    control = _colab_control.get()
    if control:
        control.check()
        with subprocess.Popen([str(arg) for arg in args], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8",
                              errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            end = time.monotonic() + timeout
            try:
                while True:
                    control.check()
                    try:
                        out, err = proc.communicate(input=stdin, timeout=min(1, max(.01, end-time.monotonic())))
                        return subprocess.CompletedProcess(args, proc.returncode, out, err)
                    except subprocess.TimeoutExpired:
                        stdin = None
                        if time.monotonic() >= end:
                            raise
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
    return subprocess.run([str(arg) for arg in args], input=stdin,
        stdin=subprocess.DEVNULL if stdin is None else None, env=env, timeout=timeout, check=False,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def credential_readiness(account, backend=None):
    """离线就绪探测。Kaggle 仅检查文件是否在位，真实验证发生于运行时。"""
    if account.example:
        return {"colab_auth_ready": False, "kaggle_key_ready": False}
    colab = kaggle = False
    if account.colab.enabled and backend != "kaggle":
        try:
            proc = run_command([COLAB_PYTHON, "-B", SLOT_EXEC, "_sc_keyring_ready"],
                               env=colab_env(account), timeout=35)
            colab = proc.returncode == 0
        except (OSError, subprocess.SubprocessError):
            pass
    if account.kaggle.enabled and backend != "colab":
        try:
            path = account.kaggle.config_dir / "kaggle.json"
            kaggle = path.is_file() and not path.is_symlink() and path.stat().st_size > 0
        except OSError:
            pass
    return {"colab_auth_ready": colab, "kaggle_key_ready": kaggle}


def account_lock(work, account, backend="kaggle"):
    suffix = "-colab" if backend == "colab" else ""
    return file_lock(Path(work) / "locks" / f"{account.id}{suffix}.lock", wait=0)


def stream_colab(account, args, *, timeout, stdin=None, extras=None):
    cmd = [str(COLAB_PYTHON), "-u", "-B", str(SLOT_EXEC), *map(str, args)]
    selected = []
    control = _colab_control.get()
    # 临时文件只用于 stdin。子进程输出只在内存中过滤，不记录原始内容。
    with tempfile.TemporaryFile(mode="w+", encoding="utf-8", dir=temp_root(WORK)) as script:
        if stdin:
            script.write(stdin)
        script.seek(0)
        try:
            with subprocess.Popen(cmd, env=colab_env(account, extras), stdin=script, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
                                  creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
                from threading import Thread
                def consume():
                    for line in proc.stdout:
                        line = line.strip()
                        if control and line == "SC_INFERENCE_START":
                            control.started()
                        elif control and line.startswith("SC_PROGRESS "):
                            control.started()
                            control.progress(line)
                        elif line == "SC_AUTH_NEEDED":
                            emit(f"{account.id} 等待 OAuth · AUTH_NEEDED_{account.id}.txt")
                        elif line == "SC_DRIVE_AUTH_NEEDED":
                            emit(f"{account.id} 等待 Drive 授权 · DRIVE_AUTH_NEEDED_{account.id}.txt")
                        elif match := re.fullmatch(r"SC_PROGRESS ([01]) (\d+)", line):
                            emit(f"{account.id} Colab GPU {match[1]} 已完成 {match[2]} 个 take")
                        elif line in {"SC_OK", "SC_CACHE_MISSING", "SC_WORKER_EXIT 2",
                                     "SC_DRIVE_CONSENT_TIMEOUT", "SC_ALLOCATION_LIMITED"}:
                            selected.append(line)
                reader = Thread(target=consume, daemon=True)
                reader.start()
                try:
                    if control:
                        end = time.monotonic() + timeout
                        while proc.poll() is None:
                            control.check()
                            if time.monotonic() >= end:
                                raise subprocess.TimeoutExpired(cmd, timeout)
                            try:
                                proc.wait(timeout=1)
                            except subprocess.TimeoutExpired:
                                pass
                    else:
                        proc.wait(timeout=timeout)
                finally:
                    if proc.poll() is None:
                        proc.kill()
                        proc.wait()
                    reader.join()
                return proc.returncode, selected
        except subprocess.TimeoutExpired:
            raise CommandError(account.id, "colab", "CLI", "timeout") from None
        except OSError:
            raise CommandError(account.id, "colab", "CLI") from None


def auth_colab_account(account, *, work=WORK):
    if account.example or not account.colab.enabled:
        raise CloudError(f"{account.id} 需要启用的本地 Colab 配置")
    with account_lock(work, account, "colab"):
        result, _ = stream_colab(account, ["_sc_loopback", Path(work) / f"AUTH_NEEDED_{account.id}.txt"], timeout=660)
    if result:
        raise CommandError(account.id, "colab", "OAuth 授权")
    return True


def colab(account, command, *args, timeout=300, stdin=None, stream=False, extras=None, required_marker=None):
    params = ["--config", account.colab.config_path, "--client-oauth-config", "",
              command, "-s", f"sc-tts-{account.id}", *args]
    if stream:
        code, markers = stream_colab(account, params, timeout=timeout, stdin=stdin, extras=extras)
    else:
        try:
            proc = run_command([COLAB_PYTHON, "-B", SLOT_EXEC, *params],
                               env=colab_env(account, extras), timeout=timeout, stdin=stdin)
            code = proc.returncode
            combined = proc.stdout + "\n" + proc.stderr
            markers = [line for line in combined.splitlines()
                       if line.strip() in {"SC_OK", "SC_WORKER_EXIT 2", "SC_ALLOCATION_LIMITED",
                                           "SC_DRIVE_CONSENT_TIMEOUT"} or
                       re.fullmatch(r"SC_MISSING (?:adapters/[a-zA-Z0-9_-]+|refs/[a-f0-9]{64}\.wav)"
                                    r"|SC_PARTS [1-9][0-9]{0,3}", line.strip())]
            if command == "new" and re.search(
                    r"allocation refused|too many active sessions|capacity limit|quota or entitlement", combined, re.I):
                markers.append("SC_ALLOCATION_LIMITED")
        except subprocess.TimeoutExpired:
            raise CommandError(account.id, "colab", command, "timeout") from None
        except OSError:
            raise CommandError(account.id, "colab", command) from None
    markers = {marker.strip() for marker in markers}
    if command == "drivemount" and "SC_DRIVE_CONSENT_TIMEOUT" in markers:
        raise CommandError(account.id, "colab", command, "drive-consent-timeout")
    if code != 0 or (required_marker and required_marker not in markers):
        kind = "allocation-limited" if command == "new" and "SC_ALLOCATION_LIMITED" in markers else "failed"
        raise CommandError(account.id, "colab", command, kind)
    return markers


def kaggle(account, args, *, timeout=300):
    if account.example:
        raise CloudError(f"{account.id} 示例配置仅可离线使用")
    operation = " ".join(args[:2])
    control = kaggle_control.get()
    if control and operation != "kernels delete":
        timeout = control.limit(timeout)
    try:
        with tempfile.TemporaryDirectory(prefix="sc-kaggle-", dir=temp_root(WORK)) as directory:
            # Kaggle 2.2.5 会在账号目录之外优先尝试 access_token，
            # 亦会回退到全局 OAuth。把两条路径禁用，仅允许独立目录的 legacy 凭据。
            startup = Path(directory) / "sitecustomize.py"
            startup.write_text("import os\ntry:\n"
                               "    import kagglesdk\n    import kagglesdk.kaggle_env as env\n"
                               "    import kagglesdk.kaggle_http_client as http\n"
                               "    def no_access_token(): return (None, None)\n"
                               "    kagglesdk.get_access_token_from_env = env.get_access_token_from_env = no_access_token\n"
                               "    http.get_access_token_from_env = no_access_token\n"
                               "    kagglesdk.KaggleCredentials.load = classmethod(lambda cls, *a, **k: None)\n"
                               "except Exception:\n    os._exit(78)\n",
                               encoding="utf-8")
            proc = run_command([KAGGLE_EXE, *args], env=kaggle_env(account, directory), timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        if args[:2] == ["kernels", "logs"] and exc.stdout:
            return exc.stdout.decode("utf8", "replace") if isinstance(exc.stdout, bytes) else exc.stdout
        raise CommandError(account.id, "kaggle", operation, "timeout") from None
    except OSError:
        raise CommandError(account.id, "kaggle", operation) from None
    combined = proc.stdout + "\n" + proc.stderr
    if (proc.returncode or "kernel push error" in combined.lower()
            or re.search(r"not valid (?:dataset|kernel) sources", combined, re.I)):
        if re.search(r"not valid kernel sources", combined, re.I):
            kind = "base_source"
        elif re.search(r"\b404\b|not found", combined, re.I):
            kind = "missing"
        elif re.search(r"\b403\b|forbidden|don't have access", combined, re.I):
            kind = "forbidden"
        else:
            kind = "failed"
        raise CommandError(account.id, "kaggle", operation, kind)
    return proc.stdout


def kaggle_identity(account, *, dry_run=False):
    # 仅 Kaggle 自己加载配置，适配器只提取 upstream config view 的 username 行。
    if dry_run:
        dataset = account.kaggle.lora_dataset_slug.partition("/")[2] or DEFAULT_DATASET
        return account.id, f"{account.id}/{dataset}"
    username = account.kaggle.username
    if not username:
        raw = kaggle(account, ["config", "view"], timeout=35)
        match = re.search(r"^\s*-\s*username:\s*(" + USERNAME_PATTERN + r")\s*$", raw, re.M)
        if not match:
            raise CloudError(f"{account.id} Kaggle 用户名未就绪")
        username = match[1]
    slug = account.kaggle.lora_dataset_slug or f"{username}/{DEFAULT_DATASET}"
    if slug.split("/")[0].casefold() != username.casefold():
        raise CloudError(f"{account.id} Kaggle 私有 Dataset 必须属于该账号")
    return username, slug


def temp_root(work):
    folder = Path(work) / "tmp"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def pack_slug(username, pack):
    if pack not in (*LORA_PACKS, EXTRA_PACK):
        raise CloudError("LoRA 分包编号无效")
    return f"{username}/sc-irodori-lora-{pack}"


def cache_path(work, backend, account_id, pack=None):
    suffix = f"-{pack}" if pack else ""
    return Path(work) / "cache" / f"{backend}-{account_id}{suffix}.json"


def adapter_fingerprints(adapters):
    if not adapters:
        return {}
    from irodori_lora_engine import adapter_version
    return {aid: [list(part) for part in adapter_version(path)] for aid, path in adapters.items()}


def cache_receipt(work, backend, account, pack=None):
    receipt = read_json(cache_path(work, backend, account.id, pack), {})
    is_kaggle = backend in {"kaggle", "kaggle-base"}
    config = str(account.kaggle.config_dir if is_kaggle else account.colab.config_path)
    host = spec_hash([config, account.kaggle.username, account.kaggle.lora_dataset_slug]
                     if is_kaggle else [config, account.colab.keyring_slot])
    # 路径和用户名从不写到账本或缓存索引中。
    return receipt if receipt.get("host") == host else {"host": host}


def link_or_copy(source, target):
    target.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(source, target)
    except OSError:
        shutil.copyfile(source, target)



def valid_int8_cache(path, fingerprint):
    from safetensors import SafetensorError, safe_open
    if not path.is_file():
        return False
    try:
        with safe_open(str(path), framework="pt", device="cpu") as handle:
            metadata = handle.metadata() or {}
            return metadata.get("source") == fingerprint and metadata.get("sc_lora_format") == LORA_INT8
    except (OSError, SafetensorError):
        return False


def materialize_adapter(source, destination, cache_dir, dtype="bf16"):
    from irodori_lora_engine import adapter_fingerprint, adapter_version, load_adapter

    versions = adapter_version(source)
    if dtype == "bf16":
        path = load_adapter(source, versions, cache_dir).path
        link_or_copy(path, destination.with_suffix(".safetensors"))
    else:
        path = cache_dir / source.parent.name / f"{source.name}.safetensors"
        fingerprint = spec_hash(adapter_fingerprint(source, versions))
        with file_lock(path.with_suffix(".lock"), wait=300):
            if not valid_int8_cache(path, fingerprint):
                with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".safetensors", delete=False) as stream:
                    pending = Path(stream.name)
                try:
                    pack_adapter_int8(source / "adapter_model.safetensors", pending, fingerprint=fingerprint)
                    if adapter_version(source) != versions:
                        raise CloudError("LoRA 在转换期间发生变化")
                    os.replace(pending, path)
                finally:
                    pending.unlink(missing_ok=True)
            link_or_copy(path, destination.with_suffix(".safetensors"))
    config = read_json(source / "adapter_config.json")
    fields = ("r", "lora_alpha", "use_rslora", "use_dora", "rank_pattern", "alpha_pattern")
    atomic_json(destination.with_suffix(".json"), {key: config[key] for key in fields if key in config})


def dataset_directory(directory, slug, adapters, refs, *, cache_dir, fingerprints, dtype="bf16", pack=None):
    directory.mkdir(parents=True, exist_ok=True)
    atomic_json(directory / "dataset-metadata.json",
                {"title": slug.split("/")[1], "id": slug, "licenses": [{"name": "other"}], "isPrivate": True})
    files = {}
    for aid, source in sorted(adapters.items()):
        prefix = directory / f"adapter-{safe_id(aid)}"
        materialize_adapter(source, prefix, cache_dir, dtype)
        for suffix in (".safetensors", ".json"):
            path = prefix.with_suffix(suffix)
            files[path.name] = sha256_file(path)
    for relative, asset in sorted(refs.items()):
        target = directory / f"ref-{Path(relative).stem}.wav"
        if sha256_file(asset.path) != asset.digest:
            raise CloudError("参考音在打包期间发生变化")
        link_or_copy(asset.path, target)
        files[target.name] = asset.digest
    if adapter_fingerprints(adapters) != fingerprints:
        raise CloudError("LoRA 在打包期间发生变化")
    manifest = {"version": 1, "adapters": fingerprints, "refs": sorted(refs), "files": files, "dtype": dtype, "pack": pack}
    atomic_json(directory / "manifest.json", manifest)
    return manifest


def dataset_status(account, slug):
    try:
        raw = kaggle(account, ["datasets", "status", slug, "--format", "json"], timeout=60)
    except CommandError as error:
        if error.kind == "missing":
            return None, None
        if error.kind == "forbidden":
            # Kaggle API 对尚未创建的私有 Dataset 返回 403；通过 --mine 列表核对确认不存在时按新建处理。
            tail = slug.split("/", 1)[-1]
            mine = kaggle(account, ["datasets", "list", "--mine", "--search", tail], timeout=60)
            if slug.casefold() not in mine.casefold():
                return None, None
        raise
    # 状态之外的 CLI banner 或警告不落盘。
    last_json = next((line for line in reversed(raw.splitlines()) if line.lstrip().startswith("{")), "{}")
    obj = json.loads(last_json)
    status = str(obj.get("status", "")).upper()
    if not status:
        raise CommandError(account.id, "kaggle", "Dataset 状态")
    return status, obj.get("current_version_number")


def stream_upload(account, directory, slug, mode, note, state, *, workers, chunk_mb):
    cmd = [COLAB_PYTHON, "-u", "-B", FAST_UPLOAD, "--dir", directory, "--slug", slug,
           "--mode", mode, "--note", note, "--state", state, "--workers", workers, "--chunk-mb", chunk_mb]
    try:
        with subprocess.Popen(list(map(str, cmd)), env=kaggle_env(account), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace",
                              creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
            def consume():
                for line in proc.stdout:
                    if UPLOAD_PROGRESS.fullmatch(line.strip()):
                        emit(line.strip())

            reader = Thread(target=consume, daemon=True)
            reader.start()
            try:
                control = kaggle_control.get()
                if not control:
                    code = proc.wait(timeout=KERNEL_WAIT)
                else:
                    while proc.poll() is None:
                        try:
                            proc.wait(timeout=control.limit(1))
                        except subprocess.TimeoutExpired:
                            continue
                    code = proc.returncode
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                reader.join()
    except subprocess.TimeoutExpired:
        raise CommandError(account.id, "kaggle", "Dataset 上传", "timeout") from None
    except OSError:
        raise CommandError(account.id, "kaggle", "Dataset 上传") from None
    if code:
        raise CommandError(account.id, "kaggle", "Dataset 上传")


def published_manifest_matches(account, directory, slug, work):
    manifest = directory / "manifest.json"
    if not manifest.is_file():
        return False
    with tempfile.TemporaryDirectory(prefix="sc-tts-published-", dir=temp_root(work)) as staging:
        try:
            kaggle(account, ["datasets", "download", slug, "-f", manifest.name, "-p", staging,
                             "--force", "--quiet"], timeout=90)
        except CommandError as error:
            if error.kind == "missing":
                return False
            raise
        remote = Path(staging) / manifest.name
        return remote.is_file() and sha256_file(remote) == sha256_file(manifest)


def publish_dataset(account, directory, slug, note, *, work, state_path, signature, workers=4, chunk_mb=8):
    transaction = state_path.with_name("publish.json")
    current = read_json(transaction, {})
    if current.get("signature") != signature:
        state, prior = dataset_status(account, slug)
        if state is not None:
            with tempfile.TemporaryDirectory(prefix="sc-tts-dataset-info-", dir=temp_root(work)) as folder:
                kaggle(account, ["datasets", "metadata", slug, "-p", folder], timeout=90)
                metadata = read_json(Path(folder) / "dataset-metadata.json")
                if metadata.get("isPrivate") is not True:
                    raise CloudError(f"{account.id} 现有 Kaggle Dataset 未确认是私有的")
        current = {"signature": signature, "mode": "create" if state is None else "version", "prior": prior}
        if read_json(state_path, {}).get("submitted"):
            state_path.unlink()
        atomic_json(transaction, current)
    elif not read_json(state_path, {}).get("submitted"):
        # 提交请求可能已被接受，随后本地进程在保存提交回执前退出。
        status, version = dataset_status(account, slug)
        if status in {"READY", "COMPLETE"} and (current["prior"] is None or (version and version != current["prior"])):
            if published_manifest_matches(account, directory, slug, work):
                state_path.unlink(missing_ok=True)
                return transaction
    stream_upload(account, directory, slug, current["mode"], note, state_path,
                  workers=workers, chunk_mb=chunk_mb)
    deadline = time.monotonic() + DATASET_PROBE_TIME
    while time.monotonic() < deadline:
        state, version = dataset_status(account, slug)
        if state in {"READY", "COMPLETE"} and (current["prior"] is None or (version and version != current["prior"])):
            return transaction
        if state in {"ERROR", "FAILED"}:
            state_path.unlink(missing_ok=True)
            transaction.unlink(missing_ok=True)
            break
        control = kaggle_control.get()
        if control:
            control.pause(10)
        else:
            time.sleep(10)
    raise CommandError(account.id, "kaggle", "Dataset 发布等待")


def sync_kaggle_loras(account, adapters, refs, *, pack, work=WORK, dry_run=False, force=False, identity=None,
                      dtype="int8", workers=4, chunk_mb=8):
    work = Path(work)
    if not account.kaggle.enabled:
        raise CloudError(f"{account.id} Kaggle 未启用")
    fingerprints = adapter_fingerprints(adapters)
    receipt = cache_receipt(work, "kaggle", account, pack)
    username, _ = identity or kaggle_identity(account, dry_run=dry_run)
    slug = pack_slug(username, pack)
    identity_hash = spec_hash(slug)
    staging_root = temp_root(work)
    state_path = work / "uploads" / account.id / pack / "upload-state.json"
    if (not dry_run and not force and receipt.get("identity") == identity_hash
            and receipt.get("dtype") == dtype and receipt.get("adapters") == fingerprints
            and receipt.get("refs") == sorted(refs)):
        return receipt
    cache = ROOT / "work/cache" / f"irodori-lora-{dtype}"
    if dry_run:
        directory = work / "datasets" / account.id / pack
        directory.mkdir(parents=True, exist_ok=True)
        manifest = {"version": 1, "adapters": fingerprints, "refs": sorted(refs), "pack": pack, "dtype": dtype,
                    "estimated_weight_bytes": sum(estimate_adapter_bytes(path, dtype) for path in adapters.values())}
        atomic_json(directory / "dataset-metadata.json",
                    {"title": slug.split("/")[1], "id": slug, "licenses": [{"name": "other"}], "isPrivate": True})
        atomic_json(directory / "manifest.json", manifest)
        return manifest
    if account.example:
        raise CloudError(f"{account.id} 示例配置仅可离线使用")
    with tempfile.TemporaryDirectory(prefix="sc-tts-loras-", dir=staging_root) as directory:
        directory = Path(directory)
        manifest = dataset_directory(directory, slug, adapters, refs, cache_dir=cache, fingerprints=fingerprints,
                                     dtype=dtype, pack=pack)
        transaction = publish_dataset(account, directory, slug, f"Irodori LoRA {pack} ({dtype})", work=work,
            state_path=state_path, signature=spec_hash([identity_hash, manifest]), workers=workers, chunk_mb=chunk_mb)
    receipt = {"host": receipt["host"], "identity": identity_hash, "pack": pack, "dtype": dtype,
               "adapters": fingerprints, "refs": manifest["refs"]}
    atomic_json(cache_path(work, "kaggle", account.id, pack), receipt)
    transaction.unlink(missing_ok=True)
    return receipt


def estimate_adapter_bytes(path, dtype):
    # 只读 safetensors 头。INT8 张量每个元素一字节，每条末维额外保存一个 FP16 比例。
    from math import prod
    from struct import unpack
    with (path / "adapter_model.safetensors").open("rb") as stream:
        header_size, = unpack("<Q", stream.read(8))
        if header_size > 100_000_000:
            raise CloudError("LoRA 文件头超出限制")
        header = json.loads(stream.read(header_size))
    size = 0
    for name, row in header.items():
        if name == "__metadata__":
            continue
        shape = row["shape"]
        if dtype == "int8" and len(shape) >= 2 and row["dtype"] in {"F64", "F32", "F16", "BF16"}:
            size += prod(shape) + 2 * prod(shape[:-1])
        else:
            size += 2 * prod(shape)
    return size


def int8_upload_mb(path):
    # Use the complete cached file size (including metadata) when it matches the source.
    from irodori_lora_engine import adapter_fingerprint, adapter_version
    cached = ROOT / "work/cache/irodori-lora-int8" / path.parent.name / f"{path.name}.safetensors"
    if valid_int8_cache(cached, spec_hash(adapter_fingerprint(path, adapter_version(path)))):
        return cached.stat().st_size / 1e6
    return estimate_adapter_bytes(path, "int8") / 1e6


def estimate_adapter_mb(path):
    return round(estimate_adapter_bytes(path, "bf16") / 1_000_000, 3)


def base_ready(work, account, username=None):
    receipt = cache_receipt(work, "kaggle-base", account)
    return receipt.get("slug") == BASE_SLUG and (username is None or
        receipt.get("identity") == spec_hash(f"{username}/{BASE_SLUG}"))


def write_base_kernel(directory, username):
    slug = f"{username}/{BASE_SLUG}"
    metadata = {"id": slug, "title": BASE_SLUG, "code_file": "build_base.py", "language": "python",
                "kernel_type": "script", "is_private": True, "enable_gpu": False, "enable_internet": True,
                "dataset_sources": [], "competition_sources": [], "kernel_sources": []}
    script = f'''# 在 Kaggle CPU 容器内下载。使用实体文件，挂载产物无需解析 HF 缓存符号链接。
import importlib.metadata
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from huggingface_hub import snapshot_download

REPOS = {{
    {MODEL!r}: ["model.safetensors", "*.json", "tokenizer/*"],
    {CODEC!r}: ["weights.pth", "*.json"],
    {TOKENIZER!r}: ["*.json", "*.safetensors", "*.model", "vocab.txt", "merges.txt"],
}}
REQUIRED = {BASE_FILES!r}
RUNTIME = {list(RUNTIME_PACKAGES.values())!r}
UPSTREAM = {UPSTREAM!r}
SILENTCIPHER = {SILENTCIPHER!r}


def main():
    root = Path("/kaggle/working")
    home, wheels = root / "hf_cache", root / "wheels"
    wheels.mkdir(parents=True, exist_ok=True)
    for repo, patterns in REPOS.items():
        path = home / repo
        snapshot_download(repo, local_dir=path, allow_patterns=patterns, max_workers=8)
        if not (path / REQUIRED[repo]).is_file():
            raise RuntimeError(f"模型缓存缺少 {{repo}} 的必要文件")
        shutil.rmtree(path / ".cache", ignore_errors=True)
    # 保留已有的 Irodori 音频水印。上游按仓库 ID 寻址，需要保留 HF 的 refs 与 snapshots 布局。
    mark = Path(snapshot_download("sony/silentcipher", cache_dir=home / "hub",
                                  allow_patterns=["44_1_khz/73999_iteration/*"]))
    for entry in mark.rglob("*"):
        if entry.is_symlink():
            source = entry.resolve(strict=True)
            entry.unlink()
            os.link(source, entry)
    shutil.rmtree(mark.parent.parent / "blobs", ignore_errors=True)
    if not (mark / "44_1_khz/73999_iteration/hparams.yaml").is_file():
        raise RuntimeError("音频水印缓存不完整")
    pip = [sys.executable, "-m", "pip", "--disable-pip-version-check"]
    env = dict(os.environ, CUDA_VISIBLE_DEVICES="", PIP_NO_CACHE_DIR="1")

    def run(*args):
        subprocess.run([*pip, *map(str, args)], env=env, check=True)

    scratch = root.parent / "temp"
    scratch.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=scratch) as temporary:
        temp = Path(temporary)
        report, constraints = temp / "report.json", temp / "constraints.txt"
        # 继承 Kaggle 的 torch/torchaudio，避免解析到另一个 CUDA 发行版。
        constraints.write_text("\\n".join(f"{{name}}=={{importlib.metadata.version(name)}}"
            for name in ("torch", "torchaudio")), encoding="utf-8")
        git_pkgs = [p for p in RUNTIME if p.startswith("git+")]
        pypi_pkgs = [p for p in RUNTIME if not p.startswith("git+")]
        run("install", "--dry-run", "--report", report, "-c", constraints, *pypi_pkgs, *git_pkgs, SILENTCIPHER)
        dependencies = [f"{{pkg['metadata']['name']}}=={{pkg['metadata']['version']}}"
                        for pkg in json.loads(report.read_text(encoding="utf-8"))["install"]
                        if pkg['metadata']['name'].lower() not in ("silentcipher", "dacvae")]
        if any(p.lower().startswith(("torch==", "torchaudio==", "nvidia-", "triton==")) for p in dependencies):
            raise RuntimeError("预装的 Kaggle PyTorch 不满足依赖")
        if pypi_pkgs or dependencies:
            run("download", "--no-deps", "-d", temp, *pypi_pkgs, *dependencies)
        downloads = sorted(path for path in temp.iterdir() if path not in (report, constraints))
        run("wheel", "--no-deps", "--wheel-dir", wheels, UPSTREAM, SILENTCIPHER, *git_pkgs, *downloads)
    run("install", "--no-index", "--no-deps", "--find-links", wheels, *sorted(wheels.glob("*.whl")))
    subprocess.run([sys.executable, "-c", "from irodori_tts import inference_runtime; import accelerate, dacvae, scipy, silentcipher"],
                   env=dict(env, HF_HUB_OFFLINE="1"), check=True)
    # Optional QA assets live outside the synthesis wheel set.
    try:
        run("wheel", "--wheel-dir", root / "qa_wheels", "faster-whisper", "pykakasi")
        snapshot_download("Systran/faster-whisper-small", local_dir=root / "whisper-small",
                          allow_patterns=["*.json", "*.txt", "model.bin"])
    except Exception:
        print("SC_QA_CACHE_MISSING")
    (root / "sc_base_manifest.json").write_text(json.dumps(
        {{"version": 1, "models": {{repo: f"hf_cache/{{repo}}" for repo in REPOS}},
          "wheels": sorted(p.name for p in wheels.glob("*.whl")), "upstream": UPSTREAM}}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
'''
    compile(script, "build_base.py", "exec")
    atomic_json(directory / "kernel-metadata.json", metadata)
    atomic_write(directory / "build_base.py", lambda stream: stream.write(script))
    return slug


def build_kaggle_base(account, *, work=WORK, dry_run=False):
    if not account.kaggle.enabled:
        raise CloudError(f"{account.id} Kaggle 未启用")
    username, _ = kaggle_identity(account, dry_run=dry_run)
    directory = Path(work) / "base-kernel" / account.id
    slug = write_base_kernel(directory, username)
    if dry_run or base_ready(work, account, username):
        return directory
    pending = directory / "build-state.json"
    identity = spec_hash(slug)
    resumed = read_json(pending, {}).get("identity") == identity
    if not resumed:
        atomic_json(pending, {"identity": identity})
        kaggle(account, ["kernels", "push", "-p", directory], timeout=180)
    try:
        status = poll_kernel(account, slug, on_running=lambda: None)
    except CommandError as error:
        if not resumed or error.kind != "missing":
            raise
        kaggle(account, ["kernels", "push", "-p", directory], timeout=180)
        status = poll_kernel(account, slug, on_running=lambda: None)
    if status != "COMPLETE":
        pending.unlink(missing_ok=True)
        raise CommandError(account.id, "kaggle", "底座 Kernel 运行")
    receipt = cache_receipt(work, "kaggle-base", account)
    atomic_json(cache_path(work, "kaggle-base", account.id),
                {"host": receipt["host"], "identity": identity, "slug": BASE_SLUG})
    pending.unlink(missing_ok=True)
    return directory


def zip_refs(refs):
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for name, asset in sorted(refs.items()):
            if sha256_file(asset.path) != asset.digest:
                raise CloudError("参考音在打包期间发生变化")
            archive.write(asset.path, name)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def write_kernel(directory, account, spec, *, username, datasets=(), base=None, extras=None,
                 extra_dataset=None, resume=None, attempt=1, expires=None):
    validate_spec(spec)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    suffix = spec_hash([spec["job_id"], spec["shard_id"]])[:18]
    title = f"sc-tts-{suffix}-{attempt}"
    slug = f"{username}/{title}"
    shape = "NvidiaTeslaT4" if account.kaggle.accelerator.casefold() == "nvidiateslat4x2" else account.kaggle.accelerator
    datasets = list(datasets) + ([extra_dataset] if extra_dataset else [])
    metadata = {"id": slug, "title": title, "code_file": "kernel.py", "language": "python", "kernel_type": "script",
                "is_private": True, "enable_gpu": True, "enable_internet": True, "machine_shape": shape,
                "dataset_sources": datasets, "competition_sources": [],
                "kernel_sources": list(dict.fromkeys(source for source in (base, resume) if source))}
    payload = base64.b64encode(zlib.compress(json.dumps(spec, ensure_ascii=False).encode(), 9)).decode("ascii")
    worker_source = WORKER.read_text(encoding="utf-8").rsplit('\nif __name__ == "__main__":', 1)[0]
    if spec.get("mix"):
        from speech_readings import _eidolon_readings
        files = {name + ".py": ((MODULE_DIR if name == "cloud_tts_qa" else ROOT) / (name + ".py")).read_text(encoding="utf-8")
                 for name in ("speech_qa_checks", "speech_acoustics", "speech_review", "speech_readings",
                              "speech_text", "character_dictionary", "cloud_tts_qa")}
        files["qa_readings.json"] = json.dumps(_eidolon_readings(), ensure_ascii=False)
        bundle = base64.b64encode(zlib.compress(json.dumps(files, ensure_ascii=False).encode(), 9)).decode()
        worker_source += f"\nQA_BUNDLE = {bundle!r}\n"
    if expires:
        worker_source += f"\nMIX_EXPIRES = {float(expires)!r}\n"
    entry = worker_source + (
        "\n\nif __name__ == '__main__':\n"
        "    try:\n"
        f"        kaggle_main({payload!r}, asset_zip={extras!r}, "
        f"resume_kernel={resume.split('/')[1] if resume else None!r})\n"
        "    except Exception as exc:\n"
        "        print(f'SC_WORKER_ERROR {type(exc).__name__}', flush=True)\n"
        "        raise SystemExit(1) from None\n")
    if len(entry.encode()) > MAX_KERNEL_BYTES:
        raise CloudError("Kaggle 入口大小超限，请缩小分片或改用私有输入 Dataset")
    compile(entry, "kernel.py", "exec")
    atomic_json(directory / "spec.json", spec)
    atomic_json(directory / "kernel-metadata.json", metadata)
    atomic_write(directory / "kernel.py", lambda stream: stream.write(entry))
    return slug, shape


def verify_archive(archive, spec, directory, *, require_complete=True, require_archive_hash=False):
    """在独立目录解包，校验项目、任务指纹、每个 WAV 声道/长度与 SHA256。"""
    expected, fingerprint = expected_outputs(spec), spec_hash(spec)
    archive, directory = Path(archive), Path(directory)
    sidecar = archive.with_suffix(".sha256")
    if require_archive_hash or sidecar.is_file():
        if sidecar.stat().st_size > 256 or sidecar.read_text(encoding="ascii").strip() != sha256_file(archive):
            raise CloudError("云端 ZIP SHA256 校验失败")
    directory.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as source:
        entries = source.infolist()
        names = {entry.filename for entry in entries}
        if len(entries) != len(names) or len(entries) > len(expected) + 1:
            raise CloudError("云端 ZIP 文件清单无效")
        if source.getinfo("manifest.json").file_size > 64 * 1024**2:
            raise CloudError("云端结果清单过大")
        manifest = json.loads(source.read("manifest.json"))
        if (manifest.get("version") != 1 or manifest.get("spec_sha256") != fingerprint
                or any(manifest.get(field) != spec[field] for field in ("project", "job_id", "shard_id"))
                or type(manifest.get("completed")) is not bool
                or (require_complete and not manifest["completed"])):
            raise CloudError("云端结果与任务清单不匹配")
        lengths = {row["id"]: len(row["chunks"]) for row in spec["tasks"]}
        records = manifest["records"]
        seen = set()
        for row in records:
            key = row["line_id"], row["take"]
            name = expected.get(key)
            if (type(row["take"]) is not int or not name or name != row["filename"] or key in seen
                    or source.getinfo(name).file_size > lengths[row["line_id"]] * 4_000_000):
                raise CloudError("云端结果包含未知或重复 WAV")
            def receive(stream):
                with source.open(name) as data:
                    shutil.copyfileobj(data, stream)
            atomic_write(directory / name, receive, binary=True)
            if not verified_record(row, directory, expected, fingerprint):
                raise CloudError("云端 WAV SHA256 或格式校验失败")
            seen.add(key)
        if names != {"manifest.json", *(expected[key] for key in seen)} or (
                manifest["completed"] and seen != expected.keys()):
            raise CloudError("云端结果包缺少候选音频或包含未登记文件")
        atomic_json(directory / "manifest.json", manifest)
        return manifest


def poll_kernel(account, slug, *, on_running, control=None):
    started = time.monotonic()
    deadline = started + KERNEL_WAIT
    previous = None
    last_heartbeat = started
    transient_errors = 0
    while time.monotonic() < deadline:
        if control:
            control.check()
        try:
            raw = kaggle(account, ["kernels", "status", slug], timeout=control.limit(20) if control else 120)
            transient_errors = 0
        except CommandError as error:
            if error.kind == "missing" or transient_errors >= 5:
                raise
            transient_errors += 1
            if control:
                control.pause(15)
            else:
                time.sleep(15)
            continue
        match = re.search(r'has status "(?:KernelWorkerStatus\.)?([A-Za-z_]+)"', raw, re.I)
        status = match[1].upper() if match else None
        if status not in KAGGLE_STATES:
            raise CommandError(account.id, "kaggle", "Kernel 状态")
        now = time.monotonic()
        if status != previous:
            if control:
                control.stage = status.lower()
            emit(f"{account.id} Kaggle {status}")
            previous = status
            last_heartbeat = now
        elif (not control or control.events is None) and status in {"QUEUED", "RUNNING"} and now - last_heartbeat >= 60:
            emit(f"{account.id} Kaggle {status} · 已耗时 {(now - started) / 60:.1f} min")
            last_heartbeat = now
        if status == "RUNNING":
            on_running()
            if control:
                control.stage = "loading" if control.start is None else "inference"
                try:
                    log = kaggle(account, ["kernels", "logs", slug, "--follow"], timeout=control.limit(8))
                    if "SC_INFERENCE_START" in log or "SC_PROGRESS gpu=" in log:
                        control.started()
                        control.progress(log)
                except CommandError:
                    pass  # A running container alone does not prove inference.

        elif status in {"COMPLETE", "ERROR", "CANCEL_ACKNOWLEDGED", "CANCELLED", "INACTIVE"}:
            if control and status == "COMPLETE":
                control.started()
                control.stage = "download"
            return status
        if control:
            control.pause(10)
        else:
            time.sleep(25)
    raise CommandError(account.id, "kaggle", "Kernel 轮询", "timeout")



def run_kaggle_shard(account, spec, directory, *, work=WORK, refs=None, cached_refs=(), dry_run=False,
                     stats=None, identity=None, packs=()):
    directory, work = Path(directory), Path(work)
    stats = stats if stats is not None else Stats()
    username, _ = identity or kaggle_identity(account, dry_run=dry_run)
    datasets = [pack_slug(username, pack) for pack in packs]
    base = f"{username}/{BASE_SLUG}" if base_ready(work, account, None if dry_run else username) else None
    extra_refs = {name: asset for name, asset in (refs or {}).items() if name not in cached_refs}
    extras = zip_refs(extra_refs) if extra_refs else None
    extra_dataset = None
    if extras and len(extras) > MAX_KERNEL_BYTES - 512 * 1024:
        extra_dataset = f"{username}/sc-tts-input-{spec_hash(spec)[:18]}"
        extras = None
        if not dry_run:
            with tempfile.TemporaryDirectory(prefix="sc-tts-input-", dir=temp_root(work)) as staging:
                folder = Path(staging)
                atomic_json(folder / "dataset-metadata.json", {"id": extra_dataset, "title": extra_dataset.split("/")[1],
                            "licenses": [{"name": "other"}], "isPrivate": True})
                for name, asset in extra_refs.items():
                    link_or_copy(asset.path, folder / f"ref-{Path(name).stem}.wav")
                atomic_json(folder / "manifest.json", {"refs": sorted(extra_refs)})
                state = directory / "input-upload" / "upload-state.json"
                publish_dataset(account, folder, extra_dataset, "Private synthetic speech job references", work=work,
                    state_path=state, signature=spec_hash([extra_dataset, sorted(extra_refs)]))

    if dry_run:
        write_kernel(directory, account, spec, username=username, datasets=datasets, base=base, extras=extras,
                     extra_dataset=extra_dataset)
        if extra_dataset:
            atomic_json(directory / "extra-dataset.json", {"id": extra_dataset, "references": sorted(extra_refs)})
        return None

    control = stats.control
    if control:
        control.check()
    state_path = directory / "kaggle-run.json"
    state = read_json(state_path, {})
    attempt = state.get("attempt", 1)
    previous = state.get("title") if state.get("status") == "partial" else state.get("resume")
    if state.get("status") in {"partial", "failed"}:
        attempt += 1
    resume = f"{username}/{safe_id(previous)}" if previous else None
    slug, shape = write_kernel(directory, account, spec, username=username, datasets=datasets, base=base, extras=extras,
                             extra_dataset=extra_dataset, resume=resume, attempt=attempt,
                             expires=time.time()+control.limit(KERNEL_WAIT) if control else None)
    title = slug.split("/")[1]
    state = {"attempt": attempt, "title": title, "status": state.get("status"), "resume": previous}
    def running():
        if stats.started_at is None:
            stats.started_at = utcnow()

    stats.pending = True
    try:
        if control:
            control.stage = "queued"
            control.check()
        if state["status"] not in {"submitting", "submitted", "complete"}:
            state["status"] = "submitting"
            atomic_json(state_path, state)
            push_kaggle_shard(account, directory, shape, base, control=control)
            state["status"] = "submitted"
            atomic_json(state_path, state)
        try:
            status = poll_kernel(account, slug, on_running=running, control=control)
        except CommandError as exc:
            if exc.kind != "missing" or state["status"] != "submitting":
                raise
            push_kaggle_shard(account, directory, shape, base, control=control)
            state["status"] = "submitted"
            atomic_json(state_path, state)
            status = poll_kernel(account, slug, on_running=running, control=control)
    except BaseException:
        if (control and state["status"] in {"submitting", "submitted"}
                and (spec.get("mix") or control.reason or control.clock() >= control.deadline)):
            # The CLI exposes deletion by slug, but no session id for a queued push.
            # Only this job's unique, unstarted scratch kernel can be withdrawn.
            if control.start is None:
                control.cancel("排队超时" if control.clock() >= control.deadline else "提交或轮询失败")
                control.released = False
                expected = f"sc-tts-{spec_hash([spec['job_id'], spec['shard_id']])[:18]}-{attempt}"
                if slug == f"{username}/{expected}":
                    try:
                        kaggle(account, ["kernels", "delete", slug, "--yes"], timeout=30)
                        control.released = True
                    except CommandError as exc:
                        control.released = exc.kind == "missing"
                state["status"] = "failed"
                state["withdrawn"] = control.released
                if control.reason == "排队超时":
                    state["reason"] = "queue-timeout"
                atomic_json(state_path, state)
        raise
    finally:
        stats.ended_at = utcnow()
        if stats.started_at:
            stats.gpu_minutes = (stats.ended_at - stats.started_at).total_seconds() / 60
    if status != "COMPLETE":
        stats.pending = False
        state["status"] = "failed"
        atomic_json(state_path, state)
        raise CommandError(account.id, "kaggle", "Kernel 运行")
    canonical = directory / "download"
    pulled = canonical / f"attempt-{attempt}"
    pulled.mkdir(parents=True, exist_ok=True)
    kaggle(account, ["kernels", "output", slug, "-p", pulled, "--force", "--quiet",
                     "--file-pattern", r"^(?:out_shard|partial_shard)\.(?:zip|sha256)$"], timeout=600)
    complete = pulled / "out_shard.zip"
    archive = complete if complete.is_file() else pulled / "partial_shard.zip"
    manifest = verify_archive(archive, spec, directory / "verified", require_complete=archive == complete,
                              require_archive_hash=True)
    for path in (archive.with_suffix(".sha256"), archive):
        os.replace(path, canonical / path.name)
    stats.manifest = manifest
    elapsed = number(manifest["run_seconds"])
    stats.started_at = timestamp(manifest["started_at"])
    stats.ended_at = stats.started_at + timedelta(seconds=elapsed)
    stats.gpu_minutes = elapsed / 60
    stats.pending = False
    state["status"] = "complete" if manifest["completed"] else "partial"
    atomic_json(state_path, state)
    if not manifest["completed"]:
        raise CommandError(account.id, "kaggle", "Kernel 部分完成")
    return manifest


def push_kaggle_shard(account, directory, shape, base, *, control=None):
    args = ["kernels", "push", "-p", directory, "--accelerator", shape]
    try:
        kaggle(account, args, timeout=control.limit(180) if control else 180)
    except CommandError as error:
        if not base or error.kind != "base_source":
            raise
        path = directory / "kernel-metadata.json"
        metadata = read_json(path)
        metadata["kernel_sources"].remove(base)
        atomic_json(path, metadata)
        emit(f"{account.id} Kaggle 底座挂载暂不可用，使用联网加载")
        kaggle(account, args, timeout=control.limit(180) if control else 180)


def make_colab_bundle(directory, spec):
    validate_spec(spec)
    directory.mkdir(parents=True, exist_ok=True)
    atomic_json(directory / "spec.json", spec)
    with zipfile.ZipFile(directory / "bundle.zip", "w", compression=zipfile.ZIP_DEFLATED) as bundle:
        bundle.write(directory / "spec.json", "spec.json")


def colab_cache_plan(adapters, refs):
    fingerprints = adapter_fingerprints(adapters)
    paths = {f"adapters/{aid}": spec_hash(fingerprint) for aid, fingerprint in fingerprints.items()}
    paths.update({name: asset.digest for name, asset in refs.items()})
    return fingerprints, paths


def colab_cache_status(account, root, paths):
    code = f"""import json
from pathlib import Path
root = Path({root!r})
root.mkdir(parents=True, exist_ok=True)
for name, digest in {paths!r}.items():
    path = root / name
    if name.startswith('adapters/'):
        tag = path / '.stamp'
        good = (path / 'adapter_model.safetensors').is_file() and (path / 'adapter_config.json').is_file()
        good = good and tag.is_file() and tag.read_text() == digest
    else:
        good = path.is_file()
    if not good:
        print('SC_MISSING ' + name)
print('SC_OK')
"""
    markers = colab(account, "exec", "--timeout", "0", stdin=code, timeout=180, required_marker="SC_OK")
    return {line.removeprefix("SC_MISSING ") for line in markers if line.startswith("SC_MISSING ")}


def transfer_colab(account, command, source, target, *, timeout=300):
    for attempt in range(3):
        try:
            return colab(account, command, source, target, timeout=timeout)
        except CommandError:
            if attempt == 2:
                raise
            time.sleep(2 ** attempt)


def upload_colab_archive(account, archive, remote):
    """限制 Contents API 的单次 base64 请求体和本机峰值内存。"""
    if archive.stat().st_size <= COLAB_PART_BYTES:
        return transfer_colab(account, "upload", archive, remote.lstrip("/"))
    part = archive.with_suffix(".part")
    count = 0
    with archive.open("rb") as source:
        for block in iter(lambda: source.read(COLAB_PART_BYTES), b""):
            part.write_bytes(block)
            transfer_colab(account, "upload", part, f"{remote.lstrip('/')}.part{count}")
            count += 1
    code = f"""from pathlib import Path
import shutil
archive = Path({remote!r})
with archive.open('wb') as output:
    for i in range({count}):
        path = Path(str(archive) + '.part' + str(i))
        with path.open('rb') as source:
            shutil.copyfileobj(source, output)
        path.unlink()
print('SC_OK')
"""
    colab(account, "exec", "--timeout", "0", stdin=code, timeout=1800, required_marker="SC_OK")


def download_colab_archive(account, source, target, remote):
    code = f"""from pathlib import Path
source = Path({source!r})
folder = Path({remote!r})
with source.open('rb') as stream:
    count = 0
    for block in iter(lambda: stream.read({COLAB_PART_BYTES}), b''):
        (folder / ('result.part' + str(count))).write_bytes(block)
        count += 1
print('SC_PARTS', count)
print('SC_OK')
"""
    markers = colab(account, "exec", "--timeout", "0", stdin=code, timeout=900, required_marker="SC_OK")
    counts = [int(line.split()[1]) for line in markers if line.startswith("SC_PARTS ")]
    if len(counts) != 1:
        raise CommandError(account.id, "colab", "ZIP 分片")
    def receive(output):
        part = target.with_suffix(".part")
        try:
            for i in range(counts[0]):
                transfer_colab(account, "download", f"{remote.lstrip('/')}/result.part{i}", part)
                with part.open("rb") as stream:
                    shutil.copyfileobj(stream, output)
        finally:
            part.unlink(missing_ok=True)
    atomic_write(target, receive, binary=True)


def upload_colab_cache(account, root, remote, missing, paths, adapters, refs, *, dtype="int8"):
    with tempfile.TemporaryDirectory(prefix="sc-tts-colab-", dir=temp_root(WORK)) as tmp:
        staging = Path(tmp)
        archive = staging / "cache.zip"
        with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_STORED) as package:
            files = {}
            for relative in sorted(missing):
                if relative in refs:
                    asset = refs[relative]
                    if sha256_file(asset.path) != asset.digest:
                        raise CloudError("参考音在打包期间发生变化")
                    files[relative] = asset.digest
                    package.write(asset.path, relative)
                    continue
                aid = relative.split("/")[1]
                materialize_adapter(adapters[aid], staging / aid, ROOT / "work/cache" / f"irodori-lora-{dtype}",
                                    dtype=dtype)
                for suffix, filename in ((".json", "adapter_config.json"),
                                         (".safetensors", "adapter_model.safetensors")):
                    path = (staging / aid).with_suffix(suffix)
                    name = f"{relative}/{filename}"
                    files[name] = sha256_file(path)
                    package.write(path, name)
        upload_colab_archive(account, archive, f"{remote}/cache.zip")
    code = f"""from pathlib import Path
import hashlib, os, shutil, zipfile
root = Path({root!r})
with zipfile.ZipFile({(remote + "/cache.zip")!r}) as package:
    for name, digest in {files!r}.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        pending = path.with_suffix('.pending')
        with package.open(name) as source, pending.open('wb') as target:
            shutil.copyfileobj(source, target)
        with pending.open('rb') as source:
            hasher = hashlib.sha256()
            for block in iter(lambda: source.read(1024 * 1024), b''):
                hasher.update(block)
            assert hasher.hexdigest() == digest
        os.replace(pending, path)
for name, stamp in {dict((name, paths[name]) for name in missing if name.startswith("adapters/"))!r}.items():
    (root / name / '.stamp').write_text(stamp)
print('SC_OK')
"""
    colab(account, "exec", "--timeout", "0", stdin=code, timeout=3600, required_marker="SC_OK")


def colab_batches(account, spec, directory, remote, persistent, cache_root, stats, stage):
    """One VM, one loaded model, one verified archive per tail claim."""
    control = stats.control
    stage("loading")
    setup = f"""import sys, json
from pathlib import Path
sys.path.insert(0, {remote!r})
import cloud_tts_worker as sc_worker
sc_warm = sc_worker.colab_prepare({remote!r}, {spec['quant']!r})
print('SC_OK')
"""
    colab(account, "exec", "--timeout", "0", stdin=setup, stream=True,
          timeout=KERNEL_WAIT, required_marker="SC_OK")
    summary = stats.manifest = dict(records=[], gpu_stats=[], run_seconds=0, completed=False)
    while True:
        control.check()
        batch = control.request_batch()
        if not batch:
            if not summary["records"]:
                control.cancel("已无待领句")
            summary["completed"] = True
            return summary
        sid = batch["shard_id"]
        folder = directory / sid
        folder.mkdir(parents=True, exist_ok=True)
        atomic_json(folder / "spec.json", batch)
        target = f"{persistent}/{sid}"
        stage("batch-upload")
        transfer_colab(account, "upload", folder / "spec.json", f"{remote.lstrip('/')}/batch.json")
        script = f"""sc_batch = json.loads(Path({remote!r}, 'batch.json').read_text('utf8'))
sc_result = sc_worker.colab_batch(sc_batch, {cache_root!r}, {target!r}, sc_warm)
if not sc_result['completed']:
    print('SC_WORKER_EXIT 2')
print('SC_OK')
"""
        stage("worker")
        markers = colab(account, "exec", "--timeout", "0", stdin=script, stream=True,
                        timeout=KERNEL_WAIT, required_marker="SC_OK")
        stage("download")
        complete = "SC_WORKER_EXIT 2" not in markers
        name = "out_shard" if complete else "partial_shard"
        pulled = folder / "download"
        pulled.mkdir(parents=True, exist_ok=True)
        download_colab_archive(account, f"{target}/{name}.zip", pulled / f"{name}.zip", remote)
        transfer_colab(account, "download", f"{target.lstrip('/')}/{name}.sha256", pulled / f"{name}.sha256")
        result = verify_archive(pulled / f"{name}.zip", batch, folder / "verified",
                                require_complete=complete, require_archive_hash=True)
        summary["run_seconds"] += result["run_seconds"]
        summary["records"].extend(result["records"])
        summary["gpu_stats"].extend(result.get("gpu_stats", []))
        control.deliver(folder / "verified", result)
        if not complete:
            raise CommandError(account.id, "colab", "worker 部分完成")


def run_colab_shard(account, spec, directory, *, work=WORK, adapters=None, refs=None, dry_run=False,
                    stats=None, drive=False):
    directory, work = Path(directory), Path(work)
    stats = stats if stats is not None else Stats()
    make_colab_bundle(directory, spec)
    if dry_run:
        return None
    if account.example:
        raise CloudError(f"{account.id} 示例配置仅可离线使用")
    adapters, refs = adapters or {}, refs or {}
    fingerprints, paths = colab_cache_plan(adapters, refs)
    shard_token = spec_hash([spec["job_id"], spec["shard_id"]])[:24]
    remote = f"/content/sc-tts-{shard_token}"
    persistent = f"{DRIVE}/jobs/{shard_token}" if drive else f"/content/sc-out/{shard_token}"
    cache_root = f"{DRIVE}/lora-bf16" if drive else "/content/sc-cache/lora-int8"
    primary = None
    allocation_requested = False
    control = stats.control
    mixed = spec.get("mix", False)

    def stage(name, status="running"):
        nonlocal current
        if control and status == "running":
            control.check()
        current = name
        if control:
            control.stage = name
        # Never persist subprocess output, OAuth links, session names or exceptions.
        atomic_json(directory / "colab-stage.json", {"account": account.id, "stage": name,
                    "status": status, "at": utcnow().isoformat()})
        return name

    current = stage("cleanup")
    context = _colab_control.set(control)
    try:
        # 若上次控制器异常退出，先释放这个专用会话名下残留的 VM。
        colab(account, "stop", timeout=20 if mixed else 120)
        current = stage("allocation")
        allocation_requested = True
        while True:
            try:
                colab(account, "new", "--gpu", "T4", timeout=120 if control else 240)
                break
            except CommandError as error:
                if error.kind == "allocation-limited":
                    mark_cooldown(account.id, account.colab.cooldown_hours, path=work / "ledger.json")
                    raise
                if not control or error.kind != "timeout":
                    raise
                control.check()
                colab(account, "stop", timeout=20)
                control.pause(30)
        stats.started_at = utcnow()
        if drive:
            current = stage("drive")
            extras = {"SC_COLAB_DRIVE_CONSENT": str(work / f"DRIVE_AUTH_NEEDED_{account.id}.txt")}
            colab(account, "drivemount", timeout=650, stream=True, extras=extras)
        current = stage("init")
        init = f"from pathlib import Path\nPath({remote!r}).mkdir(parents=True, exist_ok=True)\nprint('SC_OK')\n"
        if drive:
            init = "import os\nassert os.path.isdir('/content/drive/MyDrive')\n" + init
        colab(account, "exec", "--timeout", "0", stdin=init, timeout=120, required_marker="SC_OK")
        current = stage("cache")
        # A newly allocated VM cannot reuse any previous session's receipt.
        missing = colab_cache_status(account, cache_root, paths) if drive else set(paths)
        if not missing.issubset(paths):
            raise CloudError(f"{account.id} Colab 缓存回执无效")
        if missing:
            upload_colab_cache(account, cache_root, remote, missing, paths, adapters, refs,
                               dtype="bf16" if drive else "int8")
        if drive:
            receipt = cache_receipt(work, "colab", account)
            receipt.setdefault("adapters", {}).update(fingerprints)
            receipt["refs"] = sorted(set(receipt.get("refs", ())) | set(refs))
            atomic_json(cache_path(work, "colab", account.id), receipt)
        if mixed:
            transfer_colab(account, "upload", WORKER, f"{remote.lstrip('/')}/cloud_tts_worker.py")
            result = colab_batches(account, spec, directory, remote, persistent, cache_root, stats, stage)
            stage(current, "complete")
            return result
        transfer_colab(account, "upload", directory / "bundle.zip", f"{remote.lstrip('/')}/bundle.zip")
        transfer_colab(account, "upload", WORKER, f"{remote.lstrip('/')}/cloud_tts_worker.py")
        script = f"""from pathlib import Path
import subprocess, sys, zipfile
here = Path({remote!r})
with zipfile.ZipFile(here / 'bundle.zip') as bundle:
    (here / 'spec.json').write_bytes(bundle.read('spec.json'))
cmd = [sys.executable, '-u', str(here / 'cloud_tts_worker.py'), '--spec', str(here / 'spec.json'),
       '--assets', {cache_root!r}, '--out', {persistent!r}]
# Forward progress via the notebook output stream, not the VM process console.
with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace") as child:
    for line in child.stdout:
        if line.strip() == "SC_INFERENCE_START" or line.startswith("SC_PROGRESS "):
            print(line.strip(), flush=True)
    rc = child.wait()
print('SC_WORKER_EXIT', rc)
if rc in (0, 2):
    print('SC_OK')
"""
        current = stage("worker")
        markers = colab(account, "exec", "--timeout", "0", stdin=script, timeout=KERNEL_WAIT, stream=True,
                        required_marker="SC_OK")
        if control:
            control.started()  # Completed worker, even if the CLI buffered its output.
        current = stage("download")
        complete = "SC_WORKER_EXIT 2" not in markers
        name = "out_shard" if complete else "partial_shard"
        pulled = directory / "download"
        pulled.mkdir(parents=True, exist_ok=True)
        download_colab_archive(account, f"{persistent}/{name}.zip", pulled / f"{name}.zip", remote)
        transfer_colab(account, "download", f"{persistent.lstrip('/')}/{name}.sha256", pulled / f"{name}.sha256")
        stats.manifest = verify_archive(pulled / f"{name}.zip", spec, directory / "verified",
                                        require_complete=complete, require_archive_hash=True)
        if not complete:
            raise CommandError(account.id, "colab", "worker 部分完成")
        stage(current, "complete")
        return stats.manifest
    except BaseException as exc:
        primary = exc
        reason = exc.kind if isinstance(exc, CommandError) else "failed"
        if reason in {"failed", "timeout", "limited"}:
            reason = f"{current}-{reason}"
        if control and control.reason:
            reason = "cancelled"
        elif isinstance(exc, KeyboardInterrupt):
            reason = "cancelled"
        if isinstance(exc, CommandError):
            exc.reason = reason
        stage(current, reason)
        raise
    finally:
        _colab_control.reset(context)
        if allocation_requested:
            stop_error = None
            for _ in range(3):
                try:
                    colab(account, "stop", timeout=15 if control else 120)
                    stop_error = None
                    break
                except CommandError as error:
                    stop_error = error
            stats.ended_at = utcnow()
            if stats.started_at:
                stats.gpu_minutes = (stats.ended_at - stats.started_at).total_seconds() / 60
            if control:
                control.released = stop_error is None
            if stop_error:
                emit(f"{account.id} Colab VM 停止未获确认")
                if primary is None:
                    raise stop_error

