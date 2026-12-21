"""Resident INT4 DiT with mapped conditions and dynamic LoRA adapters."""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import re
import struct
import tempfile
from threading import Lock, RLock
from time import perf_counter
from types import SimpleNamespace

import torch
from torchao.quantization import Int4TilePackedTo4dTensor
from torchao.utils import TorchAOBaseTensor

from irodori_lowmem import (
    BACKBONE, EMBEDDING, MappedSafetensors, StreamedWeights, load_parameter, load_runtime,
    set_state_tensor, tensor_entries, upstream,
    weight_bindings,
)
from irodori_lora_postproc import process

ROOT = Path(__file__).resolve().parents[2]
CHECKPOINT = ROOT / 'work/models/irodori-v4-large-int4/model.safetensors'
LATENTS = ROOT / 'work/cache/irodori-lora-latents'
ADAPTER_CACHE = ROOT / 'work/cache/irodori-lora-bf16'
ADAPTER_FILES = ('adapter_model.safetensors', 'adapter_config.json')
MIN_CONDITION_HEADROOM = math.ceil(1.2 * 2**30)
AUTO_CONDITION_BUDGET = 512 * 2**20
DURATION = 'duration_predictor.'
# v2.3 adds MLP, AdaLN, conditioning and backbone projections to the v2.2 targets.
PROJECTION = re.compile(r'base_model\.model\.((?!duration_predictor\.).+?)\.lora_([AB])\.weight')
DURATION_KEY = re.compile(r'base_model\.model\.duration_predictor\.(?:modules_to_save\.default\.)?(.+)')


def parse_adapter_key(key):
    match = PROJECTION.fullmatch(key)
    if match:
        return match.groups()
    match = DURATION_KEY.fullmatch(key)
    if match:
        return DURATION + match[1], None
    raise ValueError(f'Unsupported LoRA tensor: {key}')


@dataclass(frozen=True)
class Adapter:
    path: Path
    projections: dict
    duration: dict
    scale: float


def adapter_version(directory):
    return tuple((info.st_mtime_ns, info.st_size) for info in ((directory / name).stat() for name in ADAPTER_FILES))


def adapter_fingerprint(directory, versions):
    source = os.path.normcase(str(directory / ADAPTER_FILES[0]))
    return json.dumps([source, versions], separators=(',', ':'))


def write_bf16_adapter(source, target, fingerprint, directory, versions):
    header = {'__metadata__': {'source': fingerprint}}
    offset = 0
    for name, entry in source.index.items():
        size = math.prod(entry['shape']) * torch.bfloat16.itemsize
        header[name] = {'dtype': 'BF16', 'shape': entry['shape'], 'data_offsets': [offset, offset + size]}
        offset += size
    encoded = json.dumps(header, separators=(',', ':')).encode('utf-8')
    encoded += b' ' * (-len(encoded) % 8)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, delete=False) as output:
        pending = Path(output.name)
        try:
            output.write(struct.pack('<Q', len(encoded)))
            output.write(encoded)
            for name in source.keys():
                data = source.get_tensor(name, dtype=torch.bfloat16).reshape(-1).view(torch.uint8).numpy()
                output.write(memoryview(data))
            output.close()
            if adapter_version(directory) != versions:
                raise ValueError(f'LoRA files changed during conversion: {directory}')
            try:
                os.replace(pending, target)
            except PermissionError:
                # On Windows a second process can already be reading the cache it just published.
                if not target.is_file() or MappedSafetensors(target).metadata().get('source') != fingerprint:
                    raise
        finally:
            output.close()
            pending.unlink(missing_ok=True)


