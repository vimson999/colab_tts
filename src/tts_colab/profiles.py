"""Build and retain reusable Qwen voice prompts in one Colab GPU session."""
from __future__ import annotations

import json
import uuid
import zipfile
from datetime import datetime
from pathlib import Path
from time import monotonic, sleep

from .colab import command, now, usage
from .core import qwen_profile_key, sha256


def build_qwen_profiles(root: Path, config: dict) -> Path | None:
    model_cfg = config["models"]["qwen"]
    private = root / "assets" / "private"
    asset_manifest = json.loads((private / "manifest.json").read_text(encoding="utf-8"))
    voices = []
    for voice_id, selection in asset_manifest["reference_selection"].items():
        audio = (private / selection["clip"]).read_bytes()
        reference_text = (private / selection["text"]).read_text(encoding="utf-8").strip()
        item = {"id": voice_id, "voice_sha256": sha256(audio),
                "reference_text": reference_text}
        key = qwen_profile_key(item, model_cfg)
        profile = private / "profiles" / "qwen" / f"{key}.pt"
        sidecar = profile.with_suffix(".json")
        expected = {"key": key, "model_repo": model_cfg["repo_id"],
                    "model_revision": model_cfg["revision"],
                    "package_version": model_cfg["package_version"],
                    "voice_sha256": item["voice_sha256"],
                    "reference_text_sha256": sha256(reference_text.encode())}
        if profile.is_file() and sidecar.is_file():
            saved = json.loads(sidecar.read_text())
            if all(saved.get(k) == v for k, v in expected.items()) and saved.get("artifact_sha256") == sha256(profile.read_bytes()):
                continue
            raise ValueError(f"已有音色提示校验失败：{profile}")
        if profile.exists():
            raise ValueError(f"音色提示缺少校验清单：{sidecar}")
        voices.append((item, audio, profile, expected))
    if not voices:
        return None

    job_id = sha256(json.dumps([item for item, *_ in voices], ensure_ascii=False,
                               sort_keys=True).encode())[:16]
    job = root / ".cache" / "jobs" / f"profiles_{job_id}.zip"
    job.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(job, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("manifest.json", json.dumps({"job_id": job_id,
                                                        "voices": [item for item, *_ in voices]}, ensure_ascii=False))
        for item, audio, _, _ in voices:
            archive.writestr(f"references/{item['id']}.wav", audio)

    run_id = datetime.now().strftime("%Y%m%d-%H%M%S") + "-profiles-" + uuid.uuid4().hex[:6]
    session = "tts-profiles-" + uuid.uuid4().hex[:8]
    private_run = root / "runs" / run_id
    private_run.mkdir(parents=True, exist_ok=True)
    log = private_run / "colab.log"
    result_zip = private_run / "result.zip"
    before, _, active_before, before_raw = usage()
    (private_run / "usage_before.txt").write_text(before_raw)
    record = {"run_id": run_id, "job_id": job_id, "phase": "voice_profile_build",
              "model": "qwen", "model_repo": model_cfg["repo_id"],
              "model_revision": model_cfg["revision"], "gpu_requested": "T4",
              "profile_count_requested": len(voices), "started_at": now(),
              "status": "running", "cu_used_observed": None, "cash_paid_cny": None,
              "other_colab_sessions_active": bool(active_before)}
    start = monotonic()
    active_since: float | None = None
    allocation_attempted = False
    error: str | None = None

    def retain_available() -> list[str]:
        if not result_zip.is_file():
            return []
        completed = []
        with zipfile.ZipFile(result_zip) as archive:
            summary = json.loads(archive.read("result.json"))
            if summary.get("job_id") != job_id:
                raise ValueError("音色提示结果不属于本次任务")
            record["remote_timings_seconds"] = summary.get("timings_seconds", {})
            record["gpu_actual"] = summary.get("gpu_actual")
            for item, _, path, expected in voices:
                name = f"profiles/{item['id']}.pt"
                if name not in archive.namelist():
                    continue
                data = archive.read(name)
                path.parent.mkdir(parents=True, exist_ok=True)
                if path.exists() and sha256(path.read_bytes()) != sha256(data):
                    raise ValueError(f"已有音色提示内容不一致：{path}")
                path.write_bytes(data)
                sidecar = {**expected, "artifact_sha256": sha256(data), "created_at": now()}
                path.with_suffix(".json").write_text(json.dumps(sidecar, ensure_ascii=False, indent=2) + "\n")
                completed.append(item["id"])
        record["profile_count_saved"] = len(completed)
        return completed

    try:
        allocation_attempted = True
        command(["colab", "new", "-s", session, "--gpu", "T4"], log)
        active_since = monotonic()
        try:
            _, rate, _, active_raw = usage()
            record["cu_usage_rate_per_hour"] = rate
            (private_run / "usage_active.txt").write_text(active_raw)
        except Exception as exc:
            record["active_usage_error_type"] = type(exc).__name__
        command(["colab", "upload", "-s", session, str(job), "/content/tts_job.zip"], log)
        worker = root / "engines" / "qwen" / "build_profiles.py"
        command(["colab", "upload", "-s", session, str(worker), "/content/tts_worker.py"], log)
        launch = root / "engines" / "remote" / "launch.py"
        poll = root / "engines" / "remote" / "poll.py"
        args = ["colab", "exec", "-s", session, "--timeout", "30",
                "--env", f"TTS_MODEL_REPO={model_cfg['repo_id']}",
                "--env", f"TTS_MODEL_REVISION={model_cfg['revision']}",
                "--env", f"TTS_QWEN_PACKAGE_VERSION={model_cfg['package_version']}"]
        try:
            launched = command(args + ["-f", str(launch)], log, timeout_seconds=90)
        except (RuntimeError, TimeoutError):
            probe = command(["colab", "exec", "-s", session, "--timeout", "30", "-f", str(poll)],
                            log, timeout_seconds=75)
            if "TTS_STATUS: running" in probe or "TTS_STATUS: success" in probe:
                launched = "TTS_LAUNCHED (ack lost)"
                record["launch_ack_lost"] = True
            else:
                launched = command(args + ["-f", str(launch)], log, timeout_seconds=90)
        if "TTS_LAUNCHED" not in launched:
            raise RuntimeError("Colab 未确认音色提示构建进程启动")
        deadline = monotonic() + 1800
        errors = 0
        while monotonic() < deadline:
            sleep(15)
            try:
                progress = command(["colab", "exec", "-s", session, "--timeout", "30", "-f", str(poll)],
                                   log, timeout_seconds=75)
                errors = 0
            except Exception:
                errors += 1
                if errors >= 3:
                    raise
                continue
            if "TTS_STATUS: success" in progress:
                break
            if "TTS_STATUS: failed" in progress:
                raise RuntimeError("音色提示构建失败；详情见远端日志")
        else:
            raise TimeoutError("音色提示构建超过 30 分钟")
        command(["colab", "download", "-s", session, "/content/tts_worker.log",
                 str(private_run / "worker.log")], log)
        command(["colab", "download", "-s", session, "/content/tts_result.zip",
                 str(result_zip)], log)
        completed = retain_available()
        if len(completed) != len(voices):
            raise RuntimeError(f"只保存 {len(completed)}/{len(voices)} 个音色提示")
        record["status"] = "success"
    except Exception as exc:
        error = str(exc)
        record["status"] = "failed"
        record["error_type"] = type(exc).__name__
        (private_run / "error.txt").write_text(error)
        if active_since is not None:
            for remote, local in [("/content/tts_worker.log", private_run / "worker.log"),
                                  ("/content/tts_result.zip", result_zip)]:
                if local.exists():
                    continue
                try:
                    command(["colab", "download", "-s", session, remote, str(local)], log)
                except Exception:
                    pass
            try:
                completed = retain_available()
                if completed:
                    record["status"] = "partial"
            except Exception as checkpoint_exc:
                (private_run / "checkpoint_error.txt").write_text(str(checkpoint_exc))
    finally:
        if active_since is not None:
            record["session_active_seconds"] = round(monotonic() - active_since, 2)
            rate = record.get("cu_usage_rate_per_hour")
            if rate is not None:
                record["cu_estimated_from_rate"] = round(rate * record["session_active_seconds"] / 3600, 4)
        if allocation_attempted:
            try:
                command(["colab", "stop", "-s", session], log)
            except Exception:
                record["stop_failed"] = True
        record["ended_at"] = now()
        record["elapsed_seconds"] = round(monotonic() - start, 2)
        try:
            after, _, active_after, after_raw = usage()
            (private_run / "usage_after.txt").write_text(after_raw)
            if before is not None and after is not None:
                record["cu_used_observed"] = round(max(0, before - after), 4)
                estimate = record.get("cu_estimated_from_rate")
                if estimate and abs(record["cu_used_observed"] - estimate) > max(0.02, 0.5 * estimate):
                    record["cu_attribution_uncertain"] = True
                    record["cu_measurement_note"] = (
                        "Colab 余额差与按活跃时长估算的 CU 差异较大；可能延迟入账。"
                    )
            if active_before or (active_after is not None and active_after > 0):
                record["cu_attribution_uncertain"] = True
        except Exception as exc:
            record["usage_error_type"] = type(exc).__name__
        ledger = root / "ledger" / "runs" / f"{run_id}.json"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        ledger.write_text(json.dumps(record, ensure_ascii=False, indent=2) + "\n")
    if error:
        raise RuntimeError(f"音色提示构建失败；台账已写入 {ledger}: {error}")
    return ledger
