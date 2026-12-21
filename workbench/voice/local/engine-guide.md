# Local Irodori INT4 and LoRA engine

The LoRA server runs Irodori v4-Large with INT4 weight-only DiT layers, BF16 model compute, and the FP32 DACVAE on CUDA. It serves the existing OpenAI-style speech endpoint, registered voices, zero-shot reference voices, and registry reloads.

## Loading and switching voices

- The engine binds the DiT weights to CUDA at startup. It gathers the requested rows of the 576 MiB token embedding table from a read-only checkpoint mapping. It binds and releases condition weights by layer. Duration weights are read only for a duration-prediction forward pass, using the active adapter's replacement tensors when present.
- An adapter's first use converts its weights to `work/cache/irodori-lora-bf16/<character>/<adapter-directory>.safetensors`. The converter reads and writes one tensor at a time and publishes the result atomically. The source weight and configuration files' modification times and sizes invalidate the cache. Each cache file also records its source path. The importer owns the original files under `library/irodori-lora/`.
- On a voice switch, the engine uploads the BF16 LoRA factors directly from read-only safetensors views. It holds only the active factors on CUDA and keeps an in-process LRU of adapter metadata. Plan for 324 MiB on disk per tested rank-32 adapter and 145 MiB for the tested rank-16 adapter. A cold switch includes the conversion time. Sort batch work by voice to amortize switches.
- Duration prediction and the sampler share the condition encoding within one request. Each resident INT4 linear binds its existing TorchAO kernel arguments at load and skips the padding copy for aligned inputs. The active LoRA is bound into each affected linear's forward callable. The FP32 codec normalizes each frozen convolution weight once on CUDA and uploads only the encode or decode branch needed for that phase.

## Options and memory budget

The launcher uses the installed server venv and the existing offline Hugging Face and Torch caches. Environment variables are read when the engine is created.

| Variable | Default | Effect |
| --- | --- | --- |
| `IRODORI_RESIDENT_CONDITIONS` | `auto` | With at least 1.2 GiB free CUDA memory after base load, `auto` keeps up to 512 MiB of whole text-backbone layers resident. It streams the speaker encoder, remaining text layers, and duration predictor. It falls back to streaming if CUDA runs out of memory. `0` streams all deferred conditions. `1` keeps all text and speaker layers resident and still streams the duration predictor. |
| `IRODORI_MERGE_LORA` | `0` | `1` folds `scale × B @ A` into eligible BF16 weights once per activation. INT4 projections still run the ranked delta. Switching away restores the base weights. Folding stays opt-in because the benchmark detected duration and audio differences on Madoka and Hana. |
| `IRODORI_ADAPTER_CAPACITY` | `1` | Number of validated adapter metadata entries to retain in process. The disk caches remain reusable after an entry is evicted. |
| `IRODORI_DISABLE_WATERMARK` | `1` | `0` enables the upstream SilentCipher stage. |
| `IRODORI_CHECKPOINT` | Local v4-Large INT4 checkpoint | Server checkpoint override. `--checkpoint` also accepts a path. |
| `IRODORI_PORT` | `8088` | Server listen port. `--port` or the launcher's `-Port` specifies another port. |

## Output processing

The public module uses NumPy and SciPy to reduce sibilance, optionally low-pass the result, and set the peak level. Check the output by ear after changing adapters. Processing runs locally and needs no reference pack.

## Importing a LoRA pack

Run the importer from the workbench directory and set the reload URL to the intended Irodori service. This command targets a service on port 8088.

```powershell
tools\irodori-server\.venv\Scripts\python.exe -B voice/local/import_irodori_lora_pack.py 'inputs/voice-packs/voice-pack.zip' --reload-url 'http://127.0.0.1:8088/v1/reload'
```

The importer writes the voice registry and posts to `/v1/reload`. For offline imports and authenticated services, pass `--reload-url=` and send the reload POST separately when the service is ready, with authentication if required. `/v1/voices` lists the registered IDs after reload. The engine builds or refreshes the adapter cache when the new voice first synthesizes.
