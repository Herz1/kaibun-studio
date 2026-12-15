# 怪文书导演台 v11 · Kaibun Director

把一句灵感做成《偶像大师 闪耀色彩》同人「怪文书」短剧的半自动／全自动制作平台：AI 写大纲和双语台本、指导配音、做分镜，
人在导演台上随时拖看、插嘴修正、听审放行，最后分场渲染成片。

> 下面的命令都在 `workbench/` 目录里运行。仓库里没有任何游戏或社区素材，也没有图片，需要的东西自己准备，见「不在仓库里的东西」。
> 只想写台本、看节奏，用[网页版](https://herz1.github.io/kaibun-studio/)就够了。

English summary: a local, semi/fully automatic production platform for short fan-fiction visual-novel videos. AI agents
write the outline and bilingual script, direct the voice acting and the staging; a human scrubs, interrupts with
natural-language fixes, approves takes, and exports the film. Works with three agents together or with any single
model (Claude, Gemini or an OpenAI-compatible endpoint).

## 它怎么工作

```
一句灵感 / 7 种创作来源（CreativeBrief）
  → 大纲 → 分场台本（人物设定门禁：称呼、时间线、谁知道什么）
  → 语音导演（Fish 情绪标签）→ 分镜导演（动作、表情、镜头、音效、停乐）
  → 规则引擎补齐其余字段 → 逐句配音 + 自检 → 字幕对齐 → 场级混音
  → 放行闸（静默窗口 / 等人听审）→ 分场渲染（NVENC）→ 成片 + 交付报告
```

- **唯一的创作真相是分镜文件** `storyboard.json`（SB 1.0）：五个维度（字幕、风格、动作、表情、语音）每个字段都记着来源和理由，
  人改过的字段自动上锁，AI 写不进去。AI 只能提交补丁，补丁逐条校验：坏的一条被拦下，好的照常生效。
- **只重做受影响的部分**：输入按内容哈希，改一句只重配这一句；提示词或模型更新只把阶段标成「可重跑」，**绝不自动重写你的作品**。
  跑之前可以 `--dry-run` 看计划。
- **插嘴修正**：在导演台对任意一句说「这里语气再柔一点」「慢一点」，路由器派给对应的 AI，半自动模式下先给你看改动再应用。
- **配音自检**：每段多条候选取最好的；仍有哼声或错读的句子进入「待听」，带试听按钮和「采纳 / 重录 / 交编剧改词」，不会卡住整场。
- **导演备注**不打扰你：AI 之间的意见存为备注，只有改剧情走向这类需要你拍板的才会变成工单。

## AI 编制：三方协作或单一模型

| 预设 | 大纲 / 台本 / 语音导演 | 分镜导演 |
| --- | --- | --- |
| `trio`（默认） | Gemini（agy 命令行 → Gemini API） | Claude（命令行 → Anthropic API → 人工会话） |
| `single:claude-cli` / `single:anthropic-api` | Claude | Claude |
| `single:gemini-api` / `single:agy` | Gemini | Gemini |
| `single:openai-compat` | 任意 OpenAI 兼容服务（含本地模型服务） | 同左 |

单一模型模式不会悄悄换到别家；失败就停在人工会话里等你。凭据只从环境变量读，绝不写进文件或日志。
详见 [docs/agents-v11.md](docs/agents-v11.md)。

```powershell
python -B gws.py prod agents                                    # 各供应商是否可用、当前路线
python -B gws.py prod new my-story --idea "一张放错桌子的便签" --cast mano hiori producer --agents single:gemini-api
python -B gws.py prod run my-story --dry-run                     # 先看计划
python -B gws.py prod run my-story
```

## 快速开始

需要 Python 3.10+、Node.js、FFmpeg（`ffprobe` 在 PATH 上）。

```powershell
python -m pip install -r requirements.txt
python -B -m unittest discover -p "test_kbs_*.py"
python -B examples/demo-fake/build.py          # 无模型、无素材的演示作品（静音假配音）
python -B server.py --port 7883
```

打开 <http://127.0.0.1:7883/director.html?id=demo-fake>（没有本地素材时舞台是黑底，见下文）。

- 真实配音：Fish Audio（`s2.1-pro-free`）。密钥放环境变量 `FISH_AUDIO_API_KEY`。音色映射写在 `voices.local.json`（模板见 `voices.local.example.json`），
  一行一个角色：`{"mano": "32 位音色 ID", "producer": "32 位音色 ID"}`。请只用你有权使用的音色。
- 本地素材对接与补全：已有本机素材库可用 `python -B gws.py assets link --from <目录>` 一键软链对接，从零开始可用 `python -B gws.py assets fetch --all-basic` 按需限频拉取，体检用 `python -B gws.py assets status`。完整步骤见 [docs/assets-guide.md](docs/assets-guide.md)。
- 从网页版过来的台本：`python -B gws.py prod import my-story --markup 台本.local.kbs.txt`。
- 台本体检：`python -B nscore.py --script 台本.kbs.txt`。
- 导出成片：另需 Playwright Chromium，在 `config.local.json`（模板见 `config.local.example.json`）里填 `playwright_module`，NVENC 可用的 FFmpeg。
- 本地设置都放在被 git 忽略的 `*.local.json`、`kbs-agents.json` 和环境变量里。

## 其他功能

- **导出前预检、导出后质检**：缺录音、自检未过、衣装缺动作会拦下导出；成片自动查黑屏、静音、冻帧和响度（`media_qa.py`）。
- **录音复用**：克隆或新版本工程里没改过的台词直接沿用已通过的旧录音；工程里设 `voiceReuse: false` 可关。
- **导演台**：撤销 / 重做，按场批量换装，拖动改站位，AI 改稿逐字对比。
- **演出**：听者保持自己的情绪表情（`listenerPersist`）、角色演出预设（`actingPresets`），默认关闭。
- **镜头规划** `shot_planner.py`：说话人始终在画面里，反应和说话人同框。
- **台本体检** `script_workbench.py check <台本>`。
- **人名重音词典** `fish_pronunciation.py`：按拍写高低，固定角色名读法。

## 目录

| 位置 | 内容 |
| --- | --- |
| `kbs/` | v11 平台：分镜模型与补丁（`sb/`）、流水线与放行闸（`pipeline/`）、AI 供应商与提示词（`agents/`）、人物门禁（`lore/`）、创作来源（`creative/`）、规则引擎（`rules/`）、工单路由 |
| `server.py`、`web/director.*` | 本地制作台与导演台界面 |
| `web/stage.js`、`web/render.html`、`render_video.mjs` | 舞台渲染与分场导出 |
| `gws.py prod …` / `gws.py assets …` | 命令行：生产流水线与本地素材对接/体检/拉取（`assets_setup.py`） |
| 根目录其余 `.py` | 被平台调用的配音、字幕、混音、演出模块（从上一代工程沿用） |
| `docs/` | [架构](docs/architecture-v11.md)、[AI 供应商](docs/agents-v11.md)、[素材对接指南](docs/assets-guide.md) |

## 不在仓库里的东西

游戏与社区素材（Spine 立绘、背景、BGM/音效、原声、剧情数据、EventViewer）、参考视频、私人台本、作品与成片、
第三方社区音色的 Fish ID、任何凭据——都只留在本机，不进仓库、不再分发。缺少这些时平台照样能跑演示和测试，时间轴、字幕编辑、工单、配音和混音都正常；只是舞台画面是黑底，左下角显示红色的缺图提示（如「background: 空图片路径」），画面上的字幕也不绘制；要导出成片则必须有背景素材，缺图时渲染门禁会直接拦下导出。
`narcissuu` 演出预设依赖的本机配音模块也不发布，选它配音会报错；其余功能不受影响。
来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。

## 许可

AGPL-3.0-or-later，全文见仓库根目录的 [LICENSE](../LICENSE)。`web/engine/` 改自 eidolon-sc，同为 AGPL-3.0-or-later。
游戏相关的角色与名称归各自权利人。
