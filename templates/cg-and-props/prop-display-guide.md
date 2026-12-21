# 三种道具镜头

在 1920×1080 下启用 `stage.itemLayoutVersion = 2`。以字幕顶边减 24 像素和 820 中的较小值为安全底边 S。跨句使用一个事件，装配器在拆段后生成 `scene.itemEvents`，统一计时。

| 模式 | 选择与验收 |
| --- | --- |
| focus | 密字、合同、信件。隐藏人物，背景模糊 14 像素并压暗。宽 1120–1420，高 0.74–0.82 S。禁倾斜和抖动，成片正文墨高至少 28 像素 |
| split | 需要单人反应。约 0.35 秒移到 x=0.30，道具中心 x=1320。检查头发与手在内的包围盒，交集须为 0 平方像素。多人时明确主讲人或改 focus |
| cinematic_cg | 证物已经画在剧情 CG 中。code、范围和隐藏人物标记必须一致，禁止额外弹窗 |

以下 JSON 片段可合入 JSON 清单，媒体 URL 指向初始化示例。换为文字图时设置 `kind="text"`、`readChars` 和原图字高 `textPx`，入稳后至少留 max(2.5 秒, 字数/8)。拆成特写比缩小字号更易读。

```json
{
  "settings": {"stage":{"itemLayoutVersion":2}},
  "cgUrls":{"dawn":"/media/library/shared/starter/hero-sky.jpg"},
  "cg":[{"code":"dawn","start":"s02-l011","end":"s02-l012"}],
  "items":[
    {"id":"letter","fromLine":"s01-l003","toLine":"s01-l004","mode":"focus","url":"/media/library/shared/starter/empty-feather.png","hideCast":true,"tilt":false,"maxW":1320,"heightFrac":0.78},
    {"id":"stamp","fromLine":"s01-l005","toLine":"s01-l005","mode":"split","speaker":"fuyuko","url":"/media/library/shared/starter/emblem-wing.png","cx":1320,"castX":0.30,"maxW":880,"heightFrac":0.74},
    {"id":"window","fromLine":"s02-l011","toLine":"s02-l012","mode":"cinematic_cg","cgCode":"dawn"}
  ]
}
```

逐帧看入场、稳定、跨句和退场。ITEM_SOURCE 查文件与版本，ITEM_CAST 查站位，ITEM_SAFE 和 ITEM_OVERLAP 查字幕、人物、地点卡与曲名条，ITEM_READ 查字高和时间，ITEM_CONFLICT 查重叠事件。修改后重新装配。
