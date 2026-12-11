# TTS Colab Workflow

项目目标、三方资源分工和阶段门槛见 [PROJECT.md](PROJECT.md)，候选模型与固定版本见 [SELECTION.md](SELECTION.md)。流程按选型、同稿测试、日常批量使用推进。当前是首版测试工具，尚未在真实 Colab GPU 上验证推理。

## 在每台 Mac 上安装

需要 Python 3.11+、`uv`、本机已认证的 `colab` CLI。代码和配置模板可从 GitHub 克隆；`config.toml`、OAuth 凭据、稿件、参考音频和生成音频不提交仓库。

```bash
uv sync --extra drive
cp config.example.toml config.toml
uv run --extra drive tts-colab --help
```

`config.example.toml` 中锁定了当前候选模型及代码版本。更换版本时更新配置并在成本台账中保留旧运行记录。不同 Mac 使用同一个 Drive 项目文件夹 ID，但各自保存授权令牌。

## Google Drive 初次配置

在自己的 Google Cloud 项目中启用 Drive API，创建“桌面应用”OAuth 客户端，下载 JSON 到 `config.toml` 的 `drive.client_secret` 所指位置。首次执行下列命令会在本机浏览器要求授权：

```bash
uv run --extra drive tts-colab drive init
```

将打印的文件夹 ID 填入 `config.toml` 的 `workspace.drive_folder_id`。另一台 Mac 使用同一个 ID、同一个 OAuth 客户端，并在那台机器单独授权。工具申请 `drive.file` 范围，只管理通过该应用创建或上传的 Drive 文件。传输私有文件示例：

```bash
uv run --extra drive tts-colab drive put ./sample.wav voices/sample.wav
uv run --extra drive tts-colab drive get voices/sample.wav ./sample.wav
```

## 同稿测试

两款模型使用同一个任务包。参考人声必须是 WAV，并提供与参考音频对应的文字；Qwen3-TTS 的克隆接口需要这段文字。

```bash
uv run --extra drive tts-colab prepare --text ./稿件.txt --voice ./参考人声.wav --reference-text '参考音频的逐字文本'
uv run --extra drive tts-colab inspect .cache/jobs/<job_id>.zip
uv run --extra drive tts-colab drive put .cache/jobs/<job_id>.zip jobs/<job_id>/input.zip
uv run --extra drive tts-colab run --job .cache/jobs/<job_id>.zip --model qwen --gpu T4
uv run --extra drive tts-colab run --job .cache/jobs/<job_id>.zip --model index --gpu L4
```

每次 `run` 使用独立 Colab 会话，完成或报错后尝试释放；不会让两款模型共用环境。结果音频在 `outbox/<job_id>/<model>/<run_id>/`，重跑不会覆盖旧结果。原始日志和 CU 余额快照在本机 `runs/<run_id>/`，可提交 GitHub 的成本汇总在 `ledger/runs/<run_id>.json`。运行结束后将私有运行材料保存到 Drive：

```bash
uv run --extra drive tts-colab drive push-run <run_id>
```

`generated_pending_review` 表示机器生成完成，仍需人工试听。`audio_minutes_accepted` 和实际现金支出可在验收及账单核对后填写。失败的运行同样生成台账。只有当其他 Colab 会话没有同时消耗 CU 时，运行前后账户余额差才能较准确地代表本次用量。

若推理中途失败，程序会尝试下载最后一个完整检查点并把已完成片段留在 `runs/<run_id>/result.zip`；台账状态为 `partial`。用同一模型版本和原任务包续跑：

```bash
uv run --extra drive tts-colab run --job .cache/jobs/<job_id>.zip --model qwen --resume-from runs/<上次run_id>/result.zip
```

在另一台 Mac 上恢复同一任务包：

```bash
uv run --extra drive tts-colab drive get jobs/<job_id>/input.zip .cache/jobs/<job_id>.zip
```

```bash
uv run --extra drive tts-colab review <run_id> --accepted-minutes 3.2
uv run --extra drive tts-colab report
```

确认台账内容后，可将 `ledger/runs/<run_id>.json` 提交到 GitHub。`runs/` 中的原始余额、日志和音频结果包受 `.gitignore` 保护，按需用 `drive push-run` 备份到私有 Drive。

## 当前限制

- GPU 分配、两款模型的 Colab 安装与推理、Drive OAuth 均待真实环境验证。模型仓库版本已固定，但实际依赖可能需要根据首轮测试调整。
- 当前 `run` 已支持从单次运行的检查点续跑；每日多稿件合批和跨宿主机自动同步检查点属于后续日常使用阶段，须在同稿测试完成后实现。
- GitHub 仅保存成本汇总。原始账户余额、参考人声、稿件和音频留在私有 Drive。

模型 API 与安装方式依据 [Qwen3-TTS 官方仓库](https://github.com/QwenLM/Qwen3-TTS)及 [IndexTTS 官方仓库](https://github.com/index-tts/index-tts)。Colab 的资源和运行时长会变化，见 [Colab FAQ](https://research.google.com/colaboratory/faq.html)。