def load_adapter(directory, versions, cache_dir, *, dtype=torch.bfloat16):
    config = json.loads((directory / ADAPTER_FILES[1]).read_text(encoding='utf-8-sig'))
    rank, alpha = int(config['r']), float(config['lora_alpha'])
    if (rank <= 0 or not math.isfinite(alpha) or config.get('use_rslora')
            or config.get('use_dora') or config.get('rank_pattern') or config.get('alpha_pattern')):
        raise ValueError(f'Unsupported LoRA config in {directory.name}')
    path = directory / ADAPTER_FILES[0]
    target = cache_dir / directory.parent.name / f'{directory.name}.safetensors'
    fingerprint = adapter_fingerprint(directory, versions)
    weights = None
    if dtype == torch.bfloat16 and target.is_file():
        try:
            candidate = MappedSafetensors(target)
            if candidate.metadata().get('source') == fingerprint:
                weights = candidate
            del candidate
        except (ValueError, OSError, struct.error):
            pass
    source = weights or MappedSafetensors(path)
    pairs, duration, projections = {}, {}, {}
    for key, entry in source.index.items():
        name, side = parse_adapter_key(key)
        item = (key, tuple(entry['shape']))
        if side is None:
            if name in duration:
                raise ValueError(f'Duplicate LoRA duration tensor: {name}')
            duration[name] = item
        else:
            pairs.setdefault(name, {})[side] = item
    for name, pair in pairs.items():
        if set(pair) != {'A', 'B'}:
            raise ValueError(f'Invalid LoRA A/B pair: {name}')
        a, b = pair['A'], pair['B']
        if len(a[1]) != 2 or len(b[1]) != 2 or a[1][0] != rank or b[1][1] != rank:
            raise ValueError(f'Invalid LoRA A/B pair: {name}')
        projections[name] = (a, b)
    if not projections:
        raise ValueError(f'Missing LoRA projection tensors in {directory.name}')
    if dtype == torch.bfloat16 and weights is None:
        write_bf16_adapter(source, target, fingerprint, directory, versions)
    return Adapter(target if dtype == torch.bfloat16 else path, projections, duration, alpha / rank)


def prepare_int4_linears(model):
    for module in model.modules():
        if type(module) is torch.nn.Linear and isinstance(module.weight, Int4TilePackedTo4dTensor):
            module.forward = packed_int4_forward(module.weight, module.bias)


def packed_int4_forward(weight, bias):
    # The resident TorchAO weights never change. Bind its existing tinygemm kernel
    # arguments once, and omit the padding copy when the input is already aligned.
    packed, scales = weight.qdata, weight.scale_and_zero
    in_features, out_features = weight.shape[1], weight.shape[0]
    groupsize, pre_scale = weight.block_size[-1], weight.act_pre_scale
    padding = -in_features % 1024

    def forward(input):
        shape = input.shape
        if shape[-1] != in_features or not input.numel():
            return torch.nn.functional.linear(input, weight, bias)
        if pre_scale is not None:
            input = input * pre_scale
        dtype = input.dtype
        activations = input.reshape(-1, in_features).to(torch.bfloat16)
        if padding or not activations.is_contiguous():
            activations = torch.nn.functional.pad(activations, (0, padding))
        output = torch.ops.aten._weight_int4pack_mm(activations, packed, groupsize, scales)
        output = output[:, :out_features].reshape(*shape[:-1], out_features)
        if bias is not None:
            output += bias.to(output.dtype)
        return output.to(dtype)

    return forward


@torch.jit.script
def apply_lora_delta(output: torch.Tensor, x: torch.Tensor, a: torch.Tensor,
                     b: torch.Tensor, scale: float) -> torch.Tensor:
    # Keep BF16 rounding between the projections and before the final addition.
    x = x.to(dtype=a.dtype)
    delta = torch.nn.functional.linear(torch.nn.functional.linear(x, a), b)
    return output + (delta * scale).to(output.dtype)


def lora_forward(forward, a, b, scale):
    # Bind the ranked delta once, bypassing the per-call forward-hook dispatcher.
    def add_delta(input):
        return apply_lora_delta(forward(input), input, a, b, scale)
    return add_delta


@contextmanager
def reuse_conditions(model):
    """Share one encoding between duration prediction and sampling within a request."""
    encode = model.encode_conditions
    arguments = result = None

    def reuse(**kwargs):
        nonlocal arguments, result
        if (arguments is not None and kwargs.keys() == arguments.keys()
                and all(value is arguments[name] or (isinstance(value, str) and value == arguments[name])
                        for name, value in kwargs.items())):
            cached = result
            arguments = result = None
            return cached
        result = encode(**kwargs)
        arguments = kwargs
        return result

    original = vars(model).get('encode_conditions')
    model.encode_conditions = reuse
    try:
        yield
    finally:
        if original is None:
            del model.encode_conditions
        else:
            model.encode_conditions = original


