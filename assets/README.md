# 随仓库提供的素材

在 `workbench/` 执行 `python -B gws.py assets init`。已存在的文件保持原样。若已链接外部素材库，请在独立副本中试用，避免向外部库写入。

| 目录 | 内容 | 使用方法 |
| --- | --- | --- |
| silhouettes | 制作人、社长、护士三张原创 AI 透明剪影，附像素尺寸和有效边界 | 初始化复制到 `library/silhouettes/` 并从示例生成 `library/silhouettes.json`。在 cast 中使用 `producer`、`president`、`nurse` |
| acting-presets | 五份角色动作、表情名称和编排说明 | 初始化复制到 `library/acting-presets/`。启用演出预设前确认自备模型具有同名动画 |
| presets | 画面、节奏参数和曲目 ID 使用次数 | 工作台直接读取。曲目编号只用于匹配用户本地目录，不附音乐 |

初始化还会将五张 UI 示例图复制到 `library/shared/starter/`，供[剧场模板](../templates/film-kit-starter/README.md)使用。

上述原创图和参数整理中本项目有权许可的部分按 [AGPL-3.0-or-later](../LICENSE) 提供。未包含游戏图层、骨骼、录音或模型。角色与作品名称归相应权利人，外部素材的使用条件见[第三方声明](../THIRD_PARTY_NOTICES.md)。
