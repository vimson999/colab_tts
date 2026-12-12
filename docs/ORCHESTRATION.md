# 从实验中心发布到 colab-qwen-tts

本仓库 `tts_colab` 负责模型选型、参考音频处理、同稿测试、试听验收、错误归因和每次 Colab 成本记录。`skills-source/colab-qwen-tts` 是独立的生产 Skill，承载已经验证的 Qwen 生成最佳实践。不要把本仓库当作生产 Skill 的运行时依赖。

## 发布门槛

实验提示文件存在不代表音色可用。只有完成稿件完整性、发音、音色相似度和成本验收的音色，才能进入带版本号的发布包。发布包应包括音色 ID、`ready` 状态、模型仓库和 revision、`qwen-tts` 版本、参考声和逐字稿指纹、提示校验和及验收记录。私有提示和原声存私有存储，不放公开 GitHub。参考声、逐字稿或模型版本变化时重新验收并发布新版本。

已实现 `tts-colab export-release --voices <ids> --release-id <id> --status testing|ready --output <private-dir>`。`ready` 导出要求私有清单中的 `review_status: ready` 和 `reviewed_at`，当前仍没有任何通过完整人工试听而正式发布的音色。测试包可供 Skill 使用 `--allow-testing` 做技术验证，不是生产音色。此前的 [单人](examples/single.json)、[多人](examples/dialogue.json)及[逐段结果](examples/result.json)示例描述的是生产 Skill 的目标契约，**不是当前实验 CLI 的可执行接口**。生产生成命令已在独立 Skill 中实现。

## 职责边界

调用方 LLM 提供每段文本、音色 ID、倍速和顺序，并自行拼接。生产 Skill 校验已发布音色，按需使用 Colab 生成独立音频，检查结果、返回路径和时长，记录成本；不写稿、不决定角色、不添加停顿、不拼接。多人任务可在同一 Colab 会话处理以减少重复加载。若调用方不能访问运行 Skill 的机器，之后再考虑远程适配器。

实验中心继续保留失败运行、未验收音色、原始日志和对比台账。这些不能被生产 Skill 自动读取为可用资产。