class CachedConditions(StreamedWeights):
    def __init__(self, path, entries, device, dtype):
        super().__init__(path, entries, device, dtype)
        self.base = {}
        self.resident = {}
        self.duration = None
        self.merged = {}
        self.source = None
        self.groups = []

    def set_resident(self, *, budget=None):
        # Warm GPU weights from a temporary view. The streaming view stays untouched
        # until it is needed again, so the same pages do not stay resident on the host.
        upload = MappedSafetensors(self.path)
        resident = {}
        remaining = budget
        for group in self.groups:
            if group[0].startswith(DURATION):
                continue
            if remaining is not None:
                if not group[0].startswith(BACKBONE):
                    continue
                size = sum(upload.index[key]['data_offsets'][1] - upload.index[key]['data_offsets'][0]
                           for name in group for key in (self.entries[name][0] or (name,)))
                if size > remaining:
                    continue
                remaining -= size
            for name in group:
                resident[name] = load_parameter(name, self.entries, upload.get_tensor, self.device, self.dtype)
        self.resident = resident

    def drop_resident(self):
        self.resident.clear()
        self.merged = {name: tensor.cpu() for name, tensor in self.merged.items()}

    def on_device(self, tensor):
        if isinstance(tensor, TorchAOBaseTensor):
            # TorchAO's wrapper .to() doesn't accept non_blocking.
            return tensor._apply_fn_to_data(lambda value: value.to(self.device, non_blocking=True))
        return tensor.to(self.device, non_blocking=True)

    def bind(self, bindings):
        try:
            duration = upload = None
            if self.duration is not None and bindings and bindings[0][0].startswith(DURATION):
                adapter, fingerprint = self.duration
                duration = open_cached_adapter(adapter, fingerprint, self.dtype)
            elif self.source is not None and any(name not in self.resident and name not in self.merged
                                                 for name, *_ in bindings):
                upload = MappedSafetensors(self.path)
            for name, module, attr, _ in bindings:
                if duration is not None:
                    key, _ = adapter.duration[name]
                    tensor = duration.get_tensor(key, self.device, self.dtype)
                elif name in self.resident:
                    tensor = self.merged.get(name, self.resident[name])
                elif upload is not None and name not in self.merged:
                    # Finish the copy before dropping this group's temporary file view.
                    tensor = load_parameter(name, self.entries, upload.get_tensor, self.device, self.dtype)
                else:
                    tensor = self.merged.get(name, self.base[name])
                    tensor = self.on_device(tensor)
                module._parameters[attr] = torch.nn.Parameter(tensor, requires_grad=False)
        except Exception:
            self.release(bindings)
            raise


def load_cached_weights(model, path, checkpoint, device, dtype, _config):
    remaining = model.state_dict()
    entries = tensor_entries(checkpoint)
    cached = CachedConditions(path, entries, device, dtype)
    # Let the upload-only mapping go after load so the DiT's source pages do not
    # stay in the process working set alongside the streamed condition pages.
    cached.source = MappedSafetensors(path)
    deferred = tuple(f'{BACKBONE}layers.{index}.' for index in range(
        len(model.pretrained_text_backbone.backbone.layers))) + ('speaker_encoder.', DURATION)
    for name in entries:
        if name.startswith(deferred):
            tensor = load_parameter(name, entries, cached.source.get_tensor, 'cpu', dtype)
            if remaining.pop(name).shape != tensor.shape:
                raise ValueError(f'Checkpoint tensor shape mismatch: {name}')
            cached.base[name] = tensor
        else:
            target = 'cpu' if name.startswith(EMBEDDING) else device
            read = cached.source.get_tensor if target == 'cpu' else checkpoint.get_tensor
            tensor = load_parameter(name, entries, read, target, None if target == 'cpu' else dtype)
            set_state_tensor(model, name, tensor, remaining)
    if remaining:
        raise ValueError(f'Checkpoint state mismatch: missing {list(remaining)[:8]}')
    bound = set()
    for prefix in deferred:
        bindings = tuple(weight_bindings(model, prefix))
        group = tuple(name for name, *_ in bindings)
        if not group:
            continue
        cached.groups.append(group)
        bound.update(group)
        cached.hooks(model.get_submodule(prefix[:-1]), bindings)
    if bound != cached.base.keys():
        raise ValueError('Unexpected persistent buffer in streamed Irodori conditions')
    return cached


