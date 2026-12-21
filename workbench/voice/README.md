# 配音路线

从 `workbench/` 运行命令。台词按稳定 ID 对齐，先看[逐句示例](../../templates/film-kit-starter/captions.example.json)和[日语语气指南](local/caption-guide.md)。独立 `……` 留空。

| 路线 | 适合 | 入口 |
| --- | --- | --- |
| 本机 Irodori v4-Large + LoRA | 短片、逐句听审或仅可离线处理的材料 | 在独立 Python 环境安装 Irodori-TTS、Irodori-TTS-Server、匹配 CUDA 的 torch、torchao、accelerate、safetensors、SciPy。按[引擎指南](local/engine-guide.md)导入授权包 |
| Kaggle / Colab GPU | 可上传的长片和多候选 | [调度指南](cloud-gpu/README.md)及[配置样例](cloud-gpu/accounts.example.json)。先执行 `python -B voice/cloud-gpu/cloud_tts.py quota`，再用 `plan` 估算 |
| Fish Audio 备用 | 已有可用音色的短句或补录 | 将 [voices.local.example.json](../voices.local.example.json) 复制为 `voices.local.json`，填入授权音色 ID。通过环境变量 `FISH_AUDIO_API_KEY` 提供密钥 |

本机 INT4 检查点放入 `work/models/irodori-v4-large-int4/model.safetensors`。运行 `python -B voice/local/irodori_lora_server.py --port 8088`，在 [config.local.example.json](../config.local.example.json) 的本地副本中配置 `irodori_url` 与 `voice_engine`。用 `/health` 和 `/v1/voices` 核对服务与 ID。自有包、参考音、结果和账号只放在被忽略的本地目录。

云端调度可能上传台词、权重和参考音，使用前需取得对应权限。离线测试使用 `python -B -m unittest discover -s voice/cloud-gpu -p test_cloud_tts.py`，需本机引擎依赖，不消耗平台配额。
