# 闪彩怪文书制作台 · Kaibun Studio

写《偶像大师 闪耀色彩》同人「怪文书」短剧与剧场版视频的一站式开源制作台：改台本、做体检、排演出、听节奏、配音装配，一直到 1080p 成片渲染。

### [▶ 打开网页版](https://herz1.github.io/kaibun-studio/) · [🎬 观看 31 秒操作演示](media/demo.mp4) · [📁 制作模板库](templates/README.md) · [🎨 原创素材](assets/README.md) · [🏷 版本历史](https://github.com/Herz1/kaibun-studio/releases)

不用安装、不用登录，网页版里的台本和素材都只留在你自己的浏览器里。

![网页版：左边是台本，右边是预览和导演设置，下面是全片时间轴](images/hero.jpg)

---

## 31 秒实机操作演示

> 点击下方预览图观看仓库自带的 [`media/demo.mp4`](media/demo.mp4)（788 KB，完整演示：初稿 0/4 红笔体检 → 点击「一键修」自动拆短句补沉默 → 自动导演与时间轴试听 → 写稿提示词与导出）。

[![观看 Kaibun Studio 31 秒网页版实机演示视频](images/demo-preview.jpg)](media/demo.mp4)

## 做出来是什么样

同一份示例台本「今晚处理掉冬优子」，在本地工作台里的渲染画面：

![四个画面：事务所、走廊两场、黄昏的天台](images/scenes.jpg)

故事是朝日捡到一张便签，上面写着「冬优子，今晚处理掉」。全文在网页版的「打开」菜单里，也在 [`docs/samples/panel.kbs.txt`](docs/samples/panel.kbs.txt)。

---

## 网页版三步上手

### 1. 体检：哪里念不顺，直接标红

长句、没有沉默、一个人说个没完，是初稿最常见的毛病。制作台量四项指标，把问题写在每一句下面。

![初稿体检：0/4 达标，每一句下面有红笔批注](images/check.jpg)

点「一键修」，长句会在句号处拆开，中日文一起切；该愣住的地方补一拍沉默。不满意可以撤销。剩下的「……」和换人率由你按语感微调。

![一键修之后：句子变短，补上了沉默，2/4 达标](images/fixed.jpg)

### 2. 导演：自动排好，每句都能改

情绪、同框人物、镜头、音效、配乐和停乐会先自动排一遍。放进自己的立绘、背景和配音，就能按真实时长试听。没放素材时只显示人名和字幕。

![导演页：选中一句，改情绪、镜头、音效和停乐](images/direct.jpg)

### 3. 导出：拿去配音和出片

可以导出台本、中文或双语 SRT、配音表、导演表，以及给本地工作台用的台本。网页版不导出视频，成片在本地工作台里渲染。

还没有台本？在「写稿」页填一句梗，复制提示词，贴给任意 AI，再把结果粘回来体检。网页本身不联网，也不要密钥。

---

## 本地工作台、模板库与原创素材

[`workbench/`](workbench/README.md) 是完整的本地剧场版生产线：AI 写大纲和台本、逐句配音与自检、实时舞台导演、清单装配、混音与 1080p 渲染。

![本地工作台的导演台：实时舞台、时间轴、插嘴修改和逐句细调](images/director.jpg)

### 仓库新增与核心能力一览

| 模块 | 位置 | 说明 |
| --- | --- | --- |
| **剧场制作模板库** | [`templates/`](templates/README.md) | 开箱即用的 [`film-kit-starter/`](templates/film-kit-starter/README.md)（带注释 `film.toml`、12 句示范双语台本、日语 Caption 与 `edSequence` 站内片尾模板）、写稿/配音/导演提示词、CG 防畸变与道具三模式规范、手机聊天模板 |
| **原创通用素材** | [`assets/`](assets/README.md) | 原创无版权剪影立绘（制作人/社长/护士）、5 位角色 Spine 动作名预设 JSON、节奏与音乐统计预设，以及 `workbench/web/assets/ui/` 原创晴空棱镜界面图与占位背景 |
| **配音引擎套件** | [`workbench/voice/`](workbench/voice/README.md) | 支持 **本地 Irodori-TTS v4-Large + LoRA**（6 GB 显存可跑，含去齿音/吸气声压制与热切换）、**云端 Kaggle/Colab GPU 分布式调度**，以及 Fish Audio 备用；改一句只重录该句 |
| **升级版舞台与特效引擎** | `workbench/web/` | 道具展示三模式零遮挡（`focus` / `split` / `cinematic_cg`）、严格口型 `strictLipSync`、立绘平滑平移 `autoCastSlide`、跨句 CG 推镜、`cinema_fx` / `heist_fx` / `mirai_fx` / `ruby_fx` 特效与站内 `edSequence` 片尾渲染 |
| **剧场清单装配器** | [`workbench/film_kit/`](workbench/film_kit/README.md) | 通过 `film.toml` 一键完成台本拆段（一段 TTS = 一句一框）、停乐换曲混音、道具门禁与全片工程装配 |
| **制作流程手册 v5.3** | [`workflow/README.md`](workflow/README.md) | 从选题四问、台本体检门槛到音画多模态终审的完整规范 |

