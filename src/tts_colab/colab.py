from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from collections import deque
from datetime import datetime
from pathlib import Path
from time import monotonic

from .core import extract_results, read_manifest, resume_package


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def command(args: list[str], log_path: Path | None = None, echo: bool = True) -> str:
    recent: deque[str] = deque(maxlen=5000)
    log = log_path.open("a", encoding="utf-8") if log_path else None
    try:
        if log:
            log.write(f"$ {' '.join(args)}\n")
        with subprocess.Popen(args, text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              bufsize=1) as process:
            assert process.stdout is not None
            for line in process.stdout:
                recent.append(line)
                if echo:
                    print(line, end="", flush=True)
                if log:
                    log.write(line)
            code = process.wait()
        output = "".join(recent)
        if code:
            raise RuntimeError(f"命令失败（{code}）：{' '.join(args)}\n{output[-2000:]}")
        return output
    finally:
        if log:
            log.close()


def usage() -> tuple[float | None, float | None, int | None, str]:
    output = command(["colab", "usage"], echo=False)
    balance = re.search(r"Current balance:\s*([\d.]+)\s*compute units", output)
    rate = re.search(r"Usage rate:\s*([\d.]+)/hr", output)
    active = re.search(r"Active assignments:\s*(\d+)", output)
    return (float(balance.group(1)) if balance else None,
            float(rate.group(1)) if rate else None,
            int(active.group(1)) if active else None, output)


def run_job(root: Path, config: dict, package: Path, model: str, gpu: str,
            resume_from: Path | None = None) -> Path:
    if not shutil.which("colab"):
        raise RuntimeError("找不到 colab CLI")
    if model not in ("qwen", "index"):
        raise ValueError("model 必须是 qwen 或 index")
    model_cfg = config["models"][model]
    if not model_cfg.get("revision"):
        raise ValueError(f"请先在 config.toml 固定 {model} 的模型 revision")
    if model == "qwen" and not model_cfg.get("package_version"):
        raise ValueError("请先固定 qwen-tts 包版本")
    if model == "index" and not model_cfg.get("code_revision"):
        raise ValueError("请先固定 IndexTTS 代码仓库的 code_revision")
    manifest = read_manifest(package)
    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-" + model + "-" + uuid.uuid4().hex[:6]
    session = "tts-" + model + "-" + uuid.uuid4().hex[:8]
    private_dir = root / "runs" / run_id
    private_dir.mkdir(parents=True, exist_ok=True)
    log_path = private_dir / "colab.log"
    result_zip = private_dir / "result.zip"
    upload_package = package
    if resume_from is not None:
        upload_package = resume_package(package, resume_from, private_dir / "resume_job.zip",
                                        model, model_cfg["revision"])
    public_dir = root / "ledger" / "runs"
    public_dir.mkdir(parents=True, exist_ok=True)
    before, _, active_before, before_raw = usage()
    record = {
        "run_id": run_id, "job_id": manifest["job_id"], "phase": "test",
        "model": model, "model_repo": model_cfg["repo_id"],
        "model_revision": model_cfg["revision"], "gpu_requested": gpu,
        "started_at": now(), "status": "running", "cu_used_observed": None,
        "cash_paid_cny": None, "audio_minutes_accepted": None,
        "other_colab_sessions_active": bool(active_before),
        "result_dir": f"outbox/{manifest['job_id']}/{model}/{run_id}",
    }
    (private_dir / "usage_before.txt").write_text(before_raw)
    start = monotonic()
    allocation_attempted = False
    error: str | None = None
    try:
        allocation_attempted = True
        command(["colab", "new", "-s", session, "--gpu", gpu], log_path)
        try:
            _, active_rate, _, active_raw = usage()
            record["cu_usage_rate_per_hour"] = active_rate
            (private_dir / "usage_active.txt").write_text(active_raw)
        except Exception as exc:
            record["active_usage_error_type"] = type(exc).__name__
        transfer_start = monotonic()
        command(["colab", "upload", "-s", session, str(upload_package), "/content/tts_job.zip"], log_path)
        record["upload_seconds"] = round(monotonic() - transfer_start, 2)
        worker = root / "engines" / model / "worker.py"
        args = ["colab", "exec", "-s", session, "--timeout", "0", "--env", f"TTS_MODEL_REPO={model_cfg['repo_id']}",
                "--env", f"TTS_MODEL_REVISION={model_cfg['revision']}"]
        if model == "index":
            args += ["--env", f"TTS_CODE_REVISION={model_cfg['code_revision']}"]
        else:
            args += ["--env", f"TTS_QWEN_PACKAGE_VERSION={model_cfg['package_version']}"]
        command(args + ["-f", str(worker)], log_path)
        transfer_start = monotonic()
        command(["colab", "download", "-s", session, "/content/tts_result.zip", str(result_zip)], log_path)
        record["download_seconds"] = round(monotonic() - transfer_start, 2)
        result_dir = root / record["result_dir"]
        result = extract_results(result_zip, result_dir, {s["id"] for s in manifest["segments"]}, manifest["job_id"])
        (private_dir / "result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2))
        record["status"] = "generated_pending_review"
        record["remote_timings_seconds"] = result.get("timings_seconds", {})
        record["gpu_actual"] = result.get("gpu_actual")
        record["generated_audio_minutes"] = result.get("audio_seconds", 0) / 60
    except Exception as exc:
        error = str(exc)
        record["status"] = "failed"
        record["error_type"] = type(exc).__name__
        (private_dir / "error.txt").write_text(error)
        if allocation_attempted and not result_zip.exists():
            try:
                command(["colab", "download", "-s", session, "/content/tts_result.zip", str(result_zip)], log_path)
            except Exception as checkpoint_exc:
                (private_dir / "checkpoint_error.txt").write_text(str(checkpoint_exc))
        if result_zip.exists():
            try:
                partial = extract_results(result_zip, root / record["result_dir"],
                                          {s["id"] for s in manifest["segments"]}, manifest["job_id"],
                                          allow_partial=True)
                record["completed_segments"] = partial["completed_segments"]
                if record["completed_segments"]:
                    record["status"] = "partial"
            except Exception as checkpoint_exc:
                (private_dir / "checkpoint_error.txt").write_text(str(checkpoint_exc))
    finally:
        if allocation_attempted:
            try:
                command(["colab", "stop", "-s", session], log_path)
            except Exception as exc:
                record["stop_failed"] = True
                (private_dir / "stop_error.txt").write_text(str(exc))
        record["ended_at"] = now()
        record["elapsed_seconds"] = round(monotonic() - start, 2)
        try:
            after, _, active_after, after_raw = usage()
            (private_dir / "usage_after.txt").write_text(after_raw)
            if active_before or (active_after is not None and active_after > 0):
                record["cu_usage_is_estimate"] = True
            if before is not None and after is not None:
                record["cu_used_observed"] = round(max(0, before - after), 4)
        except Exception as exc:
            record["usage_error_type"] = type(exc).__name__
            (private_dir / "usage_error.txt").write_text(str(exc))
        public_path = public_dir / f"{run_id}.json"
        public_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    if error:
        raise RuntimeError(f"运行失败；台账已写入 {public_path}: {error}")
    return public_path
