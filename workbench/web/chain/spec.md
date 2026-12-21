# CHAIN 手机界面视觉规范

渲染实现见 `chain-phone.js`，配套[手机分镜](../../../templates/phone-chat/README.md)提供完整场景。
渲染管线从 canvas 抓帧，所以**一切都画在 Canvas2D 上**，不用 DOM 叠层。坐标全部按 1920×1080。

## 1. 原则

- **还原游戏 CHAIN 的外观**：青色顶栏、白色机身、圆形头像、白底深灰描边的收信气泡、青色的发信气泡、底部圆角输入框。
- **游戏的 CHAIN 没有「既読」、没有状态栏**。聊天页不画既読和状态栏；锁屏、通话记录这些游戏里没有的画面，按同一套色板自行设计，并在锁屏上画时间。
- **不画官方 logo**（联系人列表背景里的 283 天鹅标不复刻，用空白或点阵底纹）。文字全部由程序绘制，不用生图出字。
- 头像：有授权头像的用 `/media/characters/avatars/<id>.jpg`；制作人、社长、母亲、编辑等没有头像的人，用灰紫色剪影（照游戏 ADV 日志里「凛世の姉」的做法）。

## 1.5 显示语言（用户 2026-11-21 定：手机显示中文）

默认 `lang: "zh"`：界面文字用中文（偶像/组合/其他、通话记录、无应答/已取消、来电中…、拒绝/接听），消息和名字取 `textZh / nameZh / fromZh / threadZh / previewZh / statusZh`，字体换成微软雅黑。`lang: "ja"` 回到日文界面。台本「📱 手机画面数据」表里的中文列就是这些 Zh 字段的来源；角色名用中文译名（制作人、阳希、羽那、妈妈），会话名「コメティック」显示为 CoMETIK。

## 2. 色板与字体（`CHAIN` 常量）

| token | 值 | 用途 |
|---|---|---|
| cyan | `#74d2e5` | 顶栏、App 图标 |
| cyanSent | `#80d6e9` | 发信气泡（手机主人发出） |
| cyanDeep | `#3fb6cf` | 光标、选中下划线、强调 |
| cream | `#fff6d6` | 浅色主题聊天底 |
| 深色壁纸 | `#2a2f37` | 深色聊天底（冷灰夜间） |
| ink / inkSoft | `#3b3b3b` / `#6b6b6b` | 正文 / 次要文字 |
| bubbleLine | `#5c5c5c` | 收信气泡描边 2.5px |
| 未读红点 | `#ff4b4b` | 锁屏通知、列表角标 |
| 字体 | `"Yu Gothic UI","Yu Gothic","Meiryo",sans-serif` | 与 stage.js 字幕一致 |

字号：顶栏标题 700 42px；正文 500 34px、行高 48；发信人名 500 27px；锁屏时间 300 168px、日期 600 30px；通知卡发信人 700 34px、预览 500 31px。

## 3. 几何

- 机身：中心 x=960，顶 y=34，宽 1120，高 1240（下沿出画），圆角 104；白色机身 `#f7f7f8` + 4px `#4b4b4f` 描边 + 阴影（blur 40, y 12）；左侧两颗侧键。屏幕内缩 30px，圆角 74。
- 顶栏高 128；输入栏高 132（白底、上沿 2px 淡线，圆角药丸 `#efefef` 描边 `#d6d6d6`，右侧铅笔图标）。
- 气泡：内边距 26×17，最大文字宽 560，圆角 30，尾巴 13px 贴在气泡上沿下 22px 处朝头像侧。同一人连续发言只在第一条显示头像和名字，同人间距 16，换人间距 34。头像直径 108，距屏幕左缘 30。
- 背景：场景图模糊（浅色 14px / 深色 16px）+ 遮罩（浅 `rgba(255,255,255,.06)` / 深 `rgba(8,10,16,.42)`）。

## 4. 动效

| 动作 | 时长 | 缓动 |
|---|---|---|
| 手机入场（从下方滑上 760px，同时背景渐模糊） | 0.45s | easeOutCubic |
| 新消息顶入（透明度 0→1、上移 16px、缩放 0.94→1） | 0.24s | 透明/位移 easeOutCubic，缩放 easeOutBack(1.4) |
| 列表上推到最新消息 | 0.32s | easeOutCubic |
| 锁屏通知落下（-30px→0、淡入） | 0.35s | easeOutCubic |
| 输入框光标闪烁 | 0.53s 一次 | 硬切 |

## 5. 数据（与工程 `phone` 字段一致）

```json
{"mode":"chat|lockscreen|list|call-log|incoming-call","owner":"luca","thread":"コメティック","theme":"dark|light",
 "background":"场景图 URL","wallpaper":"可选","avatars":{"haruki":"url","producer":null},
 "statusBar":{"time":"20:03","date":"11月14日 金曜日"},
 "composer":{"cursor":true,"from":8.2,"until":null},
 "messages":[{"from":"producer","name":"プロデューサー","text":"…","appearAt":0.8,"side":"in|out"}],
 "notifications":[{"from":"ママ","text":"…","time":"20:03","appearAt":0.9,"unread":true}],
 "calls":[{"to":"producer","name":"プロデューサー","time":"14:02","status":"応答なし|キャンセル","appearAt":0}],
 "unread":{"コメティック":4}}
```
`from === owner` 的消息画在右侧（发信）。`t` 是该手机画面开始后的秒数。

## 6. 其余画面（2026-11-21 反重力 front 实现，Claude 看图验收）

`list`（CHAIN 列表：标签栏、未读角标，`state.list[] / activeTab / tapAt / tapRow`）、`call-log`（発信履歴：红色「応答なし/キャンセル」逐条顶入、可滚动）、`incoming-call`（来电全屏：`state.caller {id,name,avatar}`，呼吸光环 1.6s）、锁屏多条通知堆叠（3 条起每层缩 0.94）、`frame: "handheld"`（暗房手持特写：离屏绘制后斜切 -6° 贴到中右，冷白外发光；Claude 把缩放调到 0.74，让手机占满画面高度、正文约 25px 可读）。
常量见 `CHAIN.list / callLog / incoming / lock / handheld`。已知限制：`list` 暂不滚动（单屏约 6 行）；handheld 是仿射近似，不是真透视。
