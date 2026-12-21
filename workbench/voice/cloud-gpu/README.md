# 云端 Irodori 配音

在 `workbench/`运行以下命令。总控使用 本地 Irodori 环境的 Python，Colab、Kaggle 各自在独立账号环境执行。路由、示例配额、dry-run 和 worker 自检适合在本机渲染期间运行。

## 预算与分片

| 账号 | Kaggle 单账号每 7 日 | Kaggle 安全余量 | Kaggle 可计划 | Colab 每 24 小时 | Colab 限流冷却 |
| --- | ---: | ---: | ---: | ---: | ---: |
| g1 | 30 h | 3 h | 27 h | 180 min | 12 h |
| g2 | 30 h | 3 h | 27 h | 180 min | 12 h |
| g3 | 30 h | 3 h | 27 h | 180 min | 12 h |
| 合计 | 90 h | 9 h | 81 h | 540 min | 按账号 |

以上是本地滚动账本的默认预算。Kaggle 实际可用量以各账号页面为准，Colab 免费 T4 取决于平台当时的分配。Kaggle Key 就绪表示独立凭据文件已放置，Colab OAuth 就绪表示专用凭据槽位已写入。`quota` 还显示已构建的底座和固定分包的本地回执进度，例如 `Packs: p1,p2 (2/6)`。

最多 35 个候选录音时，自动计划推荐本机。大任务优先采用可用余量最大的 Kaggle 账号，其次是 Colab。预估单卡超过 45 分钟或显式提供 `--parallel 2` 时，按角色分配到多个账号。同角色跨句保持同一账号。单个 Kaggle 分片检测到两卡时，默认让每张卡负责其角色子集。只有一个角色且至少 10 句的分片按句分两卡。计划中的墙钟是估算，基线速率为本机 16.5 秒、Colab 5.8 秒、Kaggle 双卡折算 3.1 秒每次推理，长句拆成多次推理。成功作业的用时进入账本，供后续校准。

## 一次性初始化

Windows 默认在 `tools/colab-cli/.venv/Scripts` 查找平台 CLI，也可用环境变量 `KAIBUN_CLI_HOME` 指定。示例限额仅用于规划，以平台规则和各自可用额度为准。

1. 将 `voice/cloud-gpu/accounts.example.json` 复制为 `work/cloud-tts/accounts.local.json`。保持 `g1`、`g2`、`g3` 及独立目录，按需关闭未用平台。敏感凭据只在对应平台、系统凭据管理器和下面的独立 Kaggle 目录中配置。
2. 分别登录对应的 Kaggle 账号，按账号界面的提示完成手机号验证，确认每个账号可在 Notebook 中选 GPU 并启用 Internet。下载各自支持 `kaggle.json` 的 legacy API 凭据并分别放入以下目录。`username` 留空时由独立 Kaggle CLI 解析。新分包使用固定的 Dataset slug。
3. 在宿主机逐个执行 Colab 授权。命令等待期间，打开对应 `work/cloud-tts/AUTH_NEEDED_gN.txt` 的 Google 链接，在浏览器确认账号并授权。回调完成后写入 Windows Credential Manager 对应的 `oauth_token_gN`。首次挂载 Drive 若提示补授权，按 `DRIVE_AUTH_NEEDED_gN.txt` 打开链接，完成后在同目录创建 `DRIVE_AUTH_NEEDED_gN.ready`，命令会继续挂载。

| 账号 | Kaggle 凭据位置 | Colab 会话文件 |
| --- | --- | --- |
| g1 | `work/cloud-tts/kaggle/g1/kaggle.json` | `work/cloud-tts/colab/g1/sessions.json` |
| g2 | `work/cloud-tts/kaggle/g2/kaggle.json` | `work/cloud-tts/colab/g2/sessions.json` |
| g3 | `work/cloud-tts/kaggle/g3/kaggle.json` | `work/cloud-tts/colab/g3/sessions.json` |

```powershell
$ttsPython = 'tools/irodori-server/.venv/Scripts/python.exe'
& $ttsPython -B voice/cloud-gpu/cloud_tts.py auth-colab --account g1
& $ttsPython -B voice/cloud-gpu/cloud_tts.py auth-colab --account g2
& $ttsPython -B voice/cloud-gpu/cloud_tts.py auth-colab --account g3
& $ttsPython -B voice/cloud-gpu/cloud_tts.py quota
```