### 快速在本地跑通

需要 Python 3.10+、Node.js 20+ 和 FFmpeg。在 `workbench/` 目录执行：

```powershell
# 1. 初始化素材骨架（自动复制仓库自带的原创剪影、演出预设与 UI 占位图）
python -B gws.py assets init --with-templates

# 2. 若本机已有整理好的素材库，一条命令免复制软链对接（或按需拉取基础包）
python -B gws.py assets link --from /path/to/your/studio
# 或从零按需拉取：python -B gws.py assets fetch --all-basic

# 3. 体检台本 / 试跑模板库自带的 12 句起步分镜
python -B gws.py score --script ../templates/film-kit-starter/script.kbs.txt
python -B -m film_kit build ../templates/film-kit-starter/film.toml --dry-run --storyboard

# 4. 导入网页版导出的台本并在导演台预览
python -B gws.py prod import my-story --markup 今晚处理掉冬优子.local.kbs.txt
python -B server.py --port 7883
```

详细素材对接与目录规范见 [`workbench/docs/assets-guide.md`](workbench/docs/assets-guide.md)。

---

## 台本长这样

```text
# 今晚处理掉冬优子
== 桌上的便签 | 背景=事务所·白天 | BGM=日常 | 卡=283 事务所/下午四点
あさひ（困惑）: 愛依ちゃん、これ見てほしいっす。 || 爱依酱，你看这个。
愛依（惊）: ……え、なにこれ。 || ……诶，这啥。[道具:制作人桌上的便签|冬优子/今晚处理掉]
@停乐 2
冬優子（惊）: …… || ……
```

## 在本地打开网页版

```powershell
python -m http.server 8080 -d docs
```

然后访问 <http://localhost:8080>。没有构建步骤，改 `docs/` 里的文件刷新即可。测试：`node --test test/studio.test.mjs`（Node.js 20 以上）。

## 素材、演示视频与版权说明

仓库提供[原创剪影与预设](assets/README.md)、原创 UI 占位图（`workbench/web/assets/ui/`）和[剧场制作模板](templates/README.md)。**不提供任何游戏原始立绘、游戏背景、游戏音乐/音效、原声、参考音频、语音模型权重、音色 ID 或 API 密钥**。请只使用你有权使用的素材。

### 本地自备素材指路（社区 GitHub 页游播放器与公开索引）

如果你希望自行准备 Spine 立绘、游戏背景、BGM/SE、ADV 预览器或原作双语台词，可参考以下社区 GitHub 页游剧情播放器与公开索引项目（具体对接步骤见 [`workbench/docs/assets-guide.md`](workbench/docs/assets-guide.md)）：

| 项目 / 入口 | 用途与说明 |
| --- | --- |
| [ShinyColorsDB/ShinyColorsDB-EventViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-EventViewer) | 页游剧情网页播放器源码（可对接本机审片台「游戏 ADV」预览），同组织另含 [SpineViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-SpineViewer) 与 [DataSite](https://github.com/ShinyColorsDB/ShinyColorsDB-DataSite)（在线索引：<https://viewer.shinycolors.moe/>） |
| [AsaHikari/ShinyScenarioViewer](https://github.com/AsaHikari/ShinyScenarioViewer) | 静态网页版闪耀色彩 ADV 剧情播放器（AGPL-3.0），支持本地剧情 JSON、Spine、背景、前景、BGM、SE 与语音资源组织规范 |
| [765pro72/shiny-stories-player](https://github.com/765pro72/shiny-stories-player) | 《璇玑星曜绎韵录》闪耀色彩离线剧情馆与播放器，提供剧情、双语字幕、Spine 衣装、音乐与语音的本地组织/缓存方式参考 |
| [biuuu/ShinyColors](https://github.com/biuuu/ShinyColors) | 社区汉化与原作日中双语剧情文本库，可供写手查角色称呼与原作口吻 |
| [EsotericSoftware/spine-runtimes](https://github.com/EsotericSoftware/spine-runtimes) | 官方 Spine 3.6 `spine-webgl.js` 运行库源码仓库（需自行确认并遵守 Spine Runtimes License） |
| [ShinyBG](https://scrapbox.io/ShinyBG/) | 社区整理的游戏场景背景图索引 |

`images/` 里的截图与 `media/demo.mp4` 仅用来说明功能。截图中出现的角色立绘和背景来自《偶像大师 闪耀色彩》，版权归万代南梦宫娱乐，不在本仓库的 AGPL 许可范围内，请不要提取或再分发。

## 许可和来源

代码按 [AGPL-3.0-or-later](LICENSE) 发布。立绘渲染部分改自 [eidolon-sc](https://github.com/Sallyn0225/eidolon-sc)，其余来源与同类参考（如 [Kaibun-SC](https://github.com/qwq13243/Kaibun-SC)）见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。节奏指标参考了 B 站 UP 主 Narcissuu 公开作品的实测数字，只有统计结果，不含其素材。

这是非官方的粉丝开源项目，与万代南梦宫娱乐及《偶像大师》系列权利人无关。角色和名称归各自权利人。
