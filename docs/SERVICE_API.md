# TTS 基础服务设计（待实现）

## 当前能力与目标

目前 CLI 支持单参考声、单模型、单份稿件的任务打包和 Colab 推理；音色提示可复用，成本台账可追溯。尚无 HTTP 服务、倍速参数、多人对话编排、任务队列或稳定的对外下载地址。`assets/private/manifest.json` 是私有音色目录，不作为公网数据源。

目标是由一台在线的 Mac 运行轻量网关，Colab 只在有任务时启动 GPU。外部系统只提交音色 ID、文本和倍速，不接触参考音频、逐字稿、模型权重或 Colab 账号。先仅支持 Qwen 和已试听验收的音色；IndexTTS 可后续增加同一接口的适配器。当前音色库里的“提示已保存 / 待验收”不等于可对外使用。

## API v1

- `GET /v1/voices`：返回可调用的音色 ID、名称、模型、状态和支持的倍速范围。默认只列 `ready`；`?include_pending=true` 仅供管理员诊断。
- `POST /v1/jobs`：异步创建任务。请求头 `Authorization: Bearer <token>`、`Idempotency-Key: <unique-key>`；返回 `202` 和 `job_id`。服务拒绝未知、未验收或模型版本不匹配的音色。
- `GET /v1/jobs/{job_id}`：返回 `queued | preparing | running | assembling | ready | failed`、进度、错误码、结果 URL、成本记录 ID。失败和重试不丢账目。
- `GET /v1/jobs/{job_id}/audio`：鉴权下载完成的 WAV 或 MP3；未完成返回 `409`。

单音色请求用 `mode: "single"`、`voice_id`、`text`、`speed`。多人请求用 `mode: "dialogue"` 和有序的 `turns`，每轮含 `voice_id`、`text`、可选 `speed`、`pause_after_ms`。`speed` 默认为 1.0，首版允许 0.75–1.5；表示输出播放时长约为原速的倒数，使用保音调变速，并在成品中记录真实时长。为避免接口歧义，不把 `1.2` 解释为 1.2 倍音高。

对话稿由调用方显式标出每轮说话人。服务不从一段自由文本猜 A/B/C，不克隆新音色，也不把参考音频上传到外部请求。若一轮文本太长，按句切分但保持该轮的音色和顺序。响应包含每轮的时间区间，便于外部系统配字幕。

## 执行边界

1. 网关校验 JSON、鉴权、请求大小、音色状态和幂等键，写入本机私有持久队列，立即返回任务 ID；不让 HTTP 请求等待 Colab 冷启动。
2. 单工作进程按队列处理，首版同一时间只占用一台 Colab GPU。一个多人任务只启动一次 Colab 会话、加载一次 Qwen 模型，上传本任务需要的**已验证**音色提示，各轮按顺序生成。若提示缺失或版本不匹配，任务在本机校验阶段失败，不在调用时临时克隆。
3. 每轮保留原速 WAV；倍速在生成后统一处理。按 `pause_after_ms` 拼接，输出整段 WAV/MP3 和每轮时间轴。生成时长异常、空音频或漏段进入 `failed`/人工复核，不返回 `ready`。
4. 每个 Colab 会话写一条成本记录；任务记录引用运行 ID、CU 观测值与估算值。原稿、音频、详细日志和 token 留私有目录。GitHub 仅保存脱敏台账。
5. 网关只监听 `127.0.0.1` 或受控内网；公网访问需由现有反向代理负责 TLS、鉴权和限流。结果 URL 设置有效期，不能公开列目录。迁移宿主机时由 GitHub 恢复代码、私有 Drive 恢复资产；Drive 授权完成前不能宣称跨机器可用。

首版的 `speed` 是音频后处理，不改变 Qwen 的发声节奏模型。多人对话先保证正确音色、顺序和完整性；自然接话、情绪、重叠发声与语气控制属于后续能力。

## 调用示例

见 [单音色请求](examples/single.json)、[三人对话请求](examples/dialogue.json)。服务落地后调用方式：

```bash
curl -sS -X POST http://127.0.0.1:8787/v1/jobs \
  -H "Authorization: Bearer $TTS_SERVICE_TOKEN" \
  -H "Idempotency-Key: episode-20261212-001" \
  -H 'Content-Type: application/json' \
  --data-binary @docs/examples/dialogue.json

curl -sS -H "Authorization: Bearer $TTS_SERVICE_TOKEN" \
  http://127.0.0.1:8787/v1/jobs/JOB_ID
```

以上是**目标契约，不是已经运行的端点**。外部接入前还需实现持久队列、HTTP 网关、多人任务包与 Colab worker、变速拼接、结果验收和端到端测试。

## Skill 的位置

可以提供 `tts-service` Skill：列音色、提交任务、轮询、下载、报告错误。Skill 调用上述稳定 API，并以示例说明单人和多人格式。核心推理、鉴权、队列、状态和成本留在服务端；其他系统即使不装 Skill，也能用 HTTP API 调用。
