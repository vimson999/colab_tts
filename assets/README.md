# 私有测试素材

`assets/private/` 存放本次测试的原始音频、SRT、Colab 转写、实际送入模型的参考片段及文字、同稿测试文本和本机素材清单。此目录被 Git 忽略，不随仓库发布。

运行 `uv run tts-colab voices --open` 可生成并打开私有单页音色库，按说话人显示样本数、Qwen 提示数和试听控件。页面文件 `assets/private/voices.html` 也受 Git 忽略。

换 Mac 时，先从私有 Google Drive 恢复 `assets/private/`，再从 GitHub 获取代码与成本汇总。素材清单中的相对路径、SHA-256 和裁剪时间用于确认两台机器使用同一份输入；不要将原始人声、逐字稿或任务包提交到公开仓库。

运行产物保存在受 Git 忽略的 `outbox/` 与 `runs/`。成本汇总保存在可提交的 `ledger/runs/`。
