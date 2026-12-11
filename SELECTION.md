# 第一阶段：候选模型选型记录

记录日期：2026-12-11。选型的目标是确定可测试的候选与版本；日常主力要等同稿音频与成本台账完成后决定。

| 候选 | 进入测试的理由 | 初始测试 GPU | 许可证 |
| --- | --- | --- | --- |
| Qwen3-TTS 1.7B Base | 官方提供参考音频克隆接口，中文与多语种能力；首轮使用同一段参考人声 | T4 起测，具体精度与显存以实测为准 | 模型卡标注 Apache 2.0 |
| IndexTTS-2.5 | 官方提供拼音、语速和情绪控制；适合比较中文口播纠错及段落稳定性 | 优先 L4；T4 上 BF16 不可用，不能假设与 L4 同等性能 | bilibili 模型许可，商用须遵守条款 |

固定版本见 `config.example.toml`。Qwen 模型 revision、Index 模型 revision、Index 代码 commit 与 `qwen-tts` 包版本均已记录。模型版本更新时新建一轮测试，不覆盖历史成本记录。

首轮比较使用**相同稿件、相同参考 WAV 与参考文字**。重点记录错读、漏读、跨段听感、人工返工、总耗时及合格音频每分钟 CU。Qwen VoiceDesign 生成声线属于另一个实验，不混入首轮同声线对比。

来源：[Qwen3-TTS 官方仓库](https://github.com/QwenLM/Qwen3-TTS)、[Qwen 模型卡](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base)、[IndexTTS 官方仓库](https://github.com/index-tts/index-tts)、[IndexTTS 模型许可](https://huggingface.co/IndexTeam/IndexTTS-2.5/blob/main/LICENSE)。
