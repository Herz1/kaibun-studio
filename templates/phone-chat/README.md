# 手机聊天分镜

在 `workbench/` 运行 `python -B gws.py assets init`。把[示例场景](phone-scene.example.json)作为一个对象插入工程的 `scenes` 数组，保证场号和行号唯一。独立镜头长 9.5 秒，关闭立绘和重复对白框。清单工程在对应场景设置 phone 字段，再由 frames 控制在场角色。

`owner` 的消息居右，其他消息居左。`appearAt` 从手机出现起算，给入场留 0.45 秒，最后一条稳定后留阅读时间。`lang` 切换 zh 或 ja，中文优先读 textZh、nameZh、threadZh。空头像用剪影，替换时只用获授权的图。`frame` 设为 handheld 可模拟手持特写。

[Canvas 模块](../../workbench/web/chain/chain-phone.js)也可独立绘制，先 `const images = await preloadChain(scene.phone, loadImage)`，再逐帧调用 `drawChainPhone(ctx, scene.phone, elapsedSeconds, images)`。画布按 1920×1080 设计。锁屏、来电和列表见[视觉规范](../../workbench/web/chain/spec.md)。
