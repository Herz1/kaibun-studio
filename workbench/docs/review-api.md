# 审片台 HTTP API

在 127.0.0.1 上启动制作台后，使用 /review.html 或下列 HTTP 接口审片。独立版的命令行入口是 python -B gws.py prod --help。

## 旁路文件 `work/review/<project>/`

| 文件 | 内容 |
|---|---|
| `marks.json` | `{"lines": {"<lineId>": {"verdict","note","by","at"}}}` 人或 AI 的逐句结论 |
| `findings.json` | `{"checkedAt","items":[Finding]}` 自动检查与 AI 写入的问题 |
| `log.jsonl` | 每行一条 `{"seq","at","by","action","line","scene","before","after","note"}`；所有改动、标记、选条、渲染都记一条，`seq` 递增 |
| `revisions.json` | `[{"id","at","by","summary","changes","backup"}]` 每次写工程前的快照（指向 `work/history/<project>/…json`），保留最近 20 条 |
| `candidates.json` | `{"<lineId>": [Candidate]}` 重录得到的候选录音 |
| `clips.json` | `{"<sceneId>": {"file","url","fingerprint","seconds","renderedAt"}}` 分场预览片 |

`by` 取值：`human`（页面）、`codex`、`claude`、`gemini`、`check`（自动检查）。
`verdict`：`ok` 通过 · `redo` 重录 · `rewrite` 改词（交回写手/用户） · `hold` 待定 · `null` 清除。

## 数据结构

```jsonc
// Row：一句台词的精简视图（不含 envelope / speechSegments / memoryDelivery 等大字段）
{
  "n": 12,                    // 全片序号，从 1 开始
  "sceneIndex": 2, "sceneId": "branch-mano", "index": 3,   // 场内序号从 0 开始
  "id": "c5ba12bbf0",
  "speaker": "mano", "speakerName": "樱木真乃",
  "text": "日文台词", "translation": "中文字幕",
  "start": 81.42, "end": 87.01,          // core.timeline() 的全片时间（秒）
  "duration": 5.59, "audioDuration": 5.02, "preGap": 0, "postGap": 0.57,
  "voiceStyle": "worried", "emotion": "sad", "motion": "sad2", "face": "face_sad",
  "fishText": "[tearful] 日文规范读音[break][pleading]请求。", "fishFamily": "pleading", "fishTextBy": "codex",
  "eyeDirection": "auto", "actingNotes": "",
  "audio": "/media/audio/…wav",          // 优先 audioPlayback，其次 audio；没有则 null
  "provider": "fish",
  "state": "voiced",                     // voiced | missing | stale(文本改了还没重录) | locked
  "audit": {"passed": true, "issues": [], "moraPerSecond": 5.22, "pauses": [0.46, 0.8],
            "similarity": 0.979, "take": 0, "variant": "break"},   // 没有自检数据时为 null
  "mark": {"verdict": "redo", "note": "句尾有杂音", "by": "human", "at": "2026-11-16T10:02:11"},  // 或 null
  "candidates": 2,                       // 候选录音条数
  "cues": [{"start": 0, "end": 2.31, "text": "所以……求求您，"}],   // 字幕页（相对本句起点，秒）
  "cuesInvalidated": false,              // 改词导致旧 actingCues 作废待确认时为 true；旧工程缺省为 false
  "actingCuesArchived": null             // 作废归档对象 {cues, reason, at, by, textBefore, translationBefore} 或 null
}

// Scene
{"index": 2, "id": "branch-mano", "name": "01 · 樱木真乃 / 独立平行线", "start": 75.1, "end": 161.3,
 "lines": 14, "voiced": 14, "flagged": 3, "background": "/media/library/backgrounds/….jpg",
 "bgm": "/media/library/sounds/….mp3", "cast": ["mano"],
 "clip": {"url": "/media/outputs/scenes/<project>/….mp4", "seconds": 86.2, "stale": false}}   // 或 null

// Finding
{"id": "f-3a9c", "severity": "error|warn|info", "code": "audit-failed", "line": "c5ba12bbf0", "scene": 2,
 "message": "自检未过：vocal-sound", "by": "check", "at": "…"}

// Candidate
{"file": "fish-….wav", "audio": "/media/audio/fish-….wav", "take": 3, "variant": "break", "speed": 0.9,
 "request": "[worried] …", "audit": {…同 Row.audit，另含 transcript…}, "at": "…", "chosen": false}
```