class LoraSwitch:
    def __init__(self, model, conditions, device, dtype, capacity=3, *, cache_dir=ADAPTER_CACHE, merge=False):
        if capacity < 1:
            raise ValueError('Adapter cache capacity must be positive')
        self.model = model
        self.conditions = conditions
        self.device, self.dtype, self.capacity = device, dtype, capacity
        self.cache_dir, self.merge = cache_dir, merge
        self.cache = OrderedDict()
        self.active = None
        self.forwards = []
        self.merged = []

    def activate(self, directory):
        if directory is None:
            self.clear()
            return
        directory = Path(directory).resolve()
        versions = adapter_version(directory)
        key = directory, versions
        if key == self.active and self.cache[key].path.is_file():
            return
        adapter = self.cache.get(key)
        if adapter is None or not adapter.path.is_file():
            adapter = load_adapter(directory, versions, self.cache_dir, dtype=self.dtype)

        duration = {name: value for name, value in self.conditions.base.items() if name.startswith(DURATION)}
        if adapter.duration.keys() != duration.keys() or any(
                shape != duration[name].shape for name, (_, shape) in adapter.duration.items()):
            raise ValueError(f'LoRA duration predictor does not match the checkpoint: {directory.name}')
        modules = {}
        for name, (a, b) in adapter.projections.items():
            module = self.model.get_submodule(name)
            if (a[1][1], b[1][0]) != (getattr(module, 'in_features', None), getattr(module, 'out_features', None)):
                raise ValueError(f'LoRA projection shape does not match the checkpoint: {name}')
            modules[name] = module
        fingerprint = adapter_fingerprint(directory, versions)
        weights = open_cached_adapter(adapter, fingerprint, self.dtype)
        self.clear()
        try:
            for name, projection in adapter.projections.items():
                a, b = (weights.get_tensor(tensor_key, self.device, self.dtype) for tensor_key, _ in projection)
                module = modules[name]
                if self.merge and self.fold_weight(name, module, a, b, adapter.scale):
                    continue
                self.forwards.append((module, vars(module).get('forward')))
                module.forward = lora_forward(module.forward, a, b, adapter.scale)
            self.conditions.duration = (adapter, fingerprint)
        except Exception:
            self.clear()
            raise
        self.cache[key] = adapter
        self.cache.move_to_end(key)
        if len(self.cache) > self.capacity:
            self.cache.popitem(last=False)
        self.active = key

    def fold_weight(self, name, module, a, b, scale):
        name += '.weight'
        streamed = name in self.conditions.base
        base = self.conditions.base[name] if streamed else module.weight
        if base.dtype != torch.bfloat16 or isinstance(base, TorchAOBaseTensor):
            return False
        merged = torch.addmm(base.to(self.device, dtype=torch.float32), b.float(), a.float(), alpha=scale)
        merged = merged.to(dtype=base.dtype)
        if streamed:
            self.conditions.merged[name] = merged if name in self.conditions.resident else merged.cpu()
        else:
            self.merged.append((module, name))
            module.weight = torch.nn.Parameter(merged, requires_grad=False)
        return True

    def clear(self):
        for module, forward in self.forwards:
            if forward is None:
                del module.forward
            else:
                module.forward = forward
        self.forwards.clear()
        for module, name in self.merged:
            base = self.conditions.source.get_tensor(name, self.device, self.dtype)
            module.weight = torch.nn.Parameter(base, requires_grad=False)
        self.merged.clear()
        self.conditions.merged.clear()
        self.conditions.duration = None
        self.active = None


def open_cached_adapter(adapter, fingerprint, dtype):
    weights = MappedSafetensors(adapter.path)
    if dtype == torch.bfloat16 and weights.metadata().get('source') != fingerprint:
        raise ValueError(f'LoRA cache changed during activation: {adapter.path}')
    return weights


def latent_cache_key(ref_wavs, codec_repo, ref_normalize_db, *, ensure_max=True, max_ref_seconds=None):
    sources = []
    for ref in ref_wavs:
        path = Path(ref).resolve()
        info = path.stat()
        sources.append((os.path.normcase(str(path)), info.st_mtime_ns, info.st_size))
    identity = [sources, codec_repo, ref_normalize_db, ensure_max, max_ref_seconds]
    return hashlib.sha256(json.dumps(identity, ensure_ascii=False).encode('utf-8')).hexdigest()[:16]


