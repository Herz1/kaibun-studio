"""Stream the local Large INT4 checkpoint into an inference-only runtime."""
from __future__ import annotations

import json
from contextlib import contextmanager, nullcontext
import mmap
from pathlib import Path
import struct
from types import MethodType
import warnings

import torch
from accelerate import init_empty_weights
from irodori_tts import inference_runtime as upstream
from safetensors import safe_open
from torchao.prototype.safetensors.safetensors_support import unflatten_tensor_state_dict


BACKBONE = 'pretrained_text_backbone.backbone.'
EMBEDDING = BACKBONE + 'embed_tokens.'


def read_tensor_index(stream):
    length = stream.read(8)
    if len(length) != 8:
        raise ValueError('Missing safetensors header length')
    size = struct.unpack('<Q', length)[0]
    if size > 100_000_000:
        raise ValueError('Oversized safetensors header')
    header = json.loads(stream.read(size))
    if not isinstance(header, dict):
        raise ValueError('Invalid safetensors header')
    return 8 + size, header


class MappedSafetensors:
    """Read-only safetensors views without Windows copy-on-write commit."""

    dtypes = {'BF16': torch.bfloat16, 'F16': torch.float16, 'F32': torch.float32,
              'F64': torch.float64, 'I32': torch.int32, 'I64': torch.int64,
              'I16': torch.int16, 'I8': torch.int8, 'U8': torch.uint8, 'BOOL': torch.bool}

    def __init__(self, path):
        with path.open('rb') as stream:
            self.offset, self.index = read_tensor_index(stream)
            self.mapping = mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_READ)
        self._metadata = self.index.pop('__metadata__', {})
        end = max((entry['data_offsets'][1] for entry in self.index.values()), default=0)
        if self.offset + end != len(self.mapping):
            raise ValueError(f'Safetensors data size does not match its header: {path}')

    def metadata(self):
        return self._metadata

    def keys(self):
        return self.index.keys()

    def get_tensor(self, name, device='cpu', dtype=None):
        entry = self.index[name]
        start, end = entry['data_offsets']
        source_dtype = self.dtypes[entry['dtype']]
        if end == start:
            return torch.empty(entry['shape'], device=device, dtype=dtype or source_dtype)
        # PyTorch permits writes to these views, but every caller treats them as immutable.
        # Tensor storage keeps the mapping alive when the reader itself goes out of scope.
        with warnings.catch_warnings():
            warnings.filterwarnings('ignore', message='The given buffer is not writable.*', category=UserWarning)
            tensor = torch.frombuffer(self.mapping, dtype=source_dtype, offset=self.offset + start,
                                      count=(end - start) // source_dtype.itemsize).reshape(entry['shape'])
        return tensor.to(device=device, dtype=dtype or source_dtype)


def tensor_reader(path, stream, index):
    """Use bounded reads for uploaded weights, keeping GPU pages out of the CPU mmap."""
    base, entries = index
    dtypes = {'BF16': torch.bfloat16, 'I32': torch.int32, 'F32': torch.float32}

    def read(name, device, dtype):
        entry = entries[name]
        start, end = entry['data_offsets']
        stream.seek(base + start)
        contents = bytearray(end - start)
        if stream.readinto(contents) != len(contents):
            raise ValueError(f'Truncated checkpoint tensor {path}: {name}')
        tensor = torch.frombuffer(contents, dtype=dtypes[entry['dtype']]).reshape(entry['shape'])
        return tensor.to(device=device, dtype=dtype or tensor.dtype)

    return read


def set_state_tensor(model, name, tensor, remaining):
    if remaining.pop(name).shape != tensor.shape:
        raise ValueError(f'Checkpoint tensor shape mismatch: {name}')
    parent, attr = name.rsplit('.', 1) if '.' in name else ('', name)
    module = model.get_submodule(parent)
    if attr in module._parameters:
        module._parameters[attr] = torch.nn.Parameter(tensor, requires_grad=False)
    else:
        module._buffers[attr] = tensor


def tensor_entries(checkpoint):
    metadata = checkpoint.metadata()
    entries = {}
    used = set()
    for name in json.loads(metadata['tensor_names']):
        description = json.loads(metadata[name])
        keys = None
        if description['_type'] != 'Tensor':
            module, weight = name.rsplit('.', 1)
            keys = [f'{module}._{weight}_{part}' for part in description['_tensor_data_names']]
        entries[name] = (keys, metadata[name])
        used.update(keys or [name])
    if used != set(checkpoint.keys()):
        raise ValueError('INT4 checkpoint tensor index does not match its metadata')
    return entries


def load_parameter(name, entries, read, device, dtype):
    keys, metadata = entries[name]
    if keys is None:
        return read(name, device, dtype)
    # The INT4 kernel always takes BF16 scales, including with FP32 activations.
    rebuilt, leftover = unflatten_tensor_state_dict(
        {key: read(key, device, None) for key in keys},
        {'tensor_names': json.dumps([name]), name: metadata})
    if leftover:
        raise ValueError(f'Unexpected INT4 checkpoint tensors: {sorted(leftover)}')
    return rebuilt[name]


class StreamedWeights:
    def __init__(self, path, entries, device, dtype):
        self.path, self.entries = path, entries
        self.device, self.dtype = device, dtype

    def bind(self, bindings):
        with self.path.open('rb', buffering=0) as stream:
            read = tensor_reader(self.path, stream, self.index)
            for name, module, attr, _ in bindings:
                tensor = load_parameter(name, self.entries, read, self.device, self.dtype)
                module._parameters[attr] = torch.nn.Parameter(tensor, requires_grad=False)

    @staticmethod
    def release(bindings):
        for _, module, attr, placeholder in bindings:
            module._parameters[attr] = placeholder

    def hooks(self, layer, bindings):
        layer.register_forward_pre_hook(lambda _layer, _args: self.bind(bindings))
        layer.register_forward_hook(
            lambda _layer, _args, _result: self.release(bindings), always_call=True)

    @contextmanager
    def swapped_out(self, bindings):
        if bindings:
            self.release(bindings)
        torch.cuda.empty_cache()
        try:
            yield
        finally:
            torch.cuda.empty_cache()
            if bindings:
                self.bind(bindings)


def weight_bindings(model, prefix, *, meta=False):
    for name, param in model.named_parameters():
        if not name.startswith(prefix):
            continue
        parent, attr = name.rsplit('.', 1)
        placeholder = param if not meta else torch.nn.Parameter(
            torch.empty(param.shape, device='meta'), requires_grad=False)
        yield name, model.get_submodule(parent), attr, placeholder


def load_weights(model, path, checkpoint, device, dtype, config):
    remaining = model.state_dict()
    entries = tensor_entries(checkpoint)
    streamed = StreamedWeights(path, entries, device, dtype)
    deferred = [f'{BACKBONE}layers.{index}.' for index in range(
        config.get('textLayersOnGpu', 0), len(model.pretrained_text_backbone.backbone.layers))]
    first_dit = len(model.blocks) - config.get('streamDiT', 0)
    if first_dit < config.get('phaseBlocks', 0):
        raise ValueError('Streamed DiT blocks must be disjoint from the codec phase blocks')
    deferred.extend(f'blocks.{index}.' for index in range(first_dit, len(model.blocks)))
    if config.get('streamConditions'):
        deferred.extend(f'speaker_encoder.blocks.{index}.'
                        for index in range(len(model.speaker_encoder.blocks)))
        deferred.append('duration_predictor.')
    with path.open('rb', buffering=0) as stream:
        streamed.index = read_tensor_index(stream)
        read = tensor_reader(path, stream, streamed.index)
        for name in entries:
            if name.startswith(tuple(deferred)):
                remaining.pop(name)
                continue
            value = (checkpoint.get_tensor(name) if name.startswith(EMBEDDING)
                     else load_parameter(name, entries, read, device, dtype))
            set_state_tensor(model, name, value, remaining)
    if remaining:
        raise ValueError(f'Checkpoint state mismatch: missing {list(remaining)[:8]}')
    for prefix in deferred:
        streamed.hooks(model.get_submodule(prefix[:-1]), tuple(weight_bindings(model, prefix)))
    return streamed


def place_backbone(model, device, dtype):
    backbone = model.pretrained_text_backbone.backbone

    def embed(module, input_ids):
        # Gather only the token rows used in this request from the 576 MiB table.
        values = torch.nn.functional.embedding(input_ids.cpu(), module.weight, module.padding_idx)
        values = values.to(device=device, dtype=dtype) * module.embed_scale
        values[input_ids == module.eoi_token_index] = module.eoi_embedding.to(device, dtype)
        return values

    backbone.embed_tokens.forward = MethodType(embed, backbone.embed_tokens)
    # Upstream samplers infer the execution device and dtype from the first parameter.
    model._modules['pretrained_text_backbone'] = model._modules.pop('pretrained_text_backbone')


def tokenizer_for(path, repo, add_bos, revision):
    source, local = upstream._resolve_tokenizer_source(path, repo)
    return upstream.PretrainedTextTokenizer.from_pretrained(
        repo_id=source, add_bos=add_bos, local_files_only=True, revision=None if local else revision)


@contextmanager
def cuda_codec(model, device):
    model.to(device)
    try:
        yield
    finally:
        # Legacy weight_norm caches the computed weight outside state_dict until
        # the next forward. Drop it before evicting the real codec parameters.
        clear_codec_weights(model)
        model.to('cpu')


def clear_codec_weights(model):
    for module in model.modules():
        if 'weight_g' in module._parameters and 'weight_v' in module._parameters:
            module.weight = None


def fold_codec_weight_norm(model, device):
    # Compute the frozen FP32 convolution weight with the same CUDA operation
    # that the legacy pre-hook would run for each encode or decode.
    clear_codec_weights(model)
    for module in model.modules():
        if 'weight_g' in module._parameters and 'weight_v' in module._parameters:
            module.to(device)
            torch.nn.utils.remove_weight_norm(module)
            module.to('cpu')


@contextmanager
def cuda_codec_phase(model, device, method):
    # The DACVAE encoder and decoder use disjoint branches and the shared quantizer.
    path = 'encoder' if method == 'encode_waveform' else 'decoder'
    if not all(hasattr(model, name) for name in (path, 'quantizer')):
        with cuda_codec(model, device):
            yield
        return

    saved = []
    branches = (getattr(model, path), model.quantizer)
    try:
        for branch in branches:
            for module in branch.modules():
                for state in (module._parameters, module._buffers):
                    for name, tensor in state.items():
                        if tensor is None:
                            continue
                        saved.append((state, name, tensor))
                        moved = tensor.to(device)
                        state[name] = (torch.nn.Parameter(moved, requires_grad=False)
                                       if isinstance(tensor, torch.nn.Parameter) else moved)
        yield
    finally:
        for branch in branches:
            clear_codec_weights(branch)
        for state, name, tensor in saved:
            state[name] = tensor


def load_runtime(key, config, *, weight_loader=load_weights, runtime_factory=upstream.InferenceRuntime,
                 clear_phase_cache=True):
    path = Path(key.checkpoint)
    device = torch.device(key.model_device)
    dtype = torch.bfloat16 if key.model_precision == 'bf16' else torch.float32
    codec_dtype = torch.bfloat16 if key.codec_precision == 'bf16' else torch.float32
    checkpoint_context = (nullcontext(MappedSafetensors(path)) if config.get('mmapWeights') else
                          safe_open(str(path), framework='pt', device='cpu'))
    with checkpoint_context as checkpoint:
        metadata = checkpoint.metadata()
        quantization = upstream.parse_quantization_metadata(metadata)
        if not quantization or quantization['quantization_type'] != 'int4_weight_only':
            raise ValueError('The local streaming loader requires the Large INT4 checkpoint')
        raw = upstream._parse_json_mapping(metadata.get(upstream._CONFIG_META_KEY),
                                           field=upstream._CONFIG_META_KEY, path=path, required=True)
        model_config, train = upstream._split_flat_checkpoint_config(path, raw)
        model_config = upstream.merge_dataclass_overrides(
            upstream.ModelConfig(), model_config, section='checkpoint model_config')
        text_config = upstream._parse_json_mapping(metadata.get(upstream._TEXT_ENCODER_CONFIG_META_KEY),
                                                   field=upstream._TEXT_ENCODER_CONFIG_META_KEY, path=path)
        with init_empty_weights(include_buffers=False):
            model = upstream.TextToLatentRFDiT(model_config, pretrained_backbone_config=text_config,
                                               load_pretrained_backbone_weights=False)
        streamed = weight_loader(model, path, checkpoint, device, dtype, config)
    del checkpoint, checkpoint_context
    for layer in model.modules():
        for name, buffer in layer._buffers.items():
            if buffer is not None:
                layer._buffers[name] = buffer.to(device=device, dtype=dtype if buffer.is_floating_point() else None)
    place_backbone(model, device, dtype)
    model.eval()
    text_tokenizer = tokenizer_for(path, model_config.text_tokenizer_repo,
                                   model_config.text_add_bos, model_config.text_encoder_revision)
    caption_tokenizer = None
    if model_config.use_caption_condition:
        caption_tokenizer = tokenizer_for(path, model_config.caption_tokenizer_repo_resolved,
                                          model_config.caption_add_bos_resolved, model_config.text_encoder_revision)
    stream_codec = config.get('streamCodec', False)
    codec = upstream.DACVAECodec.load(
        repo_id=key.codec_repo, device='cpu' if stream_codec else key.codec_device, dtype=codec_dtype,
        deterministic_encode=key.codec_deterministic_encode, deterministic_decode=key.codec_deterministic_decode)
    if stream_codec:
        codec.device = torch.device(key.codec_device)
        if key.codec_deterministic_decode:
            codec._configure_deterministic_decode(codec.model, codec.device)
        if config.get('codecPhaseWeights'):
            fold_codec_weight_norm(codec.model, codec.device)
    if model_config.latent_dim != codec.latent_dim:
        raise ValueError(f'Codec latent dimension mismatch: {codec.latent_dim}')
    defaults = train or {}
    text_limit = defaults.get('max_text_len') or 256
    runtime = runtime_factory(
        key=key, model_cfg=model_config, train_cfg=train, model=model, tokenizer=text_tokenizer,
        caption_tokenizer=caption_tokenizer, codec=codec, default_text_max_len=text_limit,
        default_caption_max_len=defaults.get('max_caption_len') or text_limit,
        default_max_ref_seconds=upstream._default_max_ref_seconds(train))
    watermark_modules = ()
    if stream_codec and runtime.watermarker.ready:
        backend = runtime.watermarker.model
        watermark_modules = (backend.enc_c, backend.dec_c, *backend.dec_m, backend.stft)
        for module in watermark_modules:
            module.to('cpu')
    phase_blocks = config.get('phaseBlocks', 0)
    if phase_blocks or stream_codec or config.get('clearStages'):
        bindings = tuple(binding for index in range(phase_blocks)
                         for binding in weight_bindings(model, f'blocks.{index}.', meta=True))
        for owner, method in ((codec, 'encode_waveform'), (codec, 'decode_latent'),
                              (runtime.watermarker, 'encode_one')):
            operation = getattr(owner, method)

            def with_memory(*args, call=operation, needs_codec=owner is codec, phase_method=method, **kwargs):
                phase = streamed.swapped_out(bindings) if bindings or clear_phase_cache else nullcontext()
                with phase:
                    if stream_codec and needs_codec:
                        on_device = (cuda_codec_phase(codec.model, codec.device, phase_method)
                                     if config.get('codecPhaseWeights') else cuda_codec(codec.model, codec.device))
                        with on_device:
                            return call(*args, **kwargs)
                    for module in watermark_modules:
                        module.to(device)
                    try:
                        return call(*args, **kwargs)
                    finally:
                        for module in watermark_modules:
                            module.to('cpu')

            setattr(owner, method, with_memory)
        duration = model.predict_duration_log_frames

        def clear_after_duration(*args, **kwargs):
            result = duration(*args, **kwargs)
            torch.cuda.empty_cache()
            return result

        if clear_phase_cache:
            model.predict_duration_log_frames = clear_after_duration
    return runtime
