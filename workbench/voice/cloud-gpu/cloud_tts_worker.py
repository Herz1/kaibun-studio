"""Irodori v4-Large 云端 worker，文件校验与自检支持纯 CPU。"""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import gc
import hashlib
import importlib.util
import json
import math
import multiprocessing
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import wave
import zipfile

MODEL = "Aratako/Irodori-TTS-v4-Large"
CODEC = "Aratako/Semantic-DACVAE-Japanese-32dim"
TOKENIZER = "sbintuitions/modernbert-ja-310m"
UPSTREAM = "git+https://github.com/Aratako/Irodori-TTS.git@89f9d8fbd4d51ea019867ee1197725ede1df13c5"
SILENTCIPHER = "git+https://github.com/SesameAILabs/silentcipher.git@d46d7d0893a583d8968ab3a6626e2289faec9152"
BASE_SLUG = "sc-irodori-base-v4"
BASE_MANIFEST = "sc_base_manifest.json"
BASE_FILES = {MODEL: "model.safetensors", CODEC: "weights.pth", TOKENIZER: "tokenizer_config.json"}
RUNTIME_PACKAGES = {"safetensors": "safetensors>=0.7", "soundfile": "soundfile>=0.12", "scipy": "scipy",
                    "huggingface_hub": "huggingface-hub>=0.34", "accelerate": "accelerate",
                    "dacvae": "git+https://github.com/facebookresearch/dacvae.git@414c20785fc3a28373073ea8ef7a1316eeeaca6e",
                    "transformers": "transformers>=5.12.1,<6", "sentencepiece": "sentencepiece>=0.1.99"}
LORA_INT8 = "per_row_int8_v1"
SCALE_SUFFIX = ".__scale"
GIB = 1 << 30
SAMPLE_RATE = 48000
MAX_CHARS = 45
JOIN_GAP = .16
PROJECTION = re.compile(r"base_model\.model\.((?!duration_predictor\.).+?)\.lora_([AB])(?:\.default)?\.weight")
DURATION = re.compile(r"base_model\.model\.duration_predictor\.(?:modules_to_save\.default\.)?(.+)")


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def spec_hash(spec):
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def token(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_-]{0,119}", value):
        raise ValueError("ID 格式无效")
    return value


def wav_name(project, line_id, take):
    return f"{token(project)}-lora-{token(line_id)}-t{take}.wav"


def split_text(text, limit=MAX_CHARS):
    chunks = []
    for sentence in re.split(r"(?<=[。！？!?])", text.strip()):
        sentence = sentence.strip()
        while sentence:
            if chunks and len(chunks[-1]) + len(sentence) <= limit:
                chunks[-1] += sentence
                break
            end = min(len(sentence), limit)
            if len(sentence) > limit:
                pause = max(sentence.rfind(mark, 0, limit) for mark in "、，,　 ")
                if pause >= limit // 2:
                    end = pause + 1
            chunks.append(sentence[:end])
            sentence = sentence[end:].lstrip()
    return chunks