class ReferenceLatents:
    def __init__(self, directory, runtime):
        self.directory = Path(directory)
        self.runtime = runtime

    def get(self, ref_wavs, normalize_db, ensure_max, max_ref_seconds):
        key = latent_cache_key(ref_wavs, self.runtime.key.codec_repo, normalize_db,
                               ensure_max=ensure_max, max_ref_seconds=max_ref_seconds)
        path = self.directory / f'{key}.pt'
        if path.is_file():
            return path, True

        codec = self.runtime.codec
        limit = (max(1, math.ceil(max_ref_seconds * codec.sample_rate / codec.model.hop_length))
                 if max_ref_seconds > 0 else None)
        pieces, frames = [], 0
        for ref in ref_wavs:
            waveform, sr = upstream._load_audio(ref)
            if len(ref_wavs) == 1 and limit is not None:
                waveform = waveform[:, :max(1, int(max_ref_seconds * sr))]
            piece = codec.encode_waveform(waveform.unsqueeze(0), sample_rate=sr,
                                          normalize_db=normalize_db, ensure_max=ensure_max).cpu()
            if not piece.shape[1]:
                raise ValueError(f'Reference waveform produced an empty latent: {ref}')
            pieces.append(piece)
            frames += piece.shape[1]
            if limit is not None and frames >= limit:
                break
        latent = torch.cat(pieces, dim=1)[:, :limit].contiguous()
        self.directory.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as handle:
            pending = Path(handle.name)
            try:
                torch.save(latent, handle)
                handle.close()
                os.replace(pending, path)
            finally:
                handle.close()
                pending.unlink(missing_ok=True)
        return path, False


class UnwatermarkedRuntime(upstream.InferenceRuntime):
    """Initialize the upstream synthesis state without loading SilentCipher."""
    def __init__(self, *, key, model, **state):
        self.__dict__.update(state)
        self.key, self.model = key, model
        self.model_device = upstream.resolve_runtime_device(key.model_device)
        self.codec_device = upstream.resolve_runtime_device(key.codec_device)
        # The streamer also wraps encode_one when the watermark is enabled.
        self.watermarker = SimpleNamespace(ready=False, encode_one=lambda audio, **_kwargs: audio)
        self._infer_lock = Lock()
        self._model_dtype = next(model.parameters()).dtype
        self._lora_adapter_names = {}


