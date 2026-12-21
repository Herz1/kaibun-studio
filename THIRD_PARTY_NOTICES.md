# 第三方代码与来源

## 仓库里包含的

| 内容 | 来源 | 许可 |
| --- | --- | --- |
| `workbench/web/engine/` 的三个模块 | 改自 [Sallyn0225/eidolon-sc](https://github.com/Sallyn0225/eidolon-sc)（ZHOU QIAOFEI 及贡献者）。2026-11 由 TypeScript 改写为浏览器 JavaScript 模块，接入本项目时间轴 | AGPL-3.0-or-later，全文见 `workbench/web/engine/LICENSE.txt` |
| `docs/fonts/kb-serif.woff` | Noto Serif SC 900 字重的子集，只含界面标题和角色名用到的字 | SIL Open Font License 1.1，见 `docs/fonts/OFL-NotoSerifSC.txt` |
| `workbench/kbs/lore/data/` | 整理自公开资料的角色简介、关系和称呼，条目内保留出处链接 | 角色与名称归各自权利人 |
| `images/` 里的 README 截图 | 本项目界面的实拍，画面中的角色立绘和背景来自《偶像大师 闪耀色彩》 | 游戏画面版权归万代南梦宫娱乐，仅作功能展示，不在 AGPL 许可范围内 |

本地工作台可以对接的外部工具和素材，见 [`workbench/THIRD_PARTY_NOTICES.md`](workbench/THIRD_PARTY_NOTICES.md)。仓库里没有它们的副本。

## 参考

- 台本写作和节奏目标参考了 Narcissuu 在 B 站公开作品的统计数字，不包含其视频、音频、台本或音色。
- 同类开源项目：[Kaibun-SC](https://github.com/qwq13243/Kaibun-SC)（AGPL-3.0），适合想用模型从零生成剧本并播放的人。本仓库没有使用它的代码。
- 社区页游剧情播放器与素材索引参考（仅作本地自备素材与预览器指路，仓库不含其源码或数据）：
  - [ShinyColorsDB/ShinyColorsDB-EventViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-EventViewer) / [ShinyColorsDB-SpineViewer](https://github.com/ShinyColorsDB/ShinyColorsDB-SpineViewer)
  - [AsaHikari/ShinyScenarioViewer](https://github.com/AsaHikari/ShinyScenarioViewer)（AGPL-3.0）
  - [765pro72/shiny-stories-player](https://github.com/765pro72/shiny-stories-player)
  - [biuuu/ShinyColors](https://github.com/biuuu/ShinyColors)

## 原创图像、预设与配音代码

仓库根目录的 `assets/silhouettes/` 含三张 AI 原创剪影。`workbench/web/assets/ui/` 含 AI 原创天空、空排练室、羽毛、棱镜纹理及羽翼图标，经裁切、缩放和压缩。两组图均未提取游戏图像。动作预设和节奏参数仅含名称、数值和说明。以上内容中项目有权许可的部分沿用 AGPL-3.0-or-later。

许可不涵盖角色、商标、展示截图里的第三方画面或用户另行接入的素材。配音目录提供调度与适配代码，未附模型、LoRA、原声、参考录音或可用凭据。自行确认声音授权、模型许可和云端处理权限。