def trim_wav_bounds(wav, sr):
    # 与 produce_lora_film.trim_wav_bounds 对齐，远端不依赖 studio。
    import numpy as np
    if wav.size < sr // 10:
        return wav
    mono = wav if wav.ndim == 1 else wav.mean(axis=1)
    peak = float(np.max(np.abs(mono)))
    if peak < 1e-4:
        return mono
    win = max(1, int(sr * .02))
    frames = mono[:len(mono) // win * win].reshape(-1, win)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    active = np.where(rms >= max(peak * (10 ** (-32 / 20)), .002))[0]
    if active.size == 0:
        return mono
    start = max(0, int(active[0] * win - sr * .04))
    end = min(len(mono), int((active[-1] + 1) * win + sr * .12))
    return mono[start:end]


def join_audio(parts):
    import numpy as np
    gap = np.zeros(round(SAMPLE_RATE * JOIN_GAP), dtype="float32")
    return np.concatenate([segment for i, part in enumerate(parts) for segment in ((gap, part) if i else (part,))])


def split_devices(tasks, gpu_count):
    roles = defaultdict(list)
    for task in tasks:
        roles[task["character"]].append(task)
    total_units = sum(len(t["chunks"]) * t["takes"] for t in tasks)
    count = min(gpu_count, len(tasks)) if gpu_count >= 2 and (len(tasks) >= 2 and total_units >= 2) else 1
    def weight(group):
        return sum(len(t["chunks"]) * t["takes"] for t in group)
    def assign(groups):
        bins, loads = [[] for _ in range(count)], [0] * count
        for group in sorted(groups, key=weight, reverse=True):
            idx = loads.index(min(loads))
            bins[idx].extend(group)
            loads[idx] += weight(group)
        return bins, loads
    if count == 1:
        return [list(tasks)] if tasks else []
    # 先按角色聚合减少 LoRA 切换；若双卡负载不均超过 25% 且差值 ≥2 单元，则拆开大角色榨满双卡。
    bins, loads = assign(list(roles.values()))
    if len(roles) < count or (min(loads) == 0) or (max(loads) > min(loads) * 1.25 and max(loads) - min(loads) >= 2):
        # 保留角色相近顺序按句均分，兼顾负载均衡与最小切换次数。
        ordered = sorted(tasks, key=lambda t: (-len(t["chunks"]) * t["takes"], t["character"], t["id"]))
        bins, _ = assign([[t] for t in ordered])
    return [bucket for bucket in bins if bucket]


def parse_adapter_key(key):
    match = PROJECTION.fullmatch(key)
    if match:
        return match.groups()
    match = DURATION.fullmatch(key)
    if match:
        return "duration_predictor." + match[1], None
    raise ValueError("不支持的 LoRA tensor key")


def fold_weight(weight, a, b, scale):
    import torch
    return torch.addmm(weight.float(), b.float(), a.float(), alpha=scale).to(weight.dtype)


def wav_duration(path):
    with wave.open(str(path), "rb") as stream:
        frames = stream.getnframes()
        if (stream.getframerate(), stream.getnchannels(), stream.getsampwidth()) != (SAMPLE_RATE, 1, 2):
            raise ValueError("WAV 必须为 48 kHz 单声道 PCM_16")
        if not frames or len(stream.readframes(frames)) != frames * 2:
            raise ValueError("WAV 数据不完整")
    return frames / SAMPLE_RATE


def validate_spec(spec):
    if spec["version"] != 1:
        raise ValueError("任务版本无效")
    for field in ("project", "job_id", "shard_id"):
        token(spec[field])
    if spec.get("quant", "auto") not in {"auto", "none", "int8"} or not spec["tasks"]:
        raise ValueError("任务参数无效")
    seen = set()
    for task in spec["tasks"]:
        line_id = token(task["id"]).casefold()
        for field in ("character", "voice"):
            token(task[field])
        if task.get("adapter"):
            token(task["adapter"])
            if not re.fullmatch(r"[a-f0-9]{64}", task.get("adapter_version") or ""):
                raise ValueError("LoRA 版本指纹无效")
        if line_id in seen or type(task["takes"]) is not int or not 1 <= task["takes"] <= 100:
            raise ValueError("台词重复或候选次数无效")
        seen.add(line_id)
        chunks = task["chunks"]
        if (not isinstance(task["text"], str) or not task["text"].strip() or not chunks
                or any(not isinstance(c, str) or not c.strip() or len(c) > MAX_CHARS for c in chunks)):
            raise ValueError("合成文本或分块无效")
        if type(task["seed"]) is not int or not 1 <= task["steps"] <= 200:
            raise ValueError("随机种子或步数无效")
        for key in ("cfgCaption", "cfgSpeaker", "durationScale"):
            val = task.get(key)
            if val is not None and (not isinstance(val, (int, float)) or not math.isfinite(val) or val <= 0):
                raise ValueError("推理数值参数无效")
        refs = task.get("refs", [])
        if not isinstance(refs, list) or any(not re.fullmatch(r"refs/[a-f0-9]{64}\.wav", r) for r in refs):
            raise ValueError("参考音 ID 无效")
        if not refs and not task.get("no_ref"):
            raise ValueError("缺少参考音")
    return spec


def expected_outputs(spec):
    return {(task["id"], take): wav_name(spec["project"], task["id"], take)
            for task in spec["tasks"] for take in range(1, task["takes"] + 1)}


def verified_record(record, directory, expected, fingerprint):
    try:
        key = record["line_id"], record["take"]
        if (record.get("spec_sha256") != fingerprint or type(key[1]) is not int
                or expected.get(key) != record["filename"]):
            return False
        path = Path(directory) / record["filename"]
        elapsed = record["elapsed_sec"]
        return (math.isfinite(elapsed) and elapsed >= 0
                and abs(wav_duration(path) - record["duration_sec"]) <= 1 / SAMPLE_RATE
                and sha256_file(path) == record["sha256"])
    except (KeyError, TypeError, ValueError, OSError, EOFError, wave.Error):
        return False


def read_done(directory, spec):
    expected, fingerprint = expected_outputs(spec), spec_hash(spec)
    path = Path(directory) / "done.jsonl"
    found = {}
    if path.is_file():
        with path.open("rb") as journal:
            for line in journal:
                try:
                    record = json.loads(line)
                except (ValueError, UnicodeError):
                    continue
                if verified_record(record, directory, expected, fingerprint):
                    found[record["line_id"], record["take"]] = record
    return found


def append_done(path, record):
    # 子进程一次 O_APPEND 提交，前置换行隔离中断时的半行。
    data = ("\n" + json.dumps(record, ensure_ascii=False, allow_nan=False) + "\n").encode()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        if os.write(fd, data) != len(data):
            raise OSError("断点记录写入不完整")
        os.fsync(fd)
    finally:
        os.close(fd)


def safe_asset(root, relative):
    root = Path(root).resolve()
    path = root / relative
    target = path.resolve()
    kaggle_asset = (root.is_relative_to(Path("/kaggle/working"))
                    and target.is_relative_to(Path("/kaggle/input")))
    if (not target.is_relative_to(root) and not kaggle_asset) or not path.is_file():
        raise ValueError("云端输入资产缺失")
    return path


def find_base_cache(inputs):
    inputs = Path(inputs)
    candidates = sorted(inputs.rglob(BASE_MANIFEST), key=lambda p: (p.parent != inputs / BASE_SLUG,
                                                                   p.parent.name != BASE_SLUG, str(p)))
    incomplete = None
    for path in candidates:
        try:
            if json.loads(path.read_text(encoding="utf-8")).get("version") == 1:
                if cached_base_models(path.parent):
                    return path.parent
                incomplete = incomplete or path.parent
        except (OSError, ValueError, AttributeError):
            continue
    direct = inputs / BASE_SLUG
    return incomplete or (direct if direct.is_dir() else None)


def cached_base_models(base):
    if base is None:
        return {}
    home = base / "hf_cache"
    models = {repo: home / repo for repo, name in BASE_FILES.items() if (home / repo / name).is_file()}
    return models if models.keys() == BASE_FILES.keys() else {}


def bootstrap(output, base=None):
    pip = [sys.executable, "-m", "pip", "install", "-q", "--disable-pip-version-check"]
    wheels = sorted((base / "wheels").glob("*.whl")) if base else []
    if base and (base / BASE_MANIFEST).is_file():
        try:
            listed = json.loads((base / BASE_MANIFEST).read_text(encoding="utf-8")).get("wheels", ())
            if not set(listed).issubset(p.name for p in wheels):
                wheels = []
        except (OSError, ValueError, TypeError, AttributeError):
            wheels = []
    if wheels and any(p.name.startswith("irodori_tts-") for p in wheels):
        proc = subprocess.run([*pip, "--no-index", "--no-deps", "--find-links", str(base / "wheels"),
                               *map(str, wheels)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        if proc.returncode == 0:
            importlib.invalidate_caches()
            return
    packages = {"irodori_tts": UPSTREAM, **RUNTIME_PACKAGES}
    missing = [package for module, package in packages.items() if importlib.util.find_spec(module) is None]
    if missing:
        cache = Path("/kaggle/working/.pip-cache") if Path("/kaggle/working").is_dir() else output / ".pip-cache"
        proc = subprocess.run([*pip, "--cache-dir", str(cache), *missing], stdout=subprocess.DEVNULL,
                              stderr=subprocess.DEVNULL, check=False)
        if proc.returncode:
            raise RuntimeError("worker 依赖安装失败")
        importlib.invalidate_caches()



def adapter_index(handle, config):
    rank, alpha = int(config["r"]), float(config["lora_alpha"])
    if rank <= 0 or not math.isfinite(alpha) or any(config.get(k) for k in
                                                    ("use_rslora", "use_dora", "rank_pattern", "alpha_pattern")):
        raise ValueError("LoRA 参数不受支持")
    pairs, duration = defaultdict(dict), {}
    keys = set(handle.keys())
    compressed = (handle.metadata() or {}).get("sc_lora_format") == LORA_INT8
    for key in sorted(keys):
        if compressed and key.endswith(SCALE_SUFFIX):
            if key.removesuffix(SCALE_SUFFIX) not in keys:
                raise ValueError("LoRA 量化比例缺少对应权重")
            continue
        target, side = parse_adapter_key(key)
        dest, name = (duration, target) if side is None else (pairs[target], side)
        if name in dest:
            raise ValueError("LoRA tensor 重复")
        dest[name] = key
    if not pairs or any(set(pair) != {"A", "B"} for pair in pairs.values()):
        raise ValueError("LoRA A/B 不完整")
    for pair in pairs.values():
        a, b = (handle.get_slice(pair[side]).get_shape() for side in ("A", "B"))
        if len(a) != 2 or len(b) != 2 or a[0] != rank or b[1] != rank:
            raise ValueError("LoRA rank 与配置不匹配")
    return pairs, duration, alpha / rank


def bind_tensor(model, name, value):
    import torch
    parent, _, attr = name.rpartition(".")
    module = model.get_submodule(parent)
    if attr in module._parameters:
        module._parameters[attr] = torch.nn.Parameter(value, requires_grad=False)
    else:
        module._buffers[attr] = value


def quantize_rows(value):
    import torch
    value = value.float()
    scale = value.abs().amax(dim=-1, keepdim=True).clamp_min(1e-8) / 127
    return (value / scale).round().clamp(-127, 127).to(torch.int8), scale


def pack_adapter_int8(source, target, *, fingerprint=""):
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file

    tensors = {}
    with safe_open(str(source), framework="pt", device="cpu") as handle:
        for key in handle.keys():
            if key.endswith(SCALE_SUFFIX):
                raise ValueError("LoRA tensor 使用了保留后缀")
            value = handle.get_tensor(key)
            if value.ndim >= 2 and value.is_floating_point():
                tensors[key], scale = quantize_rows(value)
                tensors[key + SCALE_SUFFIX] = scale.squeeze(-1).to(torch.float16)
            else:
                tensors[key] = value.to(torch.bfloat16) if value.dtype in (torch.float32, torch.float64) else value
        save_file(tensors, str(target), metadata={"sc_lora_format": LORA_INT8, "source": fingerprint})


def adapter_tensor(handle, key, *, device, dtype):
    value = handle.get_tensor(key)
    if (handle.metadata() or {}).get("sc_lora_format") == LORA_INT8 and key + SCALE_SUFFIX in handle.keys():
        scale = handle.get_tensor(key + SCALE_SUFFIX)
        if scale.shape != value.shape[:-1]:
            raise ValueError("LoRA 量化比例形状无效")
        return value.to(device=device, dtype=dtype) * scale.to(device=device, dtype=dtype).unsqueeze(-1)
    return value.to(device=device, dtype=dtype)


def int8_forward(module, input):
    import torch.nn.functional as functional
    # 常规 CUDA 运算可在 T4/P100 执行，一次只反量化当前投影。
    weight = module.weight.to(input.dtype) * module._sc_row_scale.to(input.dtype)
    return functional.linear(input, weight, module.bias)


def int8_target(model, name, shape):
    import torch
    parent, _, attr = name.rpartition(".")
    return (attr == "weight" and len(shape) == 2 and math.prod(shape) >= 512 * 512
            and not parent.endswith(".projector") and isinstance(model.get_submodule(parent), torch.nn.Linear))


class AdapterSwitch:
    """从只读 checkpoint 恢复，避免低精度逆向减法与显存中的整套副本。"""
    def __init__(self, model, original, originals, device, dtype, quantized=()):
        self.model, self.original, self.originals = model, original, originals
        self.device, self.dtype = device, dtype
        self.quantized = set(quantized)
        self.changed = []
        self.active = None

    def install(self, name, value):
        if name in self.quantized:
            parent, _, _ = name.rpartition(".")
            module = self.model.get_submodule(parent)
            q, scale = quantize_rows(value.to(self.device))
            bind_tensor(self.model, name, q)
            module._sc_row_scale = scale
        else:
            bind_tensor(self.model, name, value.to(self.device))

    def base(self, name):
        return self.original.get_tensor(self.originals[name])

    def restore(self):
        for name in self.changed:
            self.install(name, self.base(name).to(self.dtype))
        self.changed.clear()
        self.active = None

    def activate(self, directory):
        import torch
        from safetensors import safe_open
        if directory == self.active:
            return
        self.restore()
        if directory is None:
            return
        with safe_open(str(directory / "adapter_model.safetensors"), framework="pt", device="cpu") as handle:
            config = json.loads((directory / "adapter_config.json").read_text(encoding="utf-8"))
            pairs, duration, scale = adapter_index(handle, config)
            duration_base = {name for name in self.originals if name.startswith("duration_predictor.")}
            if duration and set(duration) != duration_base:
                raise ValueError("LoRA duration_predictor 与基座不匹配")
            for layer, pair in pairs.items():
                name = layer + ".weight"
                shape = self.original.get_slice(self.originals[name]).get_shape()
                a, b = (handle.get_slice(pair[side]).get_shape() for side in ("A", "B"))
                if shape != [b[0], a[1]]:
                    raise ValueError("LoRA projection shape 与基座不匹配")
            for name, key in duration.items():
                if handle.get_slice(key).get_shape() != self.original.get_slice(self.originals[name]).get_shape():
                    raise ValueError("LoRA duration tensor shape 与基座不匹配")
            try:
                for layer, pair in pairs.items():
                    name = layer + ".weight"
                    self.changed.append(name)
                    weight = self.base(name).to(device=self.device, dtype=self.dtype)
                    # 先用 FP32 反量化及折叠，原生 FP32 adapter 的计算精度也保持不变。
                    a, b = (adapter_tensor(handle, pair[side], device=self.device, dtype=torch.float32)
                            for side in ("A", "B"))
                    self.install(name, fold_weight(weight, a, b, scale))
                for name, key in duration.items():
                    self.changed.append(name)
                    self.install(name, adapter_tensor(handle, key, device=self.device, dtype=self.dtype))
            except Exception:
                self.restore()
                raise
        self.active = directory


def select_quantized_layers(model, tensors, dtype, quant, budget):
    """按显存上限最大化保留非量化热路径权重：优先只量化单次执行的文本编码器，保住 40 步 DiT 全精度/高速路径。"""
    float_bytes = dtype.itemsize
    resident = sum(t.numel() * (float_bytes if t.is_floating_point() else t.element_size()) for t in tensors.values())
    eligible = [name for name, value in tensors.items() if int8_target(model, name, value.shape)]
    if quant == "none" or (quant == "auto" and resident <= budget):
        return set(), resident
    if quant == "int8":
        quantized = set(eligible)
    else:
        # auto 且超预算：先量化 pretrained_text_backbone（每句只跑一次，零算力损失且省 ~3 GiB），
        # 再量化条件编码器，最后才动 DiT blocks，最大化利用 T4 14.56 GiB 显存。
        tiers = [
            [n for n in eligible if n.startswith("pretrained_text_backbone.")],
            [n for n in eligible if not n.startswith(("pretrained_text_backbone.", "blocks."))],
            [n for n in eligible if n.startswith("blocks.")],
        ]
        quantized = set()
        estimated = resident
        for tier in tiers:
            if estimated <= budget:
                break
            for name in tier:
                quantized.add(name)
                estimated -= tensors[name].numel() * (float_bytes - 1) - tensors[name].shape[0] * 4
    projection_bytes = sum(tensors[name].numel() * (float_bytes - 1) for name in quantized)
    int8_bytes = sum(tensors[name].shape[0] * 4 for name in quantized)
    return quantized, resident - projection_bytes + int8_bytes


def _all_finite(obj):
    import torch
    if isinstance(obj, torch.Tensor):
        return bool(torch.isfinite(obj).all().item())
    if isinstance(obj, (tuple, list)):
        return all(_all_finite(x) for x in obj)
    if isinstance(obj, dict):
        return all(_all_finite(v) for v in obj.values())
    return True


def _cast_float_tensors(obj, dtype):
    import torch
    if isinstance(obj, torch.Tensor):
        return obj.to(dtype=dtype) if obj.is_floating_point() and obj.dtype != dtype else obj
    if isinstance(obj, tuple):
        return tuple(_cast_float_tensors(x, dtype) for x in obj)
    if isinstance(obj, list):
        return [_cast_float_tensors(x, dtype) for x in obj]
    if isinstance(obj, dict):
        return {k: _cast_float_tensors(v, dtype) for k, v in obj.items()}
    return obj


def install_dit_fp16_guard(model, device):
    """在 T4(sm_75) 上为 40 步 DiT 挂载 NaN 守卫的 FP16 Tensor Core autocast（T5Gemma2 文本编码器保持纯 FP32）。"""
    import torch
    state = {"enabled": True, "fallbacks": 0}
    orig_kv = getattr(model, "build_context_kv_cache", None)
    orig_fwd = getattr(model, "forward_with_encoded_conditions", None)
    if not callable(orig_fwd):
        state["enabled"] = False
        return state

    if callable(orig_kv):
        def guarded_kv(*args, **kwargs):
            if state["enabled"]:
                try:
                    with torch.amp.autocast("cuda", dtype=torch.float16):
                        out = orig_kv(*args, **kwargs)
                    if _all_finite(out):
                        return out
                except (RuntimeError, ValueError):
                    pass
                state["enabled"] = False
                state["fallbacks"] += 1
                print(f"SC_DIT_FP16_FALLBACK stage=kv device={device}", flush=True)
            return orig_kv(*args, **kwargs)
        model.build_context_kv_cache = guarded_kv

    def guarded_fwd(*args, **kwargs):
        target_dtype = kwargs["x_t"].dtype if "x_t" in kwargs else (args[0].dtype if args else torch.float32)
        if state["enabled"]:
            try:
                with torch.amp.autocast("cuda", dtype=torch.float16):
                    out = orig_fwd(*args, **kwargs)
                if _all_finite(out):
                    return out.to(dtype=target_dtype) if out.dtype != target_dtype else out
            except (RuntimeError, ValueError):
                pass
            state["enabled"] = False
            state["fallbacks"] += 1
            print(f"SC_DIT_FP16_FALLBACK stage=fwd device={device}", flush=True)
        # 若先前 KV cache 为 fp16，回退纯 fp32 时同步转换以保证 dtype 一致。
        if "context_kv_cache" in kwargs and kwargs["context_kv_cache"] is not None:
            kwargs = dict(kwargs, context_kv_cache=_cast_float_tensors(kwargs["context_kv_cache"], target_dtype))
        return orig_fwd(*args, **kwargs)

    model.forward_with_encoded_conditions = guarded_fwd
    return state


class GpuTelemetry:
    """后台低开销采样本卡显存与 GPU 算力利用率（供每次任务回报使用率）。"""
    def __init__(self, device_index):
        self.device_index = int(device_index)
        self.stop_event = threading.Event()
        self.utils = []
        self.mem_used_mib = []
        self.mem_total_mib = 0.0
        self.gpu_name = ""
        self.thread = None

    def _sample_once(self):
        try:
            proc = subprocess.run(
                ["nvidia-smi", f"--id={self.device_index}",
                 "--query-gpu=name,utilization.gpu,memory.used,memory.total",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=5, check=False,
            )
            if proc.returncode != 0 or not proc.stdout.strip():
                return
            parts = [p.strip() for p in proc.stdout.strip().splitlines()[0].split(",")]
            if len(parts) >= 4:
                self.gpu_name = parts[0]
                self.utils.append(float(parts[1]))
                self.mem_used_mib.append(float(parts[2]))
                self.mem_total_mib = float(parts[3])
        except Exception:
            pass

    def _loop(self):
        while not self.stop_event.is_set():
            self._sample_once()
            self.stop_event.wait(2.0)

    def start(self):
        self._sample_once()
        self.thread = threading.Thread(target=self._loop, daemon=True)
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        if self.thread is not None:
            self.thread.join(timeout=3.0)
        self._sample_once()

    def snapshot(self, device, *, resident_bytes=0, mode="", batch_max=1, takes_done=0,
                 active_seconds=0.0, dit_fp16=None):
        import torch
        total = float(torch.cuda.get_device_properties(device).total_memory)
        peak_alloc = float(torch.cuda.max_memory_allocated(device))
        peak_res = float(torch.cuda.max_memory_reserved(device))
        smi_peak_bytes = max(self.mem_used_mib, default=0.0) * (1 << 20)
        peak_bytes = max(peak_res, smi_peak_bytes)
        return {
            "gpu": self.device_index,
            "name": self.gpu_name or torch.cuda.get_device_name(device),
            "mode": mode,
            "dit_fp16_active": bool(dit_fp16 and dit_fp16.get("enabled")),
            "dit_fp16_fallbacks": int(dit_fp16.get("fallbacks", 0)) if dit_fp16 else 0,
            "total_vram_gib": round(total / GIB, 2),
            "resident_vram_gib": round(resident_bytes / GIB, 2),
            "peak_alloc_gib": round(peak_alloc / GIB, 2),
            "peak_vram_gib": round(peak_bytes / GIB, 2),
            "peak_vram_pct": round(100.0 * peak_bytes / total, 1) if total > 0 else 0.0,
            "avg_gpu_util_pct": round(sum(self.utils) / len(self.utils), 1) if self.utils else None,
            "max_gpu_util_pct": round(max(self.utils), 1) if self.utils else None,
            "util_samples": len(self.utils),
            "batch_max": int(batch_max),
            "takes_done": int(takes_done),
            "active_seconds": round(float(active_seconds), 2),
            "sec_per_take": round(float(active_seconds) / takes_done, 2) if takes_done else 0.0,
        }


def model_runtime(device, quant, *, cpu_codec=False):
    import torch
    from accelerate import init_empty_weights
    from irodori_tts import inference_runtime as upstream
    from safetensors import safe_open
    from types import MethodType

    base = os.environ.get("SC_TTS_BASE_DIR")
    models = cached_base_models(Path(base) if base else None)
    path = models[MODEL] / BASE_FILES[MODEL] if models else Path(upstream.download_hf_checkpoint(MODEL))
    # 上游 irodori_tts 仅支持 bf16/fp32（t5gemma2 文本编码器在 fp16 下必然 NaN 溢出）；
    # Ampere+ 走 bf16；T4/P100 走 fp32（auto 优先仅量化文本编码器，保住全精度 DiT + NaN 守卫 FP16 Tensor Core 加速）。
    is_ampere = torch.cuda.get_device_capability(device)[0] >= 8
    dtype = torch.bfloat16 if is_ampere else torch.float32
    original = safe_open(str(path), framework="pt", device="cpu")
    metadata = original.metadata()
    model_dict, train = upstream._split_flat_checkpoint_config(path, json.loads(metadata[upstream._CONFIG_META_KEY]))
    model_cfg = upstream.merge_dataclass_overrides(upstream.ModelConfig(), model_dict, section="checkpoint model_config")
    text_meta = metadata.get(upstream._TEXT_ENCODER_CONFIG_META_KEY)
    text_cfg = json.loads(text_meta) if text_meta else None
    with init_empty_weights(include_buffers=False):
        model = upstream.TextToLatentRFDiT(model_cfg, pretrained_backbone_config=text_cfg,
                                           load_pretrained_backbone_weights=False)
    tensors = model.state_dict()
    stored = set(original.keys())
    keys = {name: name for name in tensors if name in stored}
    aliases = defaultdict(list)
    for name, param in model.named_parameters(remove_duplicate=False):
        aliases[id(param)].append(name)
    for names in aliases.values():
        source = next((name for name in names if name in keys), None)
        if source:
            for name in names:
                keys.setdefault(name, source)
    if tensors.keys() != keys.keys():
        raise ValueError("v4-Large checkpoint 权重与运行时版本不匹配")
    free, total = torch.cuda.mem_get_info(device)
    budget = min(int(12.5 * GIB), free - int(2.2 * GIB))
    quantized, estimated = select_quantized_layers(model, tensors, dtype, quant, budget)
    if estimated > budget:
        if quant == "none":
            raise RuntimeError("全精度模型超出显存预算，请使用 auto 或 int8")
        raise RuntimeError("INT8 模型超出当前显存预算")
    codec_device = "cpu" if cpu_codec else str(device)
    dit_quantized = any(n.startswith("blocks.") for n in quantized)
    if not quantized:
        mode = str(dtype)
    elif not dit_quantized:
        mode = f"selective-int8+{dtype}"
    else:
        mode = f"int8+{dtype}"
    dit_fp16 = None
    if not is_ampere and os.environ.get("SC_T4_DIT_FP16", "1") != "0":
        dit_fp16 = install_dit_fp16_guard(model, device)
        if dit_fp16.get("enabled"):
            mode += "+dit-fp16tc"
    print(f"SC_MEMORY {total / GIB:.2f}GiB resident={estimated / GIB:.2f}GiB mode={mode}", flush=True)

    switch = AdapterSwitch(model, original, keys, device, dtype, quantized)
    for name, source in keys.items():
        value = original.get_tensor(source)
        if value.shape != tensors[name].shape:
            raise ValueError("v4-Large checkpoint 权重形状不匹配")
        if name in quantized:
            switch.install(name, value)
        else:
            switch.install(name, value.to(dtype) if value.is_floating_point() else value)
        if name in quantized:
            parent, _, _ = name.rpartition(".")
            module = model.get_submodule(parent)
            module.forward = MethodType(int8_forward, module)
    del tensors
    for layer in model.modules():
        for name, value in layer._buffers.items():
            if value is not None and value.device != device:
                layer._buffers[name] = value.to(device=device, dtype=dtype if value.is_floating_point() else None)
    model.eval()

    def tokenizer(repo, bos):
        source, local = upstream._resolve_tokenizer_source(path, repo)
        if not local and repo in models:
            source, local = str(models[repo]), True
        return upstream.PretrainedTextTokenizer.from_pretrained(repo_id=source, add_bos=bool(bos),
            local_files_only=local, revision=None if local else model_cfg.text_encoder_revision)
    text_tokenizer = tokenizer(model_cfg.text_tokenizer_repo, model_cfg.text_add_bos)
    caption_tokenizer = (tokenizer(model_cfg.caption_tokenizer_repo_resolved, model_cfg.caption_add_bos_resolved)
                         if model_cfg.use_caption_condition else None)
    key = upstream.RuntimeKey(checkpoint=str(path), model_device=str(device), codec_device=codec_device)
    codec_source = str(models[CODEC] / BASE_FILES[CODEC]) if models else key.codec_repo
    codec = upstream.DACVAECodec.load(repo_id=codec_source, device=codec_device, dtype=torch.float32,
                                     deterministic_encode=True, deterministic_decode=True)
    if codec.latent_dim != model_cfg.latent_dim:
        raise ValueError("DACVAE 与模型 latent 维度不匹配")
    train = train or {}
    text_limit = train.get("max_text_len") or 256
    # 对齐本机默认 IRODORI_DISABLE_WATERMARK=1：在 InferenceRuntime 初始化前替换，避免离线加载 SilentCipher 报错与耗时。
    if os.environ.get("IRODORI_DISABLE_WATERMARK", "1") != "0":
        class _NoWatermark:
            ready = False
            def __init__(self, *_, **__): self.model = None
            def encode_one(self, audio, **_): return audio
            def encode_batch(self, audios, **_): return audios
        upstream.SilentCipherWatermarker = _NoWatermark
    runtime = upstream.InferenceRuntime(key=key, model_cfg=model_cfg, train_cfg=train, model=model,
        tokenizer=text_tokenizer, caption_tokenizer=caption_tokenizer, codec=codec,
        default_text_max_len=text_limit, default_caption_max_len=train.get("max_caption_len") or text_limit,
        default_max_ref_seconds=upstream._default_max_ref_seconds(train))
    runtime._model_dtype = dtype
    runtime._sc_meta = {"resident_bytes": estimated, "mode": mode, "dit_fp16": dit_fp16}
    return runtime, switch, upstream.SamplingRequest


def _postprocess_audio(audio_tensor, sample_rate):
    import numpy as np
    from scipy.signal import resample_poly
    data = audio_tensor.float().cpu().numpy()
    if data.ndim > 1:
        data = data.reshape(-1, data.shape[-1]).mean(axis=0)
    data, _ = process(data, sample_rate, deess=.5, normalize_dbfs=-.5)
    if sample_rate != SAMPLE_RATE:
        divisor = math.gcd(sample_rate, SAMPLE_RATE)
        data = resample_poly(data, SAMPLE_RATE // divisor, sample_rate // divisor)
    return trim_wav_bounds(np.asarray(data, dtype="float32"), SAMPLE_RATE)


def synthesize(runtime, request_type, task, take, refs):
    return synthesize_batch(runtime, request_type, task, [take], refs)[0]


def synthesize_batch(runtime, request_type, task, takes, refs):
    """支持单条与多候选批处理（num_candidates > 1 时单次前向并行生成多条，充分榨干 T4 显存与算力）。"""
    count = len(takes)
    per_take_parts = [[] for _ in range(count)]
    for i, chunk in enumerate(task["chunks"]):
        kwargs = dict(text=chunk, caption=task.get("caption"), ref_wavs=refs or None,
                      no_ref=task.get("no_ref", False), num_steps=task["steps"], cfg_scale_text=2.6,
                      cfg_scale_caption=task["cfgCaption"], cfg_scale_speaker=task["cfgSpeaker"],
                      cfg_guidance_mode="independent", duration_scale=task.get("durationScale") or 1.0,
                      seed=task["seed"] + (takes[0] - 1) * 101 + i * 7)
        if count > 1:
            kwargs.update(num_candidates=count, decode_mode="batch")
        result = runtime.synthesize(request_type(**kwargs))
        audios = list(result.audios) if (count > 1 and getattr(result, "audios", None)) else [result.audio]
        if len(audios) != count:
            raise RuntimeError("批处理候选数量与请求不一致")
        for idx, audio in enumerate(audios):
            per_take_parts[idx].append(_postprocess_audio(audio, result.sample_rate))
    return [join_audio(parts) for parts in per_take_parts]



def voice_batch_key(task):
    return (task["character"], task.get("adapter") or "", tuple(task.get("refs", ())),
            bool(task.get("no_ref", False)), int(task["steps"]),
            float(task["cfgCaption"]), float(task["cfgSpeaker"]))


def plan_work_units(tasks, done, max_batch=4):
    """按角色/音色与文本长度分桶生成批处理单元：单块句自动跨句凑满 batch，多块句按多 take 批处理。"""
    max_batch = max(1, int(max_batch))
    single_groups = defaultdict(list)
    units = []
    for task in sorted(tasks, key=lambda row: (row["character"], row.get("adapter") or "", row["id"])):
        takes = [n for n in range(1, task["takes"] + 1) if (task["id"], n) not in done]
        if not takes:
            continue
        if len(task["chunks"]) == 1:
            key = voice_batch_key(task)
            for take in takes:
                single_groups[key].append((task, take))
        else:
            units.append({"kind": "multi_chunk", "task": task, "takes": takes})
    for key in sorted(single_groups):
        # 按文本长度排序分桶，保证同批句子长度相近（最长 ≤ 最短*1.5+4），避免短句空跑 padding。
        items = sorted(single_groups[key], key=lambda pair: (len(pair[0]["chunks"][0]), pair[0]["id"], pair[1]))
        current = []
        min_len = 0
        for item in items:
            clen = len(item[0]["chunks"][0])
            if current and (len(current) >= max_batch or clen > min_len * 1.5 + 4):
                units.append({"kind": "cross_sentence", "items": current})
                current = []
            if not current:
                min_len = clen
            current.append(item)
        if current:
            units.append({"kind": "cross_sentence", "items": current})
    return units


def scheduled_units(tasks, done, max_batch, mix):
    if not mix:
        return plan_work_units(tasks, done, max_batch)
    # Batch only nearby lines, then restore the order of first appearance.
    rank = {t["id"]: i for i, t in enumerate(tasks)}
    units = []
    for i in range(0, len(tasks), max_batch * 2):
        group = plan_work_units(tasks[i:i + max_batch * 2], done, max_batch)
        def position(unit):
            if unit["kind"] == "multi_chunk":
                return rank[unit["task"]["id"]]
            unit["items"].sort(key=lambda item: rank[item[0]["id"]])
            return rank[unit["items"][0][0]["id"]]
        units.extend(sorted(group, key=position))
    return units


def synthesize_cross_sentence_batch(runtime, request_type, items, refs, ref_cache=None):
    """在单次 DiT 前向中并行合成多句不同台词（共享音色/LoRA/参考音），吃满剩余显存与 Tensor Core。"""
    if len(items) == 1:
        task, take = items[0]
        return [synthesize_batch(runtime, request_type, task, [take], refs)[0]]

    import torch
    from irodori_tts import inference_runtime as upstream

    count = len(items)
    first_task, first_take = items[0]
    norm_texts = [upstream.normalize_text(t["chunks"][0]) for t, _ in items]
    captions = [("" if t.get("caption") is None else str(t.get("caption")).strip()) for t, _ in items]
    text_max_len = runtime.default_text_max_len
    caption_max_len = runtime.default_caption_max_len
    cfg_text, cfg_cap, cfg_spk, _ = upstream.resolve_cfg_scales(
        cfg_guidance_mode="independent",
        cfg_scale_text=2.6,
        cfg_scale_caption=first_task["cfgCaption"],
        cfg_scale_speaker=first_task["cfgSpeaker"],
        cfg_scale=None,
        use_caption_condition=bool(runtime.model_cfg.use_caption_condition),
        use_speaker_condition=bool(runtime.model_cfg.use_speaker_condition_resolved),
    )

    text_ids, text_mask = runtime.tokenizer.batch_encode(norm_texts, max_length=text_max_len)
    text_ids = text_ids.to(runtime.model_device)
    text_mask = text_mask.to(runtime.model_device)
    caption_ids, caption_mask = None, None
    has_caption_flags = [bool(c) for c in captions]
    if runtime.model_cfg.use_caption_condition and runtime.caption_tokenizer is not None:
        caption_ids, caption_mask = runtime.caption_tokenizer.batch_encode(captions, max_length=caption_max_len)
        for idx, has_cap in enumerate(has_caption_flags):
            if not has_cap:
                caption_mask[idx].zero_()
        caption_ids = caption_ids.to(runtime.model_device)
        caption_mask = caption_mask.to(runtime.model_device)

    # 缓存同音色参考音 latent，避免重复跑 DACVAE 编码器。
    cache_key = (tuple(refs or ()), bool(first_task.get("no_ref", False)))
    if ref_cache is not None and cache_key in ref_cache:
        ref_latent_1, ref_mask_1 = ref_cache[cache_key]
    else:
        probe_req = request_type(text=norm_texts[0], caption=captions[0], ref_wavs=refs or None,
                                 no_ref=first_task.get("no_ref", False), num_steps=first_task["steps"])
        ref_latent_1, ref_mask_1 = runtime._load_reference_latent(req=probe_req, batch_size=1, messages=[])
        if ref_cache is not None:
            ref_cache[cache_key] = (ref_latent_1, ref_mask_1)
    ref_latent = ref_latent_1.repeat(count, 1, 1) if ref_latent_1 is not None else None
    ref_mask = ref_mask_1.repeat(count, 1) if ref_mask_1 is not None else None

    hop_length = int(runtime.codec.model.hop_length)
    min_frames = max(1, math.ceil(0.5 * runtime.codec.sample_rate / hop_length))
    max_frames = max(1, math.floor(30.0 * runtime.codec.sample_rate / hop_length))
    if runtime.model_cfg.use_duration_predictor:
        has_speaker_dur = (ref_mask.any(dim=1) if (runtime.model_cfg.use_speaker_condition_resolved and ref_mask is not None)
                           else torch.zeros((count,), dtype=torch.bool, device=runtime.model_device))
        dur_feats = upstream.build_duration_features(
            norm_texts, token_counts=text_mask.sum(dim=1), max_text_len=text_max_len, has_speaker=has_speaker_dur
        ).to(runtime.model_device)
        d_text, d_text_m, d_spk, d_spk_m, d_cap, d_cap_m = runtime.model.encode_conditions(
            text_input_ids=text_ids, text_mask=text_mask, ref_latent=ref_latent, ref_mask=ref_mask,
            caption_input_ids=caption_ids, caption_mask=caption_mask, speaker_uncond_mode="mask",
        )
        pred_log = runtime.model.predict_duration_log_frames(
            text_state=d_text, text_mask=d_text_m, speaker_state=d_spk, speaker_mask=d_spk_m,
            caption_state=d_cap, caption_mask=d_cap_m, duration_features=dur_feats,
            has_speaker=has_speaker_dur,
            has_caption=(torch.tensor(has_caption_flags, dtype=torch.bool, device=runtime.model_device)
                         if runtime.model_cfg.use_caption_condition else None),
        )
        pred_frames = torch.expm1(pred_log).float().reshape(-1).tolist()
        latent_steps_list = []
        for idx, (task, _) in enumerate(items):
            scale = float(task.get("durationScale") or 1.0)
            steps_i = max(min_frames, min(max_frames, int(round(pred_frames[idx] * scale))))
            latent_steps_list.append(steps_i)
    else:
        fallback = math.ceil(int(30.0 * runtime.codec.sample_rate) / hop_length)
        latent_steps_list = [fallback] * count

    max_latent_steps = max(latent_steps_list)
    patched_steps = math.ceil(max_latent_steps / runtime.model_cfg.latent_patch_size)
    batch_seed = int(first_task["seed"]) + (first_take - 1) * 101

    if runtime.model_cfg.flow_parameterization == "meanflow":
        z_patched = upstream.sample_euler_meanflow(
            model=runtime.model, text_input_ids=text_ids, text_mask=text_mask,
            ref_latent=ref_latent, ref_mask=ref_mask, sequence_length=patched_steps,
            caption_input_ids=caption_ids, caption_mask=caption_mask,
            num_steps=first_task["steps"], seed=batch_seed,
        )
    else:
        z_patched = upstream.sample_euler_rf_cfg(
            model=runtime.model, text_input_ids=text_ids, text_mask=text_mask,
            ref_latent=ref_latent, ref_mask=ref_mask, sequence_length=patched_steps,
            caption_input_ids=caption_ids, caption_mask=caption_mask,
            num_steps=first_task["steps"], cfg_scale_text=cfg_text,
            cfg_scale_caption=cfg_cap, cfg_scale_speaker=cfg_spk,
            cfg_guidance_mode="independent", seed=batch_seed,
            use_context_kv_cache=True, t_schedule_mode="linear", sway_coeff=-1.0,
        )
    z = upstream.unpatchify_latent(z_patched, patch_size=runtime.model_cfg.latent_patch_size,
                                   latent_dim=runtime.model_cfg.latent_dim)[:, :max_latent_steps]
    audio_batch = runtime.codec.decode_latent(z).cpu()
    outputs = []
    sr = int(runtime.codec.sample_rate)
    for idx in range(count):
        steps_i = latent_steps_list[idx]
        max_samples = steps_i * hop_length
        flat = upstream.find_flattening_point(z[idx, :steps_i], window_size=20, std_threshold=0.05, mean_threshold=0.1)
        flat_samples = int(flat * hop_length)
        if flat_samples > 0:
            max_samples = min(max_samples, flat_samples)
        trimmed = audio_batch[idx][:, :max_samples]
        outputs.append(join_audio([_postprocess_audio(trimmed, sr)]))
    return outputs


def gpu_worker(device_index, tasks, spec, assets, job_assets, output, queues=None):
    try:
        _gpu_worker(device_index, tasks, spec, assets, job_assets, output, queues=queues)
    except Exception as exc:
        # 仅输出简短不含路径与凭据的异常类型/原因，便于定位问题。
        msg = str(exc).splitlines()[0][:120] if isinstance(exc, (ValueError, RuntimeError)) else ""
        if "/" in msg or "\\" in msg or "@" in msg:
            msg = ""
        print(f"SC_WORKER_ERROR gpu={device_index} {type(exc).__name__} {msg}".strip(), flush=True)
        raise SystemExit(1) from None


def _pop_next_unit(device_index, local_units, queues):
    """优先消费本卡角色本地队列，空载后自动从其他卡队列窃取剩余任务，杜绝双卡尾段空等。"""
    if queues is None:
        return local_units.pop(0) if local_units else None
    order = [device_index] + [i for i in range(len(queues)) if i != device_index]
    for idx in order:
        try:
            unit = queues[idx].get(timeout=0.2 if idx == device_index else 0.05)
            if idx != device_index:
                print(f"SC_WORK_STEAL gpu={device_index} from={idx}", flush=True)
            return unit
        except queue.Empty:
            continue
    return None


def _gpu_worker(device_index, tasks, spec, assets, job_assets, output, queues=None, warm=None):
    import soundfile as sf
    import torch

    device = torch.device(f"cuda:{device_index}")
    torch.cuda.set_device(device)
    torch.cuda.reset_peak_memory_stats(device)
    torch.set_num_threads(max(1, min(4, (os.cpu_count() or 2) // 2)))
    done = read_done(output, spec)
    total_target = sum(t["takes"] for t in tasks)
    max_batch = max(1, int(os.environ.get("SC_MAX_TAKE_BATCH", "4")))
    local_units = scheduled_units(tasks, done, max_batch, spec.get("mix")) if queues is None else []
    if queues is None and not local_units:
        return
    fingerprint = spec_hash(spec)
    quant = spec.get("quant", "auto")
    if quant == "none":
        modes = [("none", False)]
    elif quant == "int8":
        modes = [("int8", False), ("int8", True)]
    else:
        modes = [("auto", False), ("int8", False), ("int8", True)]
    model = None
    ref_cache = {}
    cross_batch_ok = os.environ.get("SC_CROSS_SENTENCE_BATCH", "1") != "0"
    completed = 0
    active_seconds = 0.0
    peak_batch = 1
    telemetry = GpuTelemetry(device_index)
    telemetry.start()

    def resolve_assets(task):
        refs = []
        for name in task.get("refs", []):
            root = job_assets if (job_assets / name).is_file() else assets
            path = safe_asset(root, name)
            if sha256_file(path) != path.stem:
                raise ValueError("参考音 SHA256 不匹配")
            refs.append(str(path))
        directory = None
        if task.get("adapter"):
            relative = f"adapters/{task['adapter']}/adapter_model.safetensors"
            root = job_assets if (job_assets / relative).is_file() else assets
            directory = safe_asset(root, relative).parent
        return refs, directory

    def commit_records(pairs, wavs, elapsed):
        nonlocal completed
        per_item = elapsed / max(1, len(pairs))
        for (task, take), samples in zip(pairs, wavs):
            filename = wav_name(spec["project"], task["id"], take)
            path = output / filename
            with tempfile.NamedTemporaryFile(dir=output, suffix=".wav", delete=False) as temp:
                pending = Path(temp.name)
            try:
                sf.write(pending, samples, SAMPLE_RATE, subtype="PCM_16")
                with pending.open("rb+") as stream:
                    os.fsync(stream.fileno())
                duration = wav_duration(pending)
                digest = sha256_file(pending)
                os.replace(pending, path)
            finally:
                pending.unlink(missing_ok=True)
            record = {"line_id": task["id"], "take": take, "filename": filename, "sha256": digest,
                      "duration_sec": duration, "elapsed_sec": per_item,
                      "spec_sha256": fingerprint, "gpu": device_index, "batch_size": len(pairs)}
            append_done(output / "done.jsonl", record)
            completed += 1
        used_gib = torch.cuda.max_memory_reserved(device) / GIB
        tot_gib = torch.cuda.get_device_properties(device).total_memory / GIB
        util = telemetry.utils[-1] if telemetry.utils else 0.0
        print(f"SC_PROGRESS gpu={device_index} done={completed}/{total_target} "
              f"vram={used_gib:.2f}/{tot_gib:.2f}GiB({100*used_gib/tot_gib:.0f}%) "
              f"util={util:.0f}% batch={len(pairs)}", flush=True)

    def ensure_model():
        nonlocal model, max_batch
        if model is None:
            if warm and warm.get("model"):
                model = warm.pop("model")
                modes[:] = warm.pop("modes", modes)
            else:
                model = model_runtime(device, modes[0][0], cpu_codec=modes[0][1])
            ref_cache.clear()
            free_after, _ = torch.cuda.mem_get_info(device)
            # 依据加载后实测空闲显存自动标定最大批大小（T4 剩 ~4.7 GiB -> 4；大显存卡 -> 6）
            auto_cap = 6 if free_after >= 7.5 * GIB else (4 if free_after >= 3.8 * GIB else (2 if free_after >= 1.8 * GIB else 1))
            max_batch = min(max_batch, auto_cap)

    def signal_start():
        if not completed:
            if time.time() >= globals().get("MIX_EXPIRES", float("inf")):
                raise TimeoutError("expired queue")
            print("SC_INFERENCE_START", flush=True)

    try:
        with torch.inference_mode():
            while True:
                unit = _pop_next_unit(device_index, local_units, queues)
                if unit is None:
                    break
                if unit["kind"] == "cross_sentence":
                    items = unit["items"]
                    refs, directory = resolve_assets(items[0][0])
                    cursor = 0
                    while cursor < len(items):
                        batch = items[cursor:cursor + max_batch]
                        while True:
                            try:
                                ensure_model()
                                batch = items[cursor:cursor + max_batch]
                                model[1].activate(directory)
                                signal_start()
                                started = time.monotonic()
                                if cross_batch_ok and len(batch) > 1:
                                    try:
                                        wavs = synthesize_cross_sentence_batch(model[0], model[2], batch, refs, ref_cache)
                                    except torch.cuda.OutOfMemoryError:
                                        raise
                                    except Exception:
                                        cross_batch_ok = False
                                        print(f"SC_CROSS_BATCH_FALLBACK gpu={device_index}", flush=True)
                                        wavs = [synthesize_batch(model[0], model[2], t, [tk], refs)[0] for t, tk in batch]
                                else:
                                    wavs = [synthesize_batch(model[0], model[2], t, [tk], refs)[0] for t, tk in batch]
                                elapsed = time.monotonic() - started
                                active_seconds += elapsed
                                peak_batch = max(peak_batch, len(batch))
                                break
                            except torch.cuda.OutOfMemoryError:
                                if len(batch) > 1:
                                    max_batch = max(1, len(batch) // 2)
                                    batch = items[cursor:cursor + max_batch]
                                    gc.collect()
                                    torch.cuda.empty_cache()
                                    print(f"SC_BATCH_BACKOFF gpu={device_index} batch={max_batch}", flush=True)
                                    continue
                                if len(modes) == 1:
                                    raise
                            model = None
                            ref_cache.clear()
                            modes.pop(0)
                            gc.collect()
                            torch.cuda.empty_cache()
                            print(f"SC_MEMORY_RETRY gpu={device_index}", flush=True)
                        commit_records(batch, wavs, elapsed)
                        cursor += len(batch)
                else:
                    task, takes = unit["task"], unit["takes"]
                    refs, directory = resolve_assets(task)
                    cursor = 0
                    while cursor < len(takes):
                        batch_takes = takes[cursor:cursor + max_batch]
                        while True:
                            try:
                                ensure_model()
                                batch_takes = takes[cursor:cursor + max_batch]
                                model[1].activate(directory)
                                signal_start()
                                started = time.monotonic()
                                wavs = synthesize_batch(model[0], model[2], task, batch_takes, refs)
                                elapsed = time.monotonic() - started
                                active_seconds += elapsed
                                peak_batch = max(peak_batch, len(batch_takes))
                                break
                            except torch.cuda.OutOfMemoryError:
                                if len(batch_takes) > 1:
                                    max_batch = max(1, len(batch_takes) // 2)
                                    batch_takes = takes[cursor:cursor + max_batch]
                                    gc.collect()
                                    torch.cuda.empty_cache()
                                    print(f"SC_BATCH_BACKOFF gpu={device_index} batch={max_batch}", flush=True)
                                    continue
                                if len(modes) == 1:
                                    raise
                            model = None
                            ref_cache.clear()
                            modes.pop(0)
                            gc.collect()
                            torch.cuda.empty_cache()
                            print(f"SC_MEMORY_RETRY gpu={device_index}", flush=True)
                        commit_records([(task, tk) for tk in batch_takes], wavs, elapsed)
                        cursor += len(batch_takes)
    finally:
        if warm is not None and model:
            warm.update(model=model, modes=modes)
        telemetry.stop()
        meta = getattr(model[0], "_sc_meta", {}) if model else {}
        stats = telemetry.snapshot(device, resident_bytes=meta.get("resident_bytes", 0),
                                   mode=meta.get("mode", ""), batch_max=peak_batch,
                                   takes_done=completed, active_seconds=active_seconds,
                                   dit_fp16=meta.get("dit_fp16"))
        try:
            (output / f"gpu_stats_{device_index}.json").write_text(
                json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")
            print(f"SC_GPU_STATS gpu={device_index} mode={stats['mode']} "
                  f"vram={stats['peak_vram_gib']}/{stats['total_vram_gib']}GiB({stats['peak_vram_pct']}%) "
                  f"util_avg={stats['avg_gpu_util_pct']}% util_max={stats['max_gpu_util_pct']}% "
                  f"takes={stats['takes_done']} sec_per_take={stats['sec_per_take']}s", flush=True)
        except OSError:
            pass


def pack_result(output, spec, records, started_at, run_seconds, *, completed=True, device_count=1, stage_nvme_seconds=0.0):
    gpu_stats = []
    for stats_file in sorted(Path(output).glob("gpu_stats_*.json")):
        try:
            gpu_stats.append(json.loads(stats_file.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    manifest = {"version": 1, "project": spec["project"], "job_id": spec["job_id"], "shard_id": spec["shard_id"],
                "spec_sha256": spec_hash(spec), "started_at": started_at, "run_seconds": run_seconds,
                "stage_nvme_seconds": round(float(stage_nvme_seconds), 2),
                "completed": completed, "device_count": device_count, "gpu_stats": gpu_stats,
                "records": list(records.values())}
    path = output / "manifest.json"
    path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    archive = output / ("out_shard.zip" if completed else "partial_shard.zip")
    pending = archive.with_suffix(".tmp")
    with zipfile.ZipFile(pending, "w", compression=zipfile.ZIP_STORED) as package:
        package.write(path, "manifest.json")
        for row in records.values():
            package.write(output / row["filename"], row["filename"])
    os.replace(pending, archive)
    archive.with_suffix(".sha256").write_text(sha256_file(archive) + "\n", encoding="ascii")
    return manifest


def stage_base_to_local_ssd(base):
    """Kaggle /kaggle/input 为远程 FUSE 盘，随机 mmap 读 6.7GB 极慢；先顺序拷到本地 NVMe 再加载。"""
    if base is None:
        return None
    base = Path(base)
    if not base.resolve().is_relative_to(Path("/kaggle/input")):
        return base
    local_root = Path("/kaggle/temp/sc-base-local")
    manifest = local_root / "sc_base_manifest.json"
    if manifest.is_file():
        return local_root
    t0 = time.monotonic()
    local_root.mkdir(parents=True, exist_ok=True)
    for rel in (BASE_FILES.keys()):
        src_dir = base / "hf_cache" / rel
        dst_dir = local_root / "hf_cache" / rel
        if not src_dir.is_dir():
            continue
        dst_dir.mkdir(parents=True, exist_ok=True)
        for item in src_dir.rglob("*"):
            if item.is_file():
                target = dst_dir / item.relative_to(src_dir)
                target.parent.mkdir(parents=True, exist_ok=True)
                with item.open("rb") as src_f, target.open("wb") as dst_f:
                    shutil.copyfileobj(src_f, dst_f, length=16 * 1024 * 1024)
    shutil.copyfile(base / "sc_base_manifest.json", manifest)
    print(f"SC_BASE_STAGED_NVME {time.monotonic() - t0:.1f}s", flush=True)
    return local_root


def kaggle_qa(spec, records, output, base, devices):
    """Run after TTS releases the GPUs. Only local source files are embedded."""
    if not records or not globals().get("QA_BUNDLE"):
        return
    import base64
    import zlib
    with tempfile.TemporaryDirectory(prefix="sc-whisper-") as tmp:
        root = Path(tmp)
        for name, content in json.loads(zlib.decompress(base64.b64decode(QA_BUNDLE))).items():
            (root / name).write_text(content, encoding="utf8")
        env = dict(os.environ, HF_HUB_OFFLINE="0", HF_HOME=str(root / "hf"),
                   HF_HUB_CACHE=str(root / "hf/hub"), HF_HUB_DISABLE_XET="1")
        opts = dict(env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        wheels = base / "qa_wheels" if base else None
        if not all(importlib.util.find_spec(p) for p in ("faster_whisper", "pykakasi")):
            pip = [sys.executable, "-m", "pip", "--disable-pip-version-check"]
            packages = ["faster-whisper", "pykakasi"]
            if not wheels or not wheels.is_dir():
                wheels = root / "wheels"
                subprocess.run([*pip, "wheel", "--wheel-dir", str(wheels), *packages],
                               **opts, check=True, timeout=120)
            subprocess.run([*pip, "install", "--no-index", "--find-links", str(wheels), *packages],
                           **opts, check=True, timeout=90)
        model = base / "whisper-small" if base else None
        rows = {r["filename"]: r for r in records.values() if "audit" not in r}
        if not rows:
            return
        request = dict(tasks={t["id"]: t for t in spec["tasks"]}, rows=list(rows.values()),
                       output=str(output.resolve()), model=str(model) if model and model.is_dir() else "small")
        (root / "request.json").write_text(json.dumps(request), encoding="utf8")
        count = min(max(1, devices), len(rows))
        processes = []
        deadline = time.monotonic() + 150 + 6 * len(rows)
        try:
            for i in range(count):
                processes.append(subprocess.Popen(
                    [sys.executable, str(root / "cloud_tts_qa.py"), str(i), str(count)],
                    env=dict(env, CUDA_VISIBLE_DEVICES=str(i)), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            for proc in processes:
                proc.wait(timeout=max(1, deadline - time.monotonic()))
        except subprocess.TimeoutExpired:
            pass
        finally:
            for proc in processes:
                if proc.poll() is None:
                    proc.kill()
                proc.wait()
        for file in root.glob("results-*.jsonl"):
            for line in file.read_text("utf8").splitlines():
                name, audit = json.loads(line)
                rows[name]["audit"] = audit
        print("SC_QA", sum("audit" in r for r in rows.values()), len(rows), flush=True)



def run(spec, assets, output, *, job_assets=None, base=None):
    qa_base = base
    started_at, started = now_iso(), time.monotonic()
    validate_spec(spec)
    output, assets = Path(output), Path(assets)
    job_assets = Path(job_assets) if job_assets else assets
    output.mkdir(parents=True, exist_ok=True)
    resumed = read_done(output, spec)
    if len(resumed) == len(expected_outputs(spec)):
        return pack_result(output, spec, resumed, started_at, time.monotonic() - started, device_count=0)
    bootstrap(output, base)
    os.environ.setdefault("IRODORI_DISABLE_WATERMARK", "1")
    stage_nvme_seconds = 0.0
    if cached_base_models(base):
        t_stage = time.monotonic()
        base = stage_base_to_local_ssd(base)
        stage_nvme_seconds = time.monotonic() - t_stage
        home = base / "hf_cache"
        os.environ.update(SC_TTS_BASE_DIR=str(base), HF_HOME=str(home), HF_HUB_CACHE=str(home / "hub"), HF_HUB_OFFLINE="1")
    import torch
    count = torch.cuda.device_count()
    if count < 1:
        raise RuntimeError("远端没有 CUDA GPU")
    buckets = split_devices(spec["tasks"], count)
    if spec.get("mix") and len(buckets) > 1:
        # The input list is already reversed. Interleave the two tail queues.
        buckets = [spec["tasks"][i::len(buckets)] for i in range(len(buckets))]
    if len(buckets) == 1:
        try:
            gpu_worker(0, buckets[0], spec, assets, job_assets, output)
        except SystemExit:
            pass
    else:
        ctx = multiprocessing.get_context("spawn")
        max_batch = max(1, int(os.environ.get("SC_MAX_TAKE_BATCH", "4")))
        queues = []
        for group in buckets:
            q = ctx.Queue()
            for unit in scheduled_units(group, resumed, max_batch, spec.get("mix")):
                q.put(unit)
            queues.append(q)
        workers = [ctx.Process(target=gpu_worker, args=(i, group, spec, assets, job_assets, output, queues))
                   for i, group in enumerate(buckets)]
        for process_handle in workers:
            process_handle.start()
        for process_handle in workers:
            process_handle.join()
    done = read_done(output, spec)
    complete = len(done) == len(expected_outputs(spec))
    if spec.get("mix"):
        try:
            kaggle_qa(spec, done, output, qa_base, len(buckets))
        except Exception as exc:
            print("SC_QA_FALLBACK", type(exc).__name__, flush=True)
    return pack_result(output, spec, done, started_at, time.monotonic() - started,
                       completed=complete, device_count=len(buckets), stage_nvme_seconds=stage_nvme_seconds)


def colab_prepare(folder, quant):
    """Keep the model in the dedicated interactive Python session across batches."""
    folder = Path(folder)
    bootstrap(folder)
    os.environ.setdefault("IRODORI_DISABLE_WATERMARK", "1")
    import torch
    if not torch.cuda.device_count():
        raise RuntimeError("no GPU")
    return {"model": model_runtime(torch.device("cuda:0"), quant)}


def colab_batch(spec, assets, output, warm):
    validate_spec(spec)
    output, assets = Path(output), Path(assets)
    output.mkdir(parents=True, exist_ok=True)
    start, at = time.monotonic(), now_iso()
    try:
        _gpu_worker(0, spec["tasks"], spec, assets, assets, output, warm=warm)
    except Exception:
        print("SC_BATCH_PARTIAL", flush=True)
    done = read_done(output, spec)
    return pack_result(output, spec, done, at, time.monotonic() - start,
                       completed=len(done) == len(expected_outputs(spec)))


def discover_assets(inputs, tasks):
    versions = {task["adapter"]: task["adapter_version"] for task in tasks if task.get("adapter")}
    adapters, refs = {}, {}
    for directory, dirs, files in os.walk(inputs):
        dirs[:] = sorted(set(dirs) - {"hf_cache", "wheels"})
        if not any(name.startswith(("adapter-", "ref-")) for name in files):
            continue
        folder = Path(directory)
        manifest = folder / "manifest.json"
        fingerprints = (json.loads(manifest.read_text(encoding="utf-8")).get("adapters", {})
                        if versions and manifest.is_file() else {})
        for name in sorted(files):
            if name.startswith("adapter-") and name.endswith(".safetensors"):
                aid = name.removeprefix("adapter-").removesuffix(".safetensors")
                if (aid in versions and aid in fingerprints and spec_hash(fingerprints[aid]) == versions[aid]
                        and (folder / f"adapter-{aid}.json").is_file()):
                    adapters.setdefault(aid, folder)
            elif re.fullmatch(r"ref-[a-f0-9]{64}\.wav", name):
                refs.setdefault(name.removeprefix("ref-"), folder / name)
    if adapters.keys() != versions.keys():
        raise ValueError("Kaggle LoRA Dataset 缺失或版本与任务不一致")
    return adapters, refs


def kaggle_main(payload, dataset=None, *, asset_zip=None, extra_dataset=None, resume_kernel=None):
    import base64
    from io import BytesIO
    import zlib
    root = Path("/kaggle/working")
    inputs = Path("/kaggle/input")
    if time.time() >= globals().get("MIX_EXPIRES", float("inf")):
        raise TimeoutError("expired queue")
    spec = json.loads(zlib.decompress(base64.b64decode(payload)))
    validate_spec(spec)
    job_assets = root / "job-input"
    output = root / "out"
    if asset_zip:
        job_assets.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(BytesIO(base64.b64decode(asset_zip))) as package:
            for name in package.namelist():
                if not re.fullmatch(r"refs/[a-f0-9]{64}\.wav", name):
                    raise ValueError("额外参考音路径无效")
                target = job_assets / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(package.read(name))
    if resume_kernel:
        previous = list(inputs.rglob(f"{resume_kernel}/partial_shard.zip"))
        if len(previous) != 1:
            raise ValueError("无法唯一识别 Kaggle 断点挂载")
        with zipfile.ZipFile(previous[0]) as package:
            manifest = json.loads(package.read("manifest.json"))
            if manifest["spec_sha256"] != spec_hash(spec):
                raise ValueError("恢复文件与当前任务不匹配")
            output.mkdir(parents=True, exist_ok=True)
            expected = expected_outputs(spec)
            for row in manifest["records"]:
                name = expected.get((row["line_id"], row["take"]))
                if name and name == row["filename"]:
                    (output / name).write_bytes(package.read(name))
                    if verified_record(row, output, expected, spec_hash(spec)):
                        append_done(output / "done.jsonl", row)
    adapters, refs = discover_assets(inputs, spec["tasks"])
    assets = root / "lora-assets"
    for name, mount in adapters.items():
        folder = assets / "adapters" / name
        folder.mkdir(parents=True, exist_ok=True)
        for suffix, dest in ((".safetensors", "adapter_model.safetensors"), (".json", "adapter_config.json")):
            (folder / dest).symlink_to(mount / f"adapter-{name}{suffix}")
    for name, source in refs.items():
        target = assets / "refs" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.symlink_to(source)
    manifest = run(spec, assets, output, job_assets=job_assets, base=find_base_cache(inputs))
    name = "out_shard.zip" if manifest["completed"] else "partial_shard.zip"
    os.replace(output / name, root / name)
    checksum = Path(name).with_suffix(".sha256")
    os.replace(output / checksum, root / checksum)
    os.replace(output / "manifest.json", root / "manifest.json")
    # Kaggle 会保留成功进程的输出。每条 WAV 已打包，避免再次下载散文件。
    for name in expected_outputs(spec).values():
        (output / name).unlink(missing_ok=True)


def self_test():
    import numpy as np
    import torch
    from safetensors import safe_open
    from safetensors.torch import save_file

    assert split_text("あ" * 46 + "。短い。") == ["あ" * 45, "あ。短い。"]
    assert len(join_audio([np.ones(2), np.ones(3)])) == 5 + 7680
    assert parse_adapter_key("base_model.model.duration_predictor.modules_to_save.default.head.weight") == (
        "duration_predictor.head.weight", None)
    for target in ("blocks.0.adaLN", "cond_module.0", "in_proj", "out_proj", "text_encoder.blocks.0.mlp.0",
                   "caption_encoder.projector", "speaker_encoder.blocks.0.attn.out",
                   "pretrained_text_backbone.backbone.layers.0.mlp.up_proj"):
        assert parse_adapter_key(f"base_model.model.{target}.lora_B.weight") == (target, "B")
    generator = torch.Generator(device="cpu").manual_seed(17)
    base, a, b, x = (torch.randn(shape, generator=generator, device="cpu")
                     for shape in ((3, 4), (2, 4), (3, 2), (5, 4)))
    temp_root = Path(__file__).resolve().parents[2] / "work/cloud-tts/tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp_root) as tmp:
        root = Path(tmp)
        model = torch.nn.ModuleDict({"projection": torch.nn.Linear(4, 3, bias=False),
                                     "duration_predictor": torch.nn.Linear(2, 1, bias=False)})
        duration = model["duration_predictor"].weight.detach().clone()
        model["projection"].weight.data.copy_(base)
        checkpoint = {"projection.weight": base, "duration_predictor.weight": duration}
        save_file(checkpoint, str(root / "base.safetensors"))
        save_file({"base_model.model.projection.lora_A.weight": a,
                   "base_model.model.projection.lora_B.weight": b,
                   "base_model.model.duration_predictor.modules_to_save.default.weight": -duration},
                   str(root / "adapter_model.safetensors"))
        (root / "adapter_config.json").write_text('{"r":2,"lora_alpha":3}', encoding="utf-8")
        with safe_open(str(root / "base.safetensors"), framework="pt") as orig:
            switch = AdapterSwitch(model, orig, {name: name for name in checkpoint}, "cpu", torch.float32)
            switch.activate(root)
            error = (model["projection"](x) - (x @ base.T + 1.5 * ((x @ a.T) @ b.T))).abs().max().item()
            assert error < 1e-5, error
            assert torch.equal(model["duration_predictor"].weight, -duration)
            switch.restore()
            assert torch.equal(model["projection"].weight, base)
            assert torch.equal(model["duration_predictor"].weight, duration)
            compressed = root / "int8"
            compressed.mkdir()
            pack_adapter_int8(root / "adapter_model.safetensors", compressed / "adapter_model.safetensors")
            (compressed / "adapter_config.json").write_bytes((root / "adapter_config.json").read_bytes())
            switch.activate(compressed)
            expected_audio = x @ base.T + 1.5 * ((x @ a.T) @ b.T)
            row_error = ((model["projection"](x) - expected_audio).norm() / expected_audio.norm()).item()
            assert row_error < .01, row_error
            assert torch.allclose(model["duration_predictor"].weight, -duration, atol=.004, rtol=.01)
        inputs = root / "input"
        for index in (1, 2):
            mount = inputs / "datasets" / "owner" / f"p{index}"
            mount.mkdir(parents=True)
            (mount / f"adapter-lora{index}.safetensors").touch()
            (mount / f"adapter-lora{index}.json").touch()
            (mount / f"ref-{str(index) * 64}.wav").touch()
            (mount / "manifest.json").write_text(json.dumps({"adapters": {f"lora{index}": [index]}}), encoding="utf-8")
        found, refs = discover_assets(inputs, [{"adapter": f"lora{i}", "adapter_version": spec_hash([i])} for i in (1, 2)])
        assert set(found) == {"lora1", "lora2"} and len(refs) == 2
        base_mount = inputs / "kernels" / "owner" / BASE_SLUG
        base_mount.mkdir(parents=True)
        (base_mount / BASE_MANIFEST).write_text('{"version":1}', encoding="utf-8")
        for repo, filename in BASE_FILES.items():
            entry = base_mount / "hf_cache" / repo / filename
            entry.parent.mkdir(parents=True)
            entry.touch()
        assert find_base_cache(inputs) == base_mount and len(cached_base_models(base_mount)) == 3
        tasks = [{"id": f"l{i}", "character": str(i % 2), "chunks": ["a"], "takes": 1} for i in range(4)]
        groups = split_devices(tasks, 2)
        assert [len(g) for g in groups] == [2, 2]
        assert all(len({t["character"] for t in g}) == 1 for g in groups)
        spec = {"project": "test", "tasks": tasks}
        filename = wav_name("test", "l0", 1)
        with wave.open(str(root / filename), "wb") as wav:
            wav.setparams((1, 2, 48000, 0, "NONE", ""))
            wav.writeframes(b"\0\0" * 4800)
        record = {"line_id": "l0", "take": 1, "filename": filename, "sha256": sha256_file(root / filename),
                  "duration_sec": .1, "elapsed_sec": .2, "spec_sha256": spec_hash(spec)}
        append_done(root / "done.jsonl", record)
        assert ("l0", 1) in read_done(root, spec)
        (root / filename).write_bytes(b"broken")
        assert not read_done(root, spec)
    print(f"CPU self-test OK · 2 GPU buckets (simulated) · LoRA max error {error:.3g} · "
          f"INT8 relative error {row_error:.3%} · multi-mount assets, base cache and WAV resume verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spec", type=Path)
    parser.add_argument("--assets", type=Path)
    parser.add_argument("--job-assets", type=Path)
    parser.add_argument("--out", type=Path)
    parser.add_argument("--quant", choices=("auto", "none", "int8"))
    parser.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        os.environ["CUDA_VISIBLE_DEVICES"] = ""
        self_test()
        return 0
    if not all((args.spec, args.assets, args.out)):
        parser.error("需要 --spec、--assets 和 --out")
    try:
        spec = json.loads(args.spec.read_text(encoding="utf-8"))
        if args.quant:
            spec["quant"] = args.quant
        manifest = run(spec, args.assets, args.out, job_assets=args.job_assets)
        return 0 if manifest["completed"] else 2
    except Exception as exc:
        print(f"SC_WORKER_ERROR {type(exc).__name__}", file=sys.stderr)
        return 1



def process(*args, **kwargs):
    # 内嵌 irodori_lora_postproc.py 的后处理，SciPy 由 bootstrap 安装。
    import numpy as np
    from scipy.signal import butter, lfilter, sosfilt, sosfiltfilt

    # Sibilance band used by the de-esser (covers 4-10.5 kHz consonant spikes).
    DEESS_LOW_HZ = 4000.0
    DEESS_HIGH_HZ = 10500.0
    # Maximum gain reduction at deess=1.0 (loud sibilance).
    DEESS_MAX_GR_DB = 10.5
    # Envelope-follower time constant (attack and release share it).
    DEESS_TAU_S = 0.010
    # Only the loud part of the band envelope gets the full reduction; quiet band
    # content (vowels) is barely touched.
    DEESS_KNEE = 0.12
    # 20 * log10(2): converts a dB gain change to a base-2 exponent (np.exp2 is the
    # cheapest array exponential available in numpy).
    _DB_PER_OCTAVE = 20.0 * math.log10(2.0)


    def _prepare(x: Any) -> np.ndarray:
        """Return a finite, flat float64 copy of *x* (NaN/Inf become 0)."""
        y = np.asarray(x, dtype=np.float64).reshape(-1)
        if y.size == 0:
            return y
        return np.nan_to_num(y, nan=0.0, posinf=0.0, neginf=0.0)


    def _clip01(value: Any) -> float:
        try:
            out = float(value)
        except (TypeError, ValueError):
            return 0.0
        if not math.isfinite(out):
            return 0.0
        return min(1.0, max(0.0, out))


    def _deess_prepared(y: np.ndarray, sample_rate: float, strength: float) -> tuple[np.ndarray, float, bool]:
        """De-ess an already-prepared float64 array (see apply_deess)."""
        if strength <= 0.0 or y.size < 32:
            return y, 0.0, False
        sr = float(sample_rate)
        if not math.isfinite(sr) or sr <= 2.0 * DEESS_HIGH_HZ * 1.05:
            return y, 0.0, False

        sos = butter(2, [DEESS_LOW_HZ, DEESS_HIGH_HZ], btype="bandpass", fs=sr, output="sos")
        band = sosfiltfilt(sos, y)

        # One-pole envelope follower on the rectified band.
        alpha = math.exp(-1.0 / (sr * DEESS_TAU_S))
        env = lfilter([1.0 - alpha], [1.0, -alpha], np.abs(band))

        # Use the 98.5th percentile envelope as reference so one sharp transient
        # does not under-trigger other sibilant consonants in the same utterance.
        if env.size >= 64:
            k_idx = min(env.size - 1, max(0, int(env.size * 0.985)))
            ref = float(np.partition(env, k_idx)[k_idx])
            if not math.isfinite(ref) or ref <= 1e-9:
                ref = float(env.max())
        else:
            ref = float(env.max()) if env.size else 0.0
        if not math.isfinite(ref) or ref <= 1e-9:
            return y, 0.0, False

        rel = env / ref
        np.clip(rel, 0.0, 1.0, out=rel)
        # Soft knee: ignore quiet band content, full effect on loud sibilance.
        np.subtract(rel, DEESS_KNEE, out=rel)
        np.clip(rel, 0.0, 1.0, out=rel)
        rel *= 1.0 / (1.0 - DEESS_KNEE)

        max_gr = DEESS_MAX_GR_DB * strength * float(rel.max()) if rel.size else 0.0
        if max_gr <= 0.01:
            return y, 0.0, False

        # gain = 10 ** (-gr_db / 20) == exp2(-rel * DEESS_MAX_GR_DB * strength / 20lg2)
        gain = np.exp2(rel * (-DEESS_MAX_GR_DB * strength / _DB_PER_OCTAVE))
        out = y - band * (1.0 - gain)
        return out, max_gr, True


    def apply_deess(x: Any, sample_rate: float, amount: float = 1.0) -> tuple[np.ndarray, float, bool]:
        """Attenuate 4-9 kHz sibilance by up to DEESS_MAX_GR_DB * amount.

        The band component is estimated zero-phase (``sosfiltfilt``), its envelope
        drives a gain curve, and only the *reduced* part of the band is subtracted
        back out, so the rest of the spectrum stays phase-consistent.

        Returns ``(audio, max_gain_reduction_db, applied)``.
        """
        strength = _clip01(amount)
        if strength <= 0.0:
            return _prepare(x), 0.0, False
        return _deess_prepared(_prepare(x), sample_rate, strength)


    def _adaptive_highshelf_prepared(
        y: np.ndarray,
        sample_rate: float,
        strength: float,
        cutoff_hz: float = 8500.0,
        max_cut_db: float = 5.0,
    ) -> tuple[np.ndarray, float]:
        """Attenuate >=8.5 kHz breathy air only when >8 kHz energy exceeds 0.8%."""
        if strength <= 0.0 or y.size < 64:
            return y, 0.0
        sr = float(sample_rate)
        if not math.isfinite(sr) or sr <= 2.0 * cutoff_hz * 1.05:
            return y, 0.0

        # Measure >8 kHz ratio on strided slices (~0.3 ms) so already-warm clips stay bright.
        stride = max(1, y.size // 65536)
        sub = y[::stride] if stride > 1 else y
        spec = np.abs(np.fft.rfft(sub)) ** 2
        freqs = np.fft.rfftfreq(sub.size, stride / sr)
        tot = float(np.sum(spec))
        if tot <= 1e-12:
            return y, 0.0
        hf_ratio = float(np.sum(spec[freqs >= 8000.0]) / tot)
        if hf_ratio <= 0.008:
            return y, 0.0

        scale = min(1.0, (hf_ratio - 0.008) / 0.010)
        cut_db = max_cut_db * scale * strength
        if cut_db <= 0.1:
            return y, 0.0

        # Standard RBJ 2nd-order high-shelf filter (S=0.7).
        a_amp = 10.0 ** (-cut_db / 40.0)
        w0 = 2.0 * math.pi * cutoff_hz / sr
        cos_w0 = math.cos(w0)
        sin_w0 = math.sin(w0)
        alpha = (sin_w0 / 2.0) * math.sqrt((a_amp + 1.0 / a_amp) * (1.0 / 0.7 - 1.0) + 2.0)
        two_sqrt_a_alpha = 2.0 * math.sqrt(a_amp) * alpha
        b0 = a_amp * ((a_amp + 1.0) + (a_amp - 1.0) * cos_w0 + two_sqrt_a_alpha)
        b1 = -2.0 * a_amp * ((a_amp - 1.0) + (a_amp + 1.0) * cos_w0)
        b2 = a_amp * ((a_amp + 1.0) + (a_amp - 1.0) * cos_w0 - two_sqrt_a_alpha)
        a0 = (a_amp + 1.0) - (a_amp - 1.0) * cos_w0 + two_sqrt_a_alpha
        a1 = 2.0 * ((a_amp - 1.0) - (a_amp + 1.0) * cos_w0)
        a2 = (a_amp + 1.0) - (a_amp - 1.0) * cos_w0 - two_sqrt_a_alpha
        sos = np.array([[b0 / a0, b1 / a0, b2 / a0, 1.0, a1 / a0, a2 / a0]], dtype=np.float64)
        return sosfilt(sos, y), cut_db


    def _lowpass_prepared(y: np.ndarray, sample_rate: float, cutoff_hz: float) -> tuple[np.ndarray, bool]:
        """Low-pass an already-prepared float64 array (see apply_lowpass)."""
        try:
            cutoff = float(cutoff_hz)
        except (TypeError, ValueError):
            return y, False
        sr = float(sample_rate)
        if y.size < 32 or not math.isfinite(cutoff) or not math.isfinite(sr):
            return y, False
        if cutoff >= 19999.5 or cutoff >= 0.45 * sr or sr <= 0.0:
            return y, False
        sos = butter(4, cutoff, btype="low", fs=sr, output="sos")
        return sosfilt(sos, y), True


    def apply_lowpass(x: Any, sample_rate: float, cutoff_hz: float) -> tuple[np.ndarray, bool]:
        """4th-order Butterworth low-pass; skipped at >= 20000 Hz (and near Nyquist)."""
        return _lowpass_prepared(_prepare(x), sample_rate, cutoff_hz)


    def _normalize_prepared(y: np.ndarray, dbfs: float) -> tuple[np.ndarray, bool]:
        """Peak-normalize an already-prepared float64 array (see apply_normalize)."""
        try:
            target = float(dbfs)
        except (TypeError, ValueError):
            return y, False
        if y.size == 0 or not math.isfinite(target) or target >= 0.0:
            return y, False
        peak = float(np.max(np.abs(y)))
        if peak <= 1e-9:
            return y, False
        return y * (10.0 ** (target / 20.0) / peak), True


    def apply_normalize(x: Any, dbfs: float) -> tuple[np.ndarray, bool]:
        """Scale the peak to *dbfs* dBFS (only when negative)."""
        return _normalize_prepared(_prepare(x), dbfs)


    def process(
        x: Any,
        sample_rate: float,
        *,
        deess: float = 0.0,
        lowpass_hz: int = 20000,
        normalize_dbfs: float = 0.0,
    ) -> tuple[np.ndarray, dict[str, Any]]:
        """Run de-ess -> lowpass -> normalize and return ``(float32 audio, info)``.

        ``deess`` is the 0-1 strength, ``lowpass_hz`` the cutoff (20000 = off) and
        ``normalize_dbfs`` the peak target (0 = off).  Never raises on bad audio:
        the result is always finite and clipped to [-1, 1].
        """
        started = time.perf_counter()
        try:
            sr = float(sample_rate)
        except (TypeError, ValueError):
            sr = 0.0
        if not math.isfinite(sr):
            sr = 0.0
        amount = _clip01(deess)

        y = _prepare(x)
        deess_gr = 0.0
        deess_on = False
        shelf_db = 0.0
        if amount > 0.0:
            y, deess_gr, deess_on = _deess_prepared(y, sr, amount)
            y, shelf_db = _adaptive_highshelf_prepared(y, sr, amount)

        y, lowpass_on = _lowpass_prepared(y, sr, lowpass_hz)
        y, normalize_on = _normalize_prepared(y, normalize_dbfs)

        y = np.clip(
            np.nan_to_num(y, nan=0.0, posinf=1.0, neginf=-1.0), -1.0, 1.0
        ).astype(np.float32, copy=False)

        elapsed_ms = (time.perf_counter() - started) * 1000.0
        info = {
            "sample_rate": int(sr),
            "samples": int(y.size),
            "deess": round(amount, 4),
            "deess_applied": bool(deess_on),
            "deess_max_gr_db": round(deess_gr, 2),
            "highshelf_cut_db": round(shelf_db, 2),
            "lowpass_hz": int(lowpass_hz),
            "lowpass_applied": bool(lowpass_on),
            "normalize_dbfs": float(normalize_dbfs),
            "normalize_applied": bool(normalize_on),
            "ms": round(elapsed_ms, 3),
            "applied": bool(deess_on or lowpass_on or normalize_on),
        }
        return y, info

    return process(*args, **kwargs)


if __name__ == "__main__":
    raise SystemExit(main())
