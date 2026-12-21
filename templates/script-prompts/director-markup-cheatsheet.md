# 导演速查

## 轻标记台本

```text
# 门口
== 走廊 | 卡=十分钟后/门口 | 转场=滑入
冬优子（营业·笑）：お疲れ様です！ || 辛苦了！
@停乐 6
制作人（惊）：…… || ……
@音效 door
冬优子（本音·低语）：聞いた？ || 听见了？[镜头:推近]
```

`@停乐` 的单位是秒，和 `@音效` 一样放在目标句前。door 须换成已入库的 ID。表情用笑、惊、怒、羞、悲，语气用认真、紧张、低语，双面用营业或本音。镜头可写 `[镜头:推进]`，取景可写 `[景别:waist]`。导入后核对导演表。

## film_kit 清单

轻标记解析器和清单装配器分开使用。清单只从台本抽取双语行、括号提示和场号，把上述指令落实到清单字段。镜头由 frames、出场人数和 shotPolicy 决定。以下放在对应 `[[scenes]]` 下，锚点和音效按本片替换。

```toml
frames = [{through=2, roles=["fuyuko","producer"]}, {through=3, roles=["fuyuko"]}]
musicCues = [{lineId="s01-l002", musicMuted=true, fadeOut=0.08}]
soundCues = [{lineId="s01-l003", soundId="door", offset=-0.2, maxSeconds=1.0}]
overrides = [{id="s01-l003", emotion="thinking", stageTint="#cccfe8", fx={type="time_leap", dur=4.2, holdPerformance=true}}]
```

世界线干扰用 `reading_steiner`，跳跃用 `time_leap`，辉光管数字用 `nixie_meter`。大特效独占 4.2–5 秒，装配器设置负偏移和停顿，音效对齐 `-dur`。同句只放一个暂停事件，场首预留总长不超过 5 秒。电影转场可选 `transition = {type="warm_fade", duration=1.45}` 或 `light_leak_fade`。室内关闭雨雪。

道具在顶层 `[[items]]` 配置。长文特写用 focus，人物反应用 split，画内证物用 cinematic_cg。见[可复制字段](../cg-and-props/prop-display-guide.md)。