## HTTP 接口（全部只监听 127.0.0.1；POST 一律 `Content-Type: application/json`）

| 方法与路径 | 请求 | 返回 |
|---|---|---|
| GET `/api/review/projects` | — | `[{id,title,updatedAt,kind,scenes,lines,voiced,flagged,marks:{ok,redo,rewrite,hold},seconds,film}]`，`kind: "main" | "test"`；按 updatedAt 倒序；按文件 mtime 缓存摘要 |
| GET `/api/review/table?project=ID` | — | `{project:{id,title,updatedAt,revisionOf,ttsProvider,seconds,film}, speakers:{id:{name,color,avatar}}, scenes:[Scene], lines:[Row], findings:[Finding], stats:{lines,voiced,missing,stale,flagged,marks:{…},medianMoraPerSecond,medianPause}, seq}` |
| GET `/api/review/line?project=ID&line=LID` | — | `{row, request, transcript, candidates:[Candidate], captionCues, direction:{directionReason,memoryDelivery 摘要,stagingNotes}, history:[log 条目]}` |
| GET `/api/review/log?project=ID&since=SEQ` | — | `{seq, items:[log 条目]}`（AI 与页面用它增量同步） |
| POST `/api/review/mark` | `{project,line,verdict,note,by}` | `{row}` |
| POST `/api/review/patch` | `{project,line,fields:{…},by,note}` | `{row,revision}` |
| POST `/api/review/finding` | `{project,line?,scene?,severity,code,message,by}` 或 `{project,remove:"f-…"}` | `{findings}` |
| POST `/api/review/check` | `{project}` | `{findings,stats}`（重跑自动检查） |
| POST `/api/review/redo` | `{project,lines:[LID],takes:2,by}` | `{jobId}`（Fish 新录次 + 自检，写入 candidates） |
| POST `/api/review/choose` | `{project,line,file,by}` | `{jobId}`（采用候选并只重组这一句） |
| POST `/api/review/render` | `{project,scenes:[index]\|null,by}` | `{jobId}`（分场预览片；null = 所有过期或缺失的场） |
| POST `/api/review/export` | `{project,kinds:[…],by}` | `{folder,files:[{name,url,bytes}]}` |
| GET `/api/review/file?project=ID&name=NAME` | — | `outputs/export/<project>/` 下的文件 |
| GET `/api/review/revisions?project=ID` | — | `[{id,at,by,summary,changes}]` |
| GET `/api/review/precheck?project=ID` | — | `{ok,project,blockers:[{code,line,scene,message,…}],warnings:[…]}`（对应后端 `review.export_precheck(project)`；纯只读，注：`server.py` 转发需按主线接入） |
| GET `/api/v11/precheck?id=ID` | — | 与上同结构（`scene` 为 v11 场 ID，另附 `sceneIndex`；对应 `kbs.agents.render.precheck(folder)`） |
| POST `/api/review/rollback` | `{project,revision,by}` | `{project:{…},revision}` |

任务进度沿用现有 `GET /api/job?id=JOB`（`{status:'running'|'completed'|'failed',progress,log[],result,error}`）。

`film`：`{url,name,bytes,seconds,mtime,stale}` 或 `null`。查找顺序：`outputs/<id>.mp4` → `outputs/<id>-v10.mp4` → `videos.json` 里该工程最新一条。`stale` = 成片早于工程 `updatedAt`。

`patch` 白名单：`translation` `text` `preGap` `postGap` `voiceStyle` `emotion` `motion` `face` `eyeDirection` `actingNotes` `hideDialogue` `actingCues` `fishText`。
`export` 的 `kinds`：`table`（lines.csv + lines.md）`review`（review.md）`srt`（zh/ja 两份）`script`（bilingual.md）`chapters`（chapters.txt）`audio`（逐句 wav + audio.csv）`zip`（把导出目录打包）。