遇到 Colab 分配拒绝时，总控自动记录冷却。也可执行 `voice/cloud-gpu/cloud_tts.py mark-cooldown --account g1 --backend colab --hours 12`。用 `--hours 0` 解除该标记。

## Kaggle 三步走

1. 用 `build-kaggle-base` 一次建立私有 CPU Kernel。Kaggle 云端直接下载 Irodori v4-Large、DACVAE、ModernBERT 和推理依赖，本机只推送入口脚本。生成底座不计入 GPU 额度。
2. 用 `sync-kaggle-loras --packs all` 一次同步六个私有分包。每包单独发布并记录回执，内容和存储精度一致时直接复用。上传器默认 4 路并发、每块 8 MiB，持续显示吞吐和文件进度。中断后重跑同一命令，已经完成且票据有效的文件可直接复用。
3. 用 `run` 提交新片。分片仅挂载所需 LoRA 包和已有底座，推理依赖从 wheel 仓安装，模型从挂载盘加载。已同步且无新增参考音时，只需推送小型入口。Kaggle 排队、容器启动和模型装载时间以平台实测为准。底座尚未构建或挂载缺失时，worker 使用现有网络加载路径。

```powershell
$projectId = 'morning-letter'
$captionsFile = '../templates/film-kit-starter/captions.example.json'
& $ttsPython -B voice/cloud-gpu/cloud_tts.py build-kaggle-base --account g1
& $ttsPython -B voice/cloud-gpu/cloud_tts.py sync-kaggle-loras --account g1 --packs all
& $ttsPython -B voice/cloud-gpu/cloud_tts.py run --project $projectId --captions $captionsFile --backend kaggle --accounts g1
```

使用 `g2` 或 `g3` 时，各账号分别完成前两步。`--packs p1,p2` 同步指定包。旧用法 `--chars luca,madoka` 会同步角色所属的整包 `p2,p3`。六个包的 Dataset 名为 `sc-irodori-lora-p1` 至 `sc-irodori-lora-p6`。新增角色归到 `p7`，有素材后可用 `--packs p7` 同步。`p1` 包含 `producer-nlow` 的三段参考音。`luca`、`madoka`、`producer-nlow` 同片时挂载 `p1,p2,p3`。

默认 `--lora-dtype int8`，缓存位于 `work/cache/irodori-lora-int8/`。量化权重通常约为 BF16 的一半，包大小取决于角色实际适配器及参考音数量。可用 `--lora-dtype bf16` 保留 BF16 存储，两个本地缓存可并存。用 `--workers 4 --chunk-mb 8` 调整上传并发和分块，分块支持 4–16 MiB。若私有 Dataset 已手动替换或删除，用 `--force` 重新发布。未预同步的任务会先按需同步完整分包。

缓存外参考音较少时随私有脚本内联，超过入口大小限制时发布独立的私有输入 Dataset。Colab 仍按需填充 `MyDrive/kaibun-irodori/lora-bf16/`。以下命令离线生成 CPU 底座 Kernel 和 p1/p2 的私有 Dataset 元数据及体积估算。

```powershell
& $ttsPython -B voice/cloud-gpu/cloud_tts.py --accounts-file voice/cloud-gpu/accounts.example.json build-kaggle-base --account g1 --dry-run
& $ttsPython -B voice/cloud-gpu/cloud_tts.py --accounts-file voice/cloud-gpu/accounts.example.json sync-kaggle-loras --account g1 --packs p1,p2 --dry-run
```

## T4 智能调控、显存/算力压榨与强制运行汇报

