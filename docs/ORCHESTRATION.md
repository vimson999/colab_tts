# LLM 调用 TTS：CLI 与 Skill 方案（待实现）

## 入口

当调用方是运行在已授权宿主机上的 LLM Agent，首版不需要 HTTP 网关。Agent 决定使用哪些说话人、拆分哪些轮次，然后调用稳定的 `tts-colab synth` 命令。Skill 只负责按 LLM 的明确指令请求音频生成，并返回每段音频及元数据。音色校验、Colab 会话、生成、倍速、产物校验和成本记录由底层 CLI 完成。调用方负责轮次顺序、停顿、混音与最终拼接。

跨进程或跨机器的非 Agent 系统将来若需要网络接口，可在同一任务引擎上加一层 HTTP 适配器。当前不建设常驻服务。

## 当前能力边界

现有 CLI 支持单参考声生成和提示复用，尚无统一的 `synth` 命令、倍速、多人对话批处理和可供 Agent 稳定读取的任务状态。下列是目标契约，**不是已经可执行的命令**。已保存提示不代表音色通过试听验收；默认只能调用标记 `ready` 的音色。

## 目标命令

```bash
tts-colab voices list --json
tts-colab synth --request docs/examples/single.json --json
tts-colab synth --request docs/examples/dialogue.json --json
tts-colab jobs status JOB_ID --json
tts-colab jobs result JOB_ID --json
```

`voices list` 返回音色 ID、名称、模型版本、试听验收状态与允许倍速。`synth` 校验请求后返回 `job_id`；`jobs status` 返回 `queued | preparing | running | ready | failed`、每轮进度和成本记录 ID；`jobs result` 返回每段音频的路径、voice_id、speed、实际时长及音频格式；不返回拼接成品。命令输出机器可读 JSON，错误时非零退出并有稳定错误码。调用方可轮询，不需保持一个长命令阻塞。

单人请求用 `mode: "single"`、`voice_id`、`text`、`speed`。多人请求用 `mode: "dialogue"` 与有序 `turns`，每轮含 `voice_id`、`text`、可选 `speed`。`speed` 默认为 1.0；首版目标范围 0.75–1.5，采用保音调音频后处理。LLM 负责从自由文本确定谁说哪句；程序只接受明确的轮次，不猜角色。调用方自定停顿和拼接方式。

## 执行方式

1. LLM 生成 JSON 请求并调用 `synth`。程序拒绝未知、未验收或模型版本不匹配的音色，使用任务指纹避免重复提交。
2. 本机任务执行器一次只占用一台 Colab GPU。多人任务在同一会话加载一次 Qwen 模型，上传本任务所需的可复用音色提示，按轮次生成；每轮较长文本可按句切分。
3. 程序保留每轮原速 WAV，并按请求的倍速分别输出独立 WAV/MP3；不插入停顿、不混音、不拼接。空音频、漏段和明显异常时长不返回 `ready`。人工试听仍是音色正式上线的门槛。
4. 每次 Colab 会话独立记账；失败与重试也记账。原稿、音频和详细日志留私有目录，GitHub 只保存脱敏台账。Drive 授权尚未完成，跨宿主机资产恢复仍待验证。

## LLM 调用样例

[单音色请求](examples/single.json)、[三人对话请求](examples/dialogue.json)与[逐段结果示例](examples/result.json)可作为 Skill 的输入样例。Skill 只封装音色查询、生成命令、状态轮询与音频路径返回；不改写稿件、不决定角色、不拼接。核心生成逻辑留在项目代码，其他 Agent 也能直接使用 CLI。示例中的音色 ID 是格式示意，实际调用以前须确认其 `ready` 状态。

如果调用方不能在授权宿主机执行 CLI，才需要另加远程入口；可选 SSH 任务代理或 HTTP API，但它们应调用同一个任务引擎。
