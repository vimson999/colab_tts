# TTS Colab Workflow

项目目标、三方资源分工和阶段门槛见 [PROJECT.md](PROJECT.md)，候选模型与固定版本见 [SELECTION.md](SELECTION.md)。流程按选型、同稿测试、日常批量使用推进。两款模型已通过首轮真实 Colab 推理，音质仍待人工验收。

**换 Mac：**从安装、Drive 桌面应用 OAuth 授权到恢复私有素材，请按 [新 Mac 恢复指南](docs/NEW_MAC.md) 操作。

## 在每台 Mac 上安装

需要 Python 3.11+、`uv`、`ffmpeg`、本机已认证的 `colab` CLI。代码和配置模板可从 GitHub 克隆；`config.toml`、OAuth 凭据、稿件、参考音频和生成音频不提交仓库。

```bash
uv sync --extra drive
cp config.example.toml config.toml
uv run --extra drive tts-colab --help
```

`config.example.toml` 中锁定了当前候选模型及代码版本。更换版本时更新配置并在成本台账中保留旧运行记录。不同 Mac 使用同一个 Drive 项目文件夹 ID，但各自保存授权令牌。

用户提供的原始音频、一份 SRT、参考声转写、实际裁剪的参考声和测试稿已整理在 Git 忽略的 `assets/private/`；清单包含 SHA-256 与裁剪区间。说明见 [私有素材目录](assets/README.md)。

查看音色数量、参考片段与生成样例，可生成本机单页音色库：

```bash
uv run tts-colab voices --open
```

页面按私有素材清单实时统计说话人、参考样本和 Qwen 音色提示；黑猫 1 和黑猫 2 属于同一位说话人。页面生成在受 Git 忽略的 `assets/private/voices.html`，换机器恢复素材后可重新生成。

## Google Drive 初次配置

在自己的 Google Cloud 项目中启用 Drive API，创建“桌面应用”OAuth 客户端，下载 JSON 到 `config.toml` 的 `drive.client_secret` 所指位置。首次执行下列命令会在本机浏览器要求授权：

```bash
uv run --extra drive tts-colab drive init
```

将打印的文件夹 ID 填入 `config.toml` 的 `workspace.drive_folder_id`。另一台 Mac 使用同一个 ID、同一个 OAuth 客户端，并在那台机器单独授权。工具申请 `drive.file` 范围，只管理通过该应用创建或上传的 Drive 文件。传输私有文件示例：

```bash
uv run --extra drive tts-colab drive put ./sample.wav voices/sample.wav
uv run --extra drive tts-colab drive get voices/sample.wav ./sample.wav
uv run --extra drive tts-colab drive push-assets
uv run --extra drive tts-colab drive pull-assets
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

参考文本较长时可写入 UTF-8 文件，并改用 `--reference-text-file ./参考文字.txt`。不要把文件路径传给 `--reference-text`；命令现在会拒绝这种误用。

首次确认参考声后，可在一个 T4 会话中为 `assets/private/manifest.json` 列出的声音构建缺失的 Qwen 音色提示：

```bash
uv run tts-colab profiles build
uv run --extra drive tts-colab drive push-assets
```

音色提示保存在受 Git 忽略的 `assets/private/profiles/qwen/`。后续同参考声、逐字稿和模型版本的任务会自动改用提示文件，不上传原始 WAV；模型版本或参考素材变化时会生成新的提示。`profiles build` 的 Colab 会话也单独记成本台账。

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

- Qwen3-TTS 的 T4 和 IndexTTS-2.5 的 L4 已实际生成 WAV，结果均为 `generated_pending_review`。Colab CLI 0.7.6 在状态查询时偶发连接中断，调度器会重试并为外部命令设置超时。
- Drive OAuth 尚待真实环境验证；创建 Google Cloud 桌面应用 OAuth 客户端后，才能测试私有文件同步和跨 Mac 恢复。
- 当前 `run` 已支持从单次运行的检查点续跑；每日多稿件合批和跨宿主机自动同步检查点属于后续日常使用阶段，须在同稿测试完成后实现。
- GitHub 仅保存成本汇总。原始账户余额、参考人声、稿件和音频留在私有 Drive。

模型 API 与安装方式依据 [Qwen3-TTS 官方仓库](https://github.com/QwenLM/Qwen3-TTS)及 [IndexTTS 官方仓库](https://github.com/index-tts/index-tts)。Colab 的资源和运行时长会变化，见 [Colab FAQ](https://research.google.com/colaboratory/faq.html)。

## 向生产 Skill 交接

本仓库是实验中心；经人工验收后才向独立的 `colab-qwen-tts` Skill 发布音色和固定模型版本。发布包导出已实现；只有私有清单标记人工验收通过的音色才能 `--status ready`。见 [交接设计](docs/ORCHESTRATION.md)。

实验音色导出示例（私有目录，不提交 Git）：

```bash
uv run tts-colab export-release \
  --voices doubao_qingche doubao_liufei \
  --release-id qwen-test-20261212 \
  --status testing \
  --output .cache/releases/qwen-test-20261212
```

`--status ready` 只接受私有清单中已有人工试听验收记录的音色。发布包可复制到独立的 `colab-qwen-tts` Skill 所在机器；Skill 运行时不读取本实验仓库。
