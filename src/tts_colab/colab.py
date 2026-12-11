from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep

from .core import (extract_results, package_with_qwen_profile, qwen_profile_key,
                   read_manifest, resume_package, sha256)


def now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def command(args: list[str], log_path: Path | None = None, echo: bool = True,
            timeout_seconds: int = 300) -> str:
    try:
        completed = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                                   stderr=subprocess.STDOUT, timeout=timeout_seconds)
        output = completed.stdout
    except subprocess.TimeoutExpired as exc:
        raw = exc.stdout or b""
        output = raw.decode(errors="replace") if isinstance(raw, bytes) else raw
        if log_path:
            with log_path.open("a", encoding="utf-8") as log:
                log.write(f"$ {' '.join(args)}\n{output}\n[TIMEOUT after {timeout_seconds}s]\n")
        raise TimeoutError(f"Colab CLI 命令超过 {timeout_seconds} 秒：{' '.join(args)}") from exc
    if echo:
        print(output, end="", flush=True)
    if log_path:
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"$ {' '.join(args)}\n{output}")
    if completed.returncode:
        raise RuntimeError(f"命令失败（{completed.returncode}）：{' '.join(args)}\n{output[-2000:]}")
    return output


def usage() -> tuple[float | None, float | None, int | None, str]:
    for attempt in range(3):
        try:
            output = command(["colab", "usage"], echo=False, timeout_seconds=45)
            break
        except (RuntimeError, TimeoutError):
            if attempt == 2:
                raise
            sleep(2)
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
    profile_path: Path | None = None
    profile_meta: dict | None = None
    profile_reused = False
    if model == "qwen":
        key = qwen_profile_key(manifest, model_cfg)
        profile_path = root / "assets" / "private" / "profiles" / "qwen" / f"{key}.pt"
        profile_meta = {
            "key": key, "model_repo": model_cfg["repo_id"],
            "model_revision": model_cfg["revision"],
            "package_version": model_cfg["package_version"],
            "voice_sha256": manifest["voice_sha256"],
            "reference_text_sha256": sha256(manifest["reference_text"].encode()),
        }
        sidecar = profile_path.with_suffix(".json")
        if profile_path.is_file() and sidecar.is_file():
            saved = json.loads(sidecar.read_text())
            if all(saved.get(k) == v for k, v in profile_meta.items()) and saved.get("artifact_sha256") == sha256(profile_path.read_bytes()):
                upload_package = package_with_qwen_profile(upload_package, profile_path,
                                                           private_dir / "profile_job.zip")
                profile_reused = True
            else:
                raise ValueError(f"音色提示校验失败：{profile_path}")
        elif profile_path.is_file():
            raise ValueError(f"音色提示缺少校验清单：{sidecar}")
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
    if model == "qwen":
        record["qwen_profile_reused"] = profile_reused

    def retain_profile() -> None:
        if not profile_path or not profile_meta or not result_zip.is_file():
            return
        with zipfile.ZipFile(result_zip) as archive:
            if "voice_prompt.pt" not in archive.namelist():
                return
            data = archive.read("voice_prompt.pt")
        profile_path.parent.mkdir(parents=True, exist_ok=True)
        if not profile_path.is_file():
            profile_path.write_bytes(data)
        elif sha256(profile_path.read_bytes()) != sha256(data):
            raise ValueError("已有音色提示与本次结果不一致")
        sidecar = {**profile_meta, "artifact_sha256": sha256(data), "created_at": now()}
        profile_path.with_suffix(".json").write_text(json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n")
        record["qwen_profile_saved"] = True
    (private_dir / "usage_before.txt").write_text(before_raw)
    start = monotonic()
    allocation_attempted = False
    active_since: float | None = None
    error: str | None = None
    try:
        allocation_attempted = True
        command(["colab", "new", "-s", session, "--gpu", gpu], log_path)
        active_since = monotonic()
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
        command(["colab", "upload", "-s", session, str(worker), "/content/tts_worker.py"], log_path)
        launch = root / "engines" / "remote" / "launch.py"
        poll = root / "engines" / "remote" / "poll.py"
        args = ["colab", "exec", "-s", session, "--timeout", "30", "--env", f"TTS_MODEL_REPO={model_cfg['repo_id']}",
                "--env", f"TTS_MODEL_REVISION={model_cfg['revision']}"]
        if model == "index":
            args += ["--env", f"TTS_CODE_REVISION={model_cfg['code_revision']}"]
        else:
            args += ["--env", f"TTS_QWEN_PACKAGE_VERSION={model_cfg['package_version']}"]
        try:
            launched = command(args + ["-f", str(launch)], log_path, timeout_seconds=90)
        except (RuntimeError, TimeoutError):
            probe = command(["colab", "exec", "-s", session, "--timeout", "30", "-f", str(poll)],
                            log_path, timeout_seconds=75)
            if "TTS_STATUS: running" in probe or "TTS_STATUS: success" in probe:
                launched = "TTS_LAUNCHED (ack lost)"
                record["launch_ack_lost"] = True
            else:
                launched = command(args + ["-f", str(launch)], log_path, timeout_seconds=90)
        if "TTS_LAUNCHED" not in launched:
            raise RuntimeError("Colab 未确认推理进程启动")
        deadline = monotonic() + 1800
        poll_errors = 0
        while monotonic() < deadline:
            sleep(15)
            try:
                progress = command(["colab", "exec", "-s", session, "--timeout", "30", "-f", str(poll)],
                                   log_path, timeout_seconds=75)
                poll_errors = 0
            except Exception:
                poll_errors += 1
                if poll_errors >= 3:
                    raise
                continue
            if "TTS_STATUS: success" in progress:
                break
            if "TTS_STATUS: failed" in progress:
                raise RuntimeError("Colab 推理进程失败；详情见远端日志")
        else:
            raise TimeoutError("Colab 推理超过 30 分钟")
        command(["colab", "download", "-s", session, "/content/tts_worker.log", str(private_dir / "worker.log")], log_path)
        transfer_start = monotonic()
        command(["colab", "download", "-s", session, "/content/tts_result.zip", str(result_zip)], log_path)
        record["download_seconds"] = round(monotonic() - transfer_start, 2)
        result_dir = root / record["result_dir"]
        result = extract_results(result_zip, result_dir, {s["id"] for s in manifest["segments"]}, manifest["job_id"])
        retain_profile()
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
        if allocation_attempted:
            try:
                command(["colab", "download", "-s", session, "/content/tts_worker.log", str(private_dir / "worker.log")], log_path)
            except Exception:
                pass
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
                retain_profile()
            except Exception as checkpoint_exc:
                (private_dir / "checkpoint_error.txt").write_text(str(checkpoint_exc))
    finally:
        if active_since is not None:
            record["session_active_seconds"] = round(monotonic() - active_since, 2)
            rate = record.get("cu_usage_rate_per_hour")
            if rate is not None:
                record["cu_estimated_from_rate"] = round(rate * record["session_active_seconds"] / 3600, 4)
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
                estimate = record.get("cu_estimated_from_rate")
                if active_since is None and record["cu_used_observed"] > 0:
                    record["cu_attribution_uncertain"] = True
                    record["cu_measurement_note"] = (
                        "本次未成功分配 Colab 会话，但余额下降；差值可能是先前会话延迟入账。"
                    )
                if estimate and abs(record["cu_used_observed"] - estimate) > max(0.02, 0.5 * estimate):
                    record["cu_attribution_uncertain"] = True
                    record["cu_measurement_note"] = (
                        "Colab 余额差与按活跃时长和当前速率估算的 CU 差异较大；"
                        "余额可能延迟入账，不能把本次余额差精确归因于本会话。"
                    )
        except Exception as exc:
            record["usage_error_type"] = type(exc).__name__
            (private_dir / "usage_error.txt").write_text(str(exc))
        public_path = public_dir / f"{run_id}.json"
        public_path.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    if error:
        raise RuntimeError(f"运行失败；台账已写入 {public_path}: {error}")
    return public_path
