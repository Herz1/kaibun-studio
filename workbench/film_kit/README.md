# film_kit 离线装配

在 `workbench/` 运行。使用 Python 3.10 时需要 tomli。装配过程只读取已有录音，不调用合成服务。完整文件见[起步包](../../templates/film-kit-starter/README.md)。

```powershell
python -B gws.py assets init
python -B -m film_kit build ../templates/film-kit-starter/film.toml --dry-run --storyboard
python -B -m unittest film_kit.test_film_kit
```

## 输入与顺序

- `script.format` 支持 `kbs`、`numbered`、`rows`、`revision`。编号稿依次写 `* **001**`、`**制作人（认真）**：はい。` 和 `> 好。`。rows 接受带 id、speaker、num、jp、zh 的数组，可用 branch 筛选。清单相对路径从清单目录解析。
- `audio.sources` 按序读取按句索引的 JSON，后表覆盖前表，`override=true` 按字段合并。`audio.files` 可直接按句指定 `work/audio/` 内文件名。`audit.wordTimes` 可选。`segments.json` 示例为 `{"s01-l001":[{"segId":"part1","text":"はい。"},{"segId":"part2","text":"今行く。"}]}`，录音表按 part1、part2 提供文件。
- 默认 split 在语义断点创建独立的 `-a`、`-b` 台词。中文标点无法对齐时检查报告 manual，用 `zhAnchors` 指定第二段唯一开头。接缝计入前段 postGap。`--mode join` 仅用于兼容旧工程。
- 每场 range 含两端，frames.through 控制阵容截止句。overrides 可用 outfits 或 spriteByRole 替换单句人物。先排换气、拆段和镜头，再用 bind_items 将逻辑道具锚点映射到物理句。`edSequence` 支持对象或外部 JSON 路径，自动追加无对白片尾。`ed` 字段只存外部片尾备注。
- 检查 core、舞台状态、道具与换气。分镜估时只用于新台本且须指定 `--dry-run`，不能代替实录检查。实际试装去掉 `--storyboard`。正式构建再去掉 `--dry-run`，报告写入 `work/film_kit/`。

## 保护与回归

`--out-id` 另存，`--replace` 仅替换具有匹配生成标记的工程。`--regress` 在 `work/film_kit/regress/` 隔离重建历史版本，非修订稿需提供 revisionOf。用 `python -B film_kit/compare.py new.json old.json` 比对场序和字段，忽略音量包络、试听缓存与生成时间。任何手工改动都要重新跑门禁。
