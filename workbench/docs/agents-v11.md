# v11 创作供应商

`outline` 做大纲，`script` 写双语台本，`voicedir` 指导配音，`direct` 做分镜。四个阶段使用同一套角色提示词、输出契约和补丁检查。配音合成仍由作品的 `voiceEngine` 设置决定。

## 选择供应商

- `trio` 是默认配置。大纲、台本和配音指导先用 agy，失败后试 Gemini API。分镜依次尝试 Claude CLI、Anthropic API 和人工会话。只有明确把会话转交 Gemini 时，分镜才会尝试 agy，再试 Gemini API。
- `single:<provider>` 将四个角色交给同一个供应商。规则默认值仍由制作台提供。供应商不可用、预算用完或结果无法通过校验时，作品等待人工会话。各阶段仍分别执行，单模型没有两个模型之间的独立复核。
- 显式映射为四个角色各给一条有序供应商列表，列表首项为首选。整条列表失败后进入人工会话。

在 `studio/kbs-agents.json` 中写 JSON 字符串（如 `"single:gemini-api"`）或角色映射。参考 [显式映射示例](../kbs-agents.example.json)。作品的 `storyboard.json` 中，`agents` 覆盖全局配置。

```powershell
python -B gws.py prod agents
python -B gws.py prod new my-story --idea "一张预约卡" --agents single:gemini-api
python -B gws.py prod agents my-story --set single:claude-cli
python -B gws.py prod agents my-story --set inherit
python -B gws.py prod run my-story --dry-run
```

`prod agents` 列出每个供应商的本地可用性、原因和当前路线。它根据可执行文件和环境变量判断配置，不探测账户、余额或远程服务。换路线或模型会把相关已完成阶段标为 `outdated`。要重跑单场，用 `prod run my-story --scene s01 --stages direct --force`。大纲重跑用整部作品范围，即 `prod run my-story --stages outline --force`。

人工会话沿用 `prod claude-queue my-story` 和 `prod claude-answer my-story <task> answer.json`。队列项的 `stage` 表明它等待哪种 JSON。配音指导沿用 `voice` 契约。默认分镜路线可用 `{"delegate":"gemini"}` 明确转交，单供应商路线等待相应的契约答复。

## 配置各供应商

| 供应商 | 配置 |
| --- | --- |
| `claude-cli` | 先检查 `KAIBUN_CLAUDE_CLI` 或本地配置 `claude_cli` 指定的可执行文件。没有覆盖时，从 `KAIBUN_CLAUDE_DATA` 或本地配置 `claude_data` 指定的目录中选择版本最高的 Claude CLI。未找到时查找 `PATH`。使用 CLI 已登录的会话和 `opus` 模型。 |
| `anthropic-api` | 在启动制作台或 CLI 前设置 `ANTHROPIC_API_KEY`。使用 Messages API 的强制工具调用，模型为 `claude-opus-5-5`。 |
| `agy` | 在 `PATH` 提供 Node.js。在 `KAIBUN_AGY_HOME` 或本地配置 `agy_home` 指定的目录下提供 `agy-run.mjs` 和 `jobs.mjs`，并配置 agy 登录。配音指导批处理用 `create`，其余角色和配音工单用 `write`。 |
| `gemini-api` | 设置 `GEMINI_API_KEY` 或 `GOOGLE_API_KEY`。可用 `GEMINI_MODEL` 覆盖默认 `gemini-2.5-pro`。 |
| `openai-compat` | 设置 `OPENAI_API_KEY` 和 `OPENAI_MODEL`。可用 `OPENAI_BASE_URL` 指定兼容服务的 API 根地址（如 `http://127.0.0.1:8080/v1`）或完整的 Chat Completions 地址。默认根地址为 `https://api.openai.com/v1`。 |

凭据来自进程环境。HTTP 认证通过请求头发送。兼容服务若拒绝结构化响应参数，制作台会把契约和脱敏后的校验错误附到提示词，重试一次，随后仍按原契约验证。OpenAI 和 Gemini 的结构化分镜响应把自由类型的 `value` 编码成 `valueJson`，执行补丁前解码为原值。

## 调用预算

在作品的 `budget.calls` 中按供应商设置最多调用次数，例如 `{"calls":{"agy":12,"claude-cli":8,"openai-compat":10}}`。每次实际尝试均计入，包含校验重试和短暂故障退避。遇到用量限制直接走配置的下一步。短暂故障按 20、60、180 秒退避。

Claude CLI 与 Anthropic API 仍读取旧预算 `budget.claudeCalls` 和旧用量文件。没有单独预算时，两者共享该额度，默认是作品场数加 20。设置 `budget.calls` 下的对应项可为其设独立额度。其他供应商默认无本地调用上限。预算为 0 时跳过该供应商。

`GET /api/v11/production?id=<id>` 的 `agents` 给出每个角色的首选供应商。 `GET /api/v11/agents` 可带作品 ID，返回 `providers`、`agents` 和完整的 `routes`。
