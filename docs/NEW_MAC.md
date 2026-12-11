# 在新 Mac 恢复 TTS 项目

仓库保存代码、版本与脱敏成本台账。原始录音、SRT、参考声、Qwen 音色提示、生成结果和完整运行日志在私有 Google Drive 中；`config.toml` 和 OAuth 令牌仅留在每台 Mac。

## 1. 准备宿主机

安装 Python 3.11+、`uv`、`ffmpeg` 与 `colab` CLI，克隆仓库后执行：

```bash
uv sync --extra drive
cp config.example.toml config.toml
colab usage
```

`colab usage` 首次运行时按 CLI 提示完成 Colab 登录。它与下文的 Drive 授权是两套凭据。

## 2. 创建 Google Drive 桌面应用授权

此步只在首次配置 Google Cloud 项目时做一次；每台新 Mac 都要单独在浏览器授权一次。

1. 在 [Google Cloud Console](https://console.cloud.google.com/) 选择或创建项目，并[启用 Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com)。
2. 在 **Google Auth platform** 的 **Branding / Audience / Data Access** 设置应用名、支持邮箱、使用者及 `drive.file` 权限。若使用 External 的 Testing 状态，把自己的 Google 账号加入测试用户。Google 的 Testing 刷新令牌可能 7 天后过期；要每天稳定使用，应按 Google Cloud 页面将适用的应用状态发布或使用其个人模式。
3. 进入 **Google Auth platform → Clients → Create client**，类型选 **Desktop app**，下载 JSON。详细界面步骤见 [Google Drive Python quickstart](https://developers.google.com/workspace/drive/api/quickstart/python)。
4. 将 JSON 放到本机 `~/.config/tts-colab/client_secret.json`，确认 `config.toml` 的 `drive.client_secret` 指向它。不要把 JSON 或授权后生成的 `token.json` 提交 GitHub。

## 3. 授权并恢复素材

```bash
uv run --extra drive tts-colab drive init
```

浏览器打开后，用保存素材的 Google 账号授权。命令打印项目 Drive 文件夹 ID；将它填入本机 `config.toml` 的 `workspace.drive_folder_id`。随后恢复私有素材包：

```bash
uv run --extra drive tts-colab drive pull-assets
```

命令会校验素材包中的 SHA-256。`assets/private/manifest.json` 记录原始音频、SRT、裁剪时间、参考文本与任务 ID；不需要原 Mac 的 Downloads 路径。若本机已有同路径但内容不同的文件，恢复会报错，不会覆盖。

若首次备份中尚无音色提示，可执行 `uv run tts-colab profiles build`，随后 `drive push-assets`。正常换机器时，`pull-assets` 会连同已有提示一起恢复，无需重新构建。

运行 `uv run tts-colab voices --open` 会重建本机单页音色库，直接查看说话人数、参考样本和可复用 Qwen 提示。

## 4. 恢复运行资料并开始新稿

GitHub 的 `ledger/runs/` 提供运行 ID、模型版本、GPU、状态和成本。需要排障时可从 Drive 按运行 ID 取回完整日志，例如：

```bash
uv run --extra drive tts-colab drive get runs/<run_id>/worker.log runs/<run_id>/worker.log
uv run --extra drive tts-colab drive get runs/<run_id>/result.zip runs/<run_id>/result.zip
```

在本机用 `assets/private/references/` 的参考声准备新任务。若已有同参考声、逐字稿和模型版本的 Qwen 音色提示，运行器会直接上传提示文件，不再上传参考 WAV；每次新 Colab 会话仍需加载模型权重。完成新运行后，将新素材包、日志和结果同步到 Drive：

```bash
uv run --extra drive tts-colab drive push-assets
uv run --extra drive tts-colab drive push-run <run_id>
```

目前 Drive OAuth 与跨 Mac 恢复仍需在取得桌面应用 JSON 后做首次真实验证。