class FastIrodoriLoraEngine:
    def __init__(self, checkpoint=CHECKPOINT, *, codec_repo='Aratako/Semantic-DACVAE-Japanese-32dim',
                 cache_dir=LATENTS, adapter_cache_dir=ADAPTER_CACHE,
                 adapter_capacity=None, disable_watermark=None):
        self.key = upstream.RuntimeKey(checkpoint=str(Path(checkpoint).resolve()), codec_repo=codec_repo,
                                       model_device='cuda', model_precision='bf16',
                                       codec_device='cuda', codec_precision='fp32')
        self.cache_dir = cache_dir
        self.adapter_cache_dir = Path(adapter_cache_dir)
        self.adapter_capacity = int(os.environ.get('IRODORI_ADAPTER_CAPACITY', '1')) if adapter_capacity is None else adapter_capacity
        self.disable_watermark = (os.environ.get('IRODORI_DISABLE_WATERMARK', '1') != '0'
                                  if disable_watermark is None else disable_watermark)
        self.resident_mode = os.environ.get('IRODORI_RESIDENT_CONDITIONS', 'auto').strip().lower()
        if self.resident_mode not in {'auto', '0', '1'}:
            raise ValueError('IRODORI_RESIDENT_CONDITIONS must be auto, 0, or 1')
        self.merge_lora = os.environ.get('IRODORI_MERGE_LORA', '0') == '1'
        self.runtime = self.switch = self.latents = None
        self.lock = RLock()

    @torch.inference_mode()
    def load(self):
        with self.lock:
            self._load()

    def _load(self):
        if self.runtime is not None:
            return
        if not torch.cuda.is_available():
            raise RuntimeError('The Irodori INT4 LoRA engine requires CUDA')
        conditions = None

        def capture(*args):
            nonlocal conditions
            conditions = load_cached_weights(*args)
            return conditions

        runtime = load_runtime(self.key, {'streamCodec': True, 'mmapWeights': True, 'codecPhaseWeights': True},
                               weight_loader=capture, runtime_factory=(
                                   UnwatermarkedRuntime if self.disable_watermark else upstream.InferenceRuntime),
                               clear_phase_cache=False)
        prepare_int4_linears(runtime.model)
        torch.cuda.synchronize(runtime.model_device)
        torch.cuda.empty_cache()
        if self.resident_mode == '1' or (self.resident_mode == 'auto'
                and torch.cuda.mem_get_info(runtime.model_device)[0] >= MIN_CONDITION_HEADROOM):
            try:
                conditions.set_resident(budget=AUTO_CONDITION_BUDGET if self.resident_mode == 'auto' else None)
            except torch.cuda.OutOfMemoryError:
                if self.resident_mode == '1':
                    raise
            torch.cuda.synchronize(runtime.model_device)
            torch.cuda.empty_cache()
        self.switch = LoraSwitch(runtime.model, conditions, runtime.model_device,
                                 torch.bfloat16, self.adapter_capacity,
                                 cache_dir=self.adapter_cache_dir, merge=self.merge_lora)
        self.latents = ReferenceLatents(self.cache_dir, runtime)
        self.runtime = runtime

    def status(self):
        loaded = self.runtime is not None
        active = self.switch.active if loaded else None
        return {'loaded': loaded, 'checkpoint': self.key.checkpoint,
                'active_lora': active[0].parent.name if active else None,
                'watermark_enabled': bool(loaded and self.runtime.watermarker.ready),
                'vram_mib': round(torch.cuda.memory_allocated() / 2**20, 2) if loaded else 0,
                'reserved_vram_mib': round(torch.cuda.memory_reserved() / 2**20, 2) if loaded else 0}

    @torch.inference_mode()
    def synthesize(self, text, *, lora_dir=None, options=None):
        with self.lock:
            self._load()
            try:
                return self._synthesize(text, lora_dir, options)
            except torch.cuda.OutOfMemoryError:
                if self.resident_mode != 'auto' or not self.switch.conditions.resident:
                    raise
            self.switch.conditions.drop_resident()
            torch.cuda.empty_cache()
            return self._synthesize(text, lora_dir, options)

    def _synthesize(self, text, lora_dir, options):
        device = self.runtime.model_device
        torch.cuda.reset_peak_memory_stats(device)
        options = dict(options or {})
        postproc = {'deess': options.pop('deess', 0.0), 'lowpass_hz': options.pop('lowpass_hz', 20000),
                    'normalize_dbfs': options.pop('normalize_dbfs', -0.5)}
        defaults = {'num_steps': 28, 'cfg_scale_text': 2.9, 'cfg_scale_speaker': 4.0}
        request = upstream.SamplingRequest(text=text, **(defaults | options))
        started = perf_counter()
        self.switch.activate(lora_dir)
        torch.cuda.synchronize(device)
        lora_ms = (perf_counter() - started) * 1000
        started = perf_counter()
        hit = False
        refs = [request.ref_wav] if request.ref_wav else request.ref_wavs
        if refs and not request.no_ref and self.runtime.model_cfg.use_speaker_condition_resolved:
            max_seconds = request.max_ref_seconds
            if max_seconds is None:
                max_seconds = self.runtime.default_max_ref_seconds
            path, hit = self.latents.get(refs, request.ref_normalize_db,
                                         request.ref_ensure_max, max_seconds)
            request = replace(request, ref_wav=None, ref_wavs=None, ref_latent=str(path))
        latent_ms = (perf_counter() - started) * 1000
        started = perf_counter()
        with reuse_conditions(self.runtime.model):
            result = self.runtime.synthesize(request)
        synth_ms = (perf_counter() - started) * 1000
        started = perf_counter()
        audio, _ = process(result.audio.float().cpu().numpy(), result.sample_rate, **postproc)
        stats = {
            'lora_ms': round(lora_ms, 2), 'latent_cache_hit': hit, 'latent_ms': round(latent_ms, 2),
            'synth_ms': round(synth_ms, 2), 'postproc_ms': round((perf_counter() - started) * 1000, 2),
            'peak_vram_mib': round(torch.cuda.max_memory_allocated(device) / 2**20, 2),
            'peak_reserved_vram_mib': round(torch.cuda.max_memory_reserved(device) / 2**20, 2),
            'seed': result.used_seed,
            'stages_ms': {name: round(seconds * 1000, 2) for name, seconds in result.stage_timings},
        }
        # Keep a small reserve for the next line and return larger transient
        # codec/activation slabs to the shared 6 GiB GPU.
        if torch.cuda.memory_reserved(device) - torch.cuda.memory_allocated(device) > 512 * 2**20:
            torch.cuda.empty_cache()
        return audio, result.sample_rate, stats
