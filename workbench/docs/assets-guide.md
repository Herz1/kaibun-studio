# 本地工作台素材对接与补全指南

本仓库坚持**零游戏原素材、零凭据**原则：不分发任何游戏立绘、背景、BGM/音效、原声、参考音频、音色模型、音色 ID 或 API Key。
所有本地素材与私人路径配置统一放在已被 `.gitignore` 忽略的位置（`workbench/library/`、`workbench/work/`、`config.local.json`、`voices.local.json`），仅在你自己的电脑上生效。

下面的命令均在 `workbench/` 目录下运行。

---

## 一、先体检当前素材状态

```powershell
python -B gws.py assets status
```

需要脚本读取 JSON 结果时加上 `--json`：

```powershell
python -B gws.py assets status --json
```

它会逐项检查：
- `library/` 是否已就绪（或已软链到本机已有素材库）以及背景、Spine 衣装、缩略图、BGM/音效、参考音、剪影、演出预设、原作台词等数量；
- `eidolon_root` 下的 Spine 3.6 WebGL Runtime（`spine-webgl.js`）与角色表（`characters.toml`）；
- `work/vendor/eventviewer/` 游戏 ADV 预览器；
- `config.local.json`、`voices.local.json`、Playwright Chromium 与 FFmpeg。

---

## 二、已有本机素材库：一键软链对接（推荐）

如果你本机已经有一套整理好的本地素材库（例如原工作工程的 `library/`、以及本机 `外部运行库` 和 `EventViewer`），**不需要复制上万个文件**，直接用一条命令建立目录联接（Windows 自动使用免管理员权限的 NTFS Junction；macOS/Linux 使用符号链接）：

```powershell
# 先预览计划，不修改磁盘
python -B gws.py assets link --from ../my-assets --dry-run

# 正式对接素材库，并写入本机 外部运行库 与 Playwright 路径到 config.local.json
python -B gws.py assets link `
  --from ../my-assets `
  --eidolon ../runtime `
  --playwright ../playwright/index.mjs `
  --browser-cache ../playwright-browsers
```

说明：
- `--from` 支持直接传包含 `library` 的目录或直接传 `library/` 目录；
- 若源 `work/vendor/eventviewer/main.html` 存在，会自动联接到 `workbench/work/vendor/eventviewer`（不想联接可加 `--no-eventviewer`）；
- 脚本把整个 `workbench/library` 设为单一联接点，保证 `core.contained()` 路径归属安全检查全部通过；
- 安全保护：若 `workbench/library` 已是非空实体目录，脚本会直接拒绝覆盖，避免误删你的素材；
- `config.local.json` 只写非敏感路径，绝不复制或写入任何 `.env`、API Key 或音色 ID。

### 解除软链

```powershell
python -B gws.py assets unlink
```

仅安全移除软链/目录联接本身，**不会删除源素材目录里的任何文件**。

---

## 三、从零准备：初始化目录并按需拉取

如果本机还没有素材库，初始化会安装三张剪影、五份演出预设和剧场占位图，保留已有文件。`--with-templates` 另建本地配置。若计划链接已有库，请先完成链接，避免先创建非空实体目录。

```powershell
python -B gws.py assets init --with-templates
```

再按需限频拉取外部公开来源的索引与基础素材（单连接 ≥1 秒/次，请遵守各来源条款，产物只留本机、不再分发）：

```powershell
# 先预览会执行哪些拉取步骤
python -B gws.py assets fetch --all-basic --dry-run

# 拉取基础包（36 张常见背景 + 衣装目录索引 + 基础游戏 BGM 001–012 + OpenTracks 免费 BGM 候选索引）
python -B gws.py assets fetch --all-basic
```

也可以单项按需拉取：

```powershell
# 1. 场景背景（ShinyBG，保留来源 URL）
python -B gws.py assets fetch --backgrounds --limit 36

# 2. 衣装目录索引与单套 Spine 衣装（ShinyColorsDB）
python -B gws.py assets fetch --outfits
python -B gws.py assets fetch --outfit stand/1040010010

# 3. 游戏 BGM（按编号，如 001 002）与 OpenTracks 免费商用 BGM 候选索引
python -B gws.py assets fetch --sounds 001 002 003
python -B gws.py assets fetch --opentracks --pages 2

# 4. 社区汉化原作双语台词（biuuu/ShinyColors，供写作参考）
python -B gws.py assets fetch --canon mano --canon-limit 20

# 5. 角色参考语音（单角色，目标 35 秒）
python -B gws.py assets fetch --references mano --seconds 35
```