- **显存与算力智能压榨策略**：在 Kaggle T4（`14.56 GiB × 2`，`sm_75`）上，`auto` 模式会优先仅将每句执行一次的 `pretrained_text_backbone` 量化为 INT8（省约 3 GiB），把 40 步 DiT 主体完整留在显存中避免反量化开销，并在 DiT 层启用带 NaN 守卫的 FP16 Tensor Core 混合精度（异常自动回退纯 FP32 零失败）；无论 `--takes 1` 还是 `--takes > 1`，自动将**同角色相近长度的不同台词与多候选合并为跨句 batch**（按加载后实测空闲显存自动标定至 2–6 路并行，OOM 先自动减半 batch 再降精度），并缓存同音色参考音 latent 避免重复编码；双卡除均衡初分外还启用**动态工作窃取**，先清完本卡角色队列的 GPU 自动窃取另一卡剩余批次，消除尾段空等。
- **混合任务资源调控原则**：TTS 可与 FFmpeg NVENC 压片同卡并发（独立硬件编码引擎、仅占 ~0.2–0.5 GiB 显存）；Blender Cycles 等重 CUDA 渲染与 TTS 不挤同卡，改为 `GPU0/GPU1` 跨卡硬隔离或同会话双卡接力满载运行。
- **每次运行强制汇报**：轮询阶段每 60 秒输出进度心跳，作业结束后自动输出统一汇报卡，包含：**进度（已完成/总条数、远端墙钟与等效速率）**、**每张 T4 的峰值显存（`GiB / 14.56 GiB` 及占比）与 GPU 算力均/峰利用率**、**本轮消耗与本周 7 日剩余可用小时数**。

## 约 30 分钟长片的配音与 CPU QA

先用脱敏模板演练方案，也可直接使用已完成初始化的账号。模板运行将产物写入 `work/cloud-tts/tmp`。`--work-dir` 可指定离线产物目录，实际运行默认使用 `work/cloud-tts`。计划中的 Kaggle 来源以 `g1` 等账号代号呈现，实际入口元数据使用相应的 Dataset 和 Kernel 所有者。

```powershell
& $ttsPython -B voice/cloud-gpu/cloud_tts.py --accounts-file voice/cloud-gpu/accounts.example.json plan --project $projectId --captions $captionsFile --takes 1
& $ttsPython -B voice/cloud-gpu/cloud_tts.py --accounts-file voice/cloud-gpu/accounts.example.json run --project $projectId --captions $captionsFile --backend kaggle --parallel 2 --dry-run
```

### 本机与云端混合调度

真实运行前确认自己有权将台词、权重与参考音发送到相应平台，并检查私有数据集权限。先用上面的 dry-run 验证分片，再按需运行。混合模式在本机正序合成，云端排队成功后从末句向前处理。重叠结果保留为额外候选。

```powershell
& $ttsPython -B voice/cloud-gpu/cloud_tts.py run --project $projectId --captions $captionsFile --backend mix --accounts g1 --queue-timeout 40m
```

普通合成的 WAV 在 `work/audio/`，结果表在 `work/fish-v10/<pid>-lora.json`。检查每条的 audit，未审条目须补听。尚未建立工程时，可用 `--script inputs/lines.json` 读取对象数组，每行含 id、speaker、text 和可选 voice。字幕中的独立沉默行不送入模型。

## 恢复与单独回写

- 同一作业需要继续时，以原有项目、输入、takes、量化参数重跑 `run`，附上 `--job-id <作业 ID>`。已下载且校验通过的分片可直接复用。Colab 的断点保存在同一账号 Drive。Kaggle 可挂载上一轮已发布的部分结果来续跑。若平台强制终止并未保存输出，该轮未下载的 WAV 需要重录。
- 离线回写使用 `voice/cloud-gpu/cloud_tts.py import --job-dir work/cloud-tts/jobs/<作业 ID> --project <pid>`。也可指定某个分片目录。显式 `--allow-partial` 可导入已校验的部分候选，`--force` 才允许替换已通过 QA 的条目。
- `--quant auto` 默认按显存预算选择底座运行精度。T4/P100 使用 FP16 计算，具备原生 BF16 支持的卡使用 BF16。若 CUDA 内存不足，worker 可切换到 INT8 权重与 CPU DACVAE 后重试当前 take。`--quant none` 强制全精度权重路径，`--quant int8` 可直接选择 INT8。`sync-kaggle-loras --lora-dtype` 只控制 LoRA 的上传存储格式。
- Colab 在分片结束或异常时尝试停止专用 VM。若连续三次停止未获确认，应到该账号的 Colab 会话界面核对。Kaggle 帐本在正常下载后采用 worker 时间，失败时使用轮询观察值。两者均用于本地预算统计。
- 本版验收采用 CPU 和 mock。已挂载底座的计划使用 30 秒启动估算，实际 Kaggle 冷启动、上传吞吐、GPU 显存和听感等待真实短分片测量。

