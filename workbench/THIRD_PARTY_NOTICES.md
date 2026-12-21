# 第三方代码、素材与来源说明

分两部分：**一、本仓库里实际包含的**第三方代码和数据；**二、只在你本机运行时可选对接的**外部工具与素材——仓库里没有它们的任何副本。

## 一、本仓库包含的内容

### `web/engine/`：立绘渲染引擎（AGPL-3.0-or-later）

- `StandEngine.js`、`standAnimations.js`、`standFrames.js` 转译自
  [Sallyn0225/eidolon-sc](https://github.com/Sallyn0225/eidolon-sc) 的 `frontend/src/` 中同名模块
  （作者 ZHOU QIAOFEI 及 eidolon-sc 贡献者，上游最后核对 2026-11-02）。
- 许可：GNU Affero General Public License v3.0 or later，全文在 `web/engine/LICENSE.txt`。上游
  [LICENSING.md](https://github.com/Sallyn0225/eidolon-sc/blob/main/LICENSING.md) 依 AGPL 第 7 条额外允许与 Spine Runtimes 组合传递。
- 本仓库的修改（2026-11）：从上游的 TypeScript 模块改写为浏览器可直接加载的 JavaScript 模块，接入本平台的舞台时间轴；
  保留了原代码的裁剪、预乘透明度与分轨动画处理。每个文件头标明了来源与修改。
- 因为包含这部分代码，整个仓库按 AGPL-3.0-or-later 发布。

### 人物设定数据 `kbs/lore/data/`

由本项目作者整理自公开资料（角色资料、关系与时间线、称呼索引），各条目在数据内保留出处链接；
详见 `kbs/lore/data/SOURCE.md`。游戏角色与名称归各自权利人。

## 二、只在本机可选对接的外部工具与素材（仓库不含副本）

平台能在没有下面任何一项的情况下运行演示和测试。你在本机接入它们时，各自的许可与使用条款照旧适用，产物同样不要再分发。

| 外部内容 | 用途 | 说明 |
| --- | --- | --- |
| Spine Runtimes（WebGL 3.6） | 立绘骨骼动画 | Esoteric Software 的 Spine Runtimes License；需自行在本机提供 |
| 游戏立绘、背景、BGM、音效、原声、剧情数据 | 舞台画面与参考 | 归游戏权利人；只在本机制作库使用，不上传、不分发 |
| [ShinyColorsDB-EventViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-EventViewer) | 游戏 ADV 风格预览 | 该仓库无许可证文件；只在本机自用 |
| [biuuu/ShinyColors](https://github.com/biuuu/ShinyColors) 社区汉化 | 写作参考的原作双语台词 | 按需下载到本机，保留译者与出处 |
| [ShinyBG](https://scrapbox.io/ShinyBG/)、[ShinyColorsDB](https://shinycolors.moe/) | 背景图、衣装与语音索引 | 下载时逐条保留来源页面 |
| [Fish Audio](https://fish.audio/) `s2.1-pro-free` | 日语配音 | 需要你自己的 API key；所用社区音色的 ID 只写在本机 `voices.local.json` |
| [Irodori-TTS](https://github.com/Aratako/Irodori-TTS) / [Irodori-TTS-Server](https://github.com/Aratako/Irodori-TTS-Server) | 本地配音（可选） | 上游工具，按其许可自行安装 |
| [効果音ラボ](https://soundeffect-lab.info/)、OpenTracks、免费 Galgame 音源 | 音效与配乐 | 按各站条款在本机使用，素材索引里保留出处与署名 |
| [Silero VAD](https://github.com/snakers4/silero-vad)、faster-whisper、CLAP | 配音自检与音乐分析 | 通过 `requirements.txt` 安装的开源模型/库，按各自许可 |
| Claude、Gemini、OpenAI 兼容服务 | 创作 AI | 通过你自己的账号或 API key 调用，见 `docs/agents-v11.md` |

## 原创图像、预设与配音代码

仓库根目录的 `assets/silhouettes/` 含三张 AI 原创剪影。`workbench/web/assets/ui/` 含 AI 原创天空、空排练室、羽毛、棱镜纹理及羽翼图标，经裁切、缩放和压缩。两组图均未提取游戏图像。动作预设和节奏参数仅含名称、数值和说明。以上内容中项目有权许可的部分沿用 AGPL-3.0-or-later。

许可不涵盖角色、商标、展示截图里的第三方画面或用户另行接入的素材。配音目录提供调度与适配代码，未附模型、LoRA、原声、参考录音或可用凭据。自行确认声音授权、模型许可和云端处理权限。
