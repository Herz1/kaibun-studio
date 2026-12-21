# 还没寄出的早安

12 句、两场对白、双卡片头和 18 秒片尾。在 `workbench/` 的 Python 环境中安装 `requirements.txt`，准备支持 ESM 的 Node.js。以下命令在独立的本地素材库运行。

```powershell
python -B gws.py assets init
python -B gws.py score --script ../templates/film-kit-starter/script.kbs.txt
python -B -m film_kit build ../templates/film-kit-starter/film.toml --dry-run --storyboard
```

`--storyboard` 使用估时检查布局和锚点，报告标为 `estimated`，不会生成语音或保存工程。羽毛、徽章和天空分别占位信封、邮票和窗外 CG。衣装号展示格式，实际出片需绑定有权使用的模型或静态图。

## 新建与录音

```powershell
Copy-Item -Recurse ../templates/film-kit-starter work/my-film
```

1. 改 `film.toml` 的 id、片名和角色。台本用 `== ` 换场，句号编号跨场递增，如第二场第 1 句是 `s02-l009`。清单读取对白和括号提示。台本里的停乐、换场卡和道具注释供轻标记导入或导演参考，装配时以清单的 `musicCues`、`chapterCard` 和 `items` 为准。
2. 依照 `captions.example.json` 为 11 条有声台词准备获授权的 WAV，写入 `work/audio/`。将形如 `{"s01-l001":{"file":"hello.wav"}}` 的全量表存到 `work/my-film/takes.json`。第四句沉默，不配音。开启顶层 `audio = { sources = [{path = "takes.json"}] }`。有长句才加 `segments`，见[装配器说明](../../workbench/film_kit/README.md)。
3. 替换 `backgrounds`、`cgUrls` 与道具 URL。使用本机音乐时取消 `bgmId` 注释并换成已入库的 ID。片尾 JSON 是完整 `edSequence` 对象，镜头连续覆盖全长，修改时同步调整歌词和 Staff 区间。
4. 确认工程 ID 可用，再运行下列命令。第一次试装会读取真实音频，检查失败应先修复输入。

```powershell
python -B -m film_kit build work/my-film/film.toml --dry-run
python -B -m film_kit build work/my-film/film.toml --out-id my-film
python -B gws.py precheck my-film
```

检查 `projects/my-film.json` 与 `work/film_kit/my-film.report.json`。正式渲染前核实音色、实际立绘、音乐授权及逐帧遮挡，参考[工作流](../../workflow/README.md)。