此外，如果你需要本机渲染真实 Spine 骨骼动画或游戏 ADV 预览：
1. **Spine 3.6 WebGL Runtime**：按 Esoteric Software 的 Spine Runtimes License，从官方仓库 [EsotericSoftware/spine-runtimes](https://github.com/EsotericSoftware/spine-runtimes)（3.6 分支的 `spine-ts/build/spine-webgl.js`）自行准备，放入本机运行库目录并在 `config.local.json` 中设置 `eidolon_root`。
2. **页游剧情播放器 / EventViewer（可选）**：仅限本机自用，可参考以下 GitHub 页游播放器项目获取源码或了解本地资源目录结构：
   - [ShinyColorsDB/ShinyColorsDB-EventViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-EventViewer)（本地审片台「游戏 ADV」预览对应上游，将本机副本放到 `workbench/work/vendor/eventviewer/`，含 `main.html`；同组织还有 [ShinyColorsDB-SpineViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-SpineViewer) 与 [ShinyColorsDB-DataSite](https://github.com/ShinyColorsDB/ShinyColorsDB-DataSite)）
   - [AsaHikari/ShinyScenarioViewer](https://github.com/AsaHikari/ShinyScenarioViewer)（静态网页版闪耀色彩 ADV 剧情播放器，AGPL-3.0，支持本地剧情 JSON、Spine、背景、BGM、SE 与语音资源路径约定）
   - [765pro72/shiny-stories-player](https://github.com/765pro72/shiny-stories-player)（闪耀色彩离线中文剧情馆与播放器，可参考其剧情/双语/Spine/BGM/语音的本地离线组织结构）
   - 另可配合社区双语剧情库 [biuuu/ShinyColors](https://github.com/biuuu/ShinyColors) 与背景索引 [ShinyBG](https://scrapbox.io/ShinyBG/) 按需整理本机素材。
3. **Fish Audio 音色映射（可选）**：在 `workbench/voices.local.json` 中填入你有权使用的 32 位十六进制音色 ID，并通过环境变量 `FISH_AUDIO_API_KEY` 提供密钥；详细模板见 `voices.local.example.json`。
4. **本地 Irodori-TTS（可选）**：自行部署本地 Irodori 服务后，在 `config.local.json` 设置 `irodori_url` 与 `"voice_engine": "irodori"`；引擎与低显存/云端调度脚本见 `workbench/voice/`。

---

## 四、`workbench/library/` 标准目录与索引对照

| 位置 | 用途 | 对应索引文件 |
| --- | --- | --- |
| `library/backgrounds/` | 场景背景图（`.jpg/.png/.webp`） | `library/backgrounds.json` |
| `library/spine/<category>/<id>/` | Spine 3.6 立绘（`data.json` + `data.atlas` + 贴图） | `library/outfits.json`、`wardrobe_names_zh.json` |
| `library/thumbnails/` | 衣装缩略图 | 自动按衣装 ID 匹配 |
| `library/sounds/` | BGM 与音效音频文件 | `library/sounds.json`、`sound_candidates.json`、`audio_levels.json` |
| `library/voices/<charId>/` | 角色参考 WAV 语音 | `library/voice_profiles.json`、`public_voices.json` |
| `library/silhouettes/` | 制作人 / 路人等剪影图 | `library/silhouettes.json` |
| `library/acting-presets/` | 角色分情绪动作与表情预设 JSON | 按 `<charId>.json` 读取 |
| `library/shared/` | 自绘 CG、道具、分享重绘素材（附来源登记） | `library/shared/manifest.json` |
| `library/game-bg/` | 游戏背景对号缓存与映射 | `library/game-bg/map.json` |
| `library/canon/` | 社区汉化原作双语台词缓存 | `library/canon/story-index.json` |

---

## 五、对接后验证

```powershell
# 1. 复核素材体检全部就绪
python -B gws.py assets status

# 2. 启动本地服务并打开导演台 / 制作台查看素材目录
python -B server.py --port 7883
# 浏览器打开 http://127.0.0.1:7883/ 或 http://127.0.0.1:7883/director.html?id=demo-fake

# 3. 确认 git 工作区保持干净（任何素材和 *.local.json 都不会进入版本控制）
git status
```
