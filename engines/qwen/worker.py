"""Runs on one disposable Colab VM. Input: /content/tts_job.zip."""
import json
import hashlib
import io
import os
import subprocess
import sys
import time
import wave
import zipfile
from pathlib import Path
from dataclasses import asdict


JOB = Path("/content/tts_job")
RESULT = Path("/content/tts_result.zip")
PROFILE = Path("/content/tts_voice_prompt.pt")


def timed_command(args):
    start = time.monotonic()
    print("[setup]", " ".join(args), flush=True)
    subprocess.run(args, check=True)
    return round(time.monotonic() - start, 2)


def main():
    repo = os.environ["TTS_MODEL_REPO"]
    revision = os.environ["TTS_MODEL_REVISION"]
    package_version = os.environ["TTS_QWEN_PACKAGE_VERSION"]
    timings = {}
    timings["dependency_setup"] = timed_command(
        [sys.executable, "-m", "pip", "install", "-q", f"qwen-tts=={package_version}", "soundfile", "huggingface_hub"]
    )
    from huggingface_hub import snapshot_download
    import soundfile as sf
    import torch
    from qwen_tts import Qwen3TTSModel, VoiceClonePromptItem

    JOB.mkdir(parents=True, exist_ok=True)
    out = JOB / "segments"
    out.mkdir(exist_ok=True)
    with zipfile.ZipFile("/content/tts_job.zip") as z:
        manifest = json.loads(z.read("manifest.json"))
        has_profile = "voice_prompt.pt" in z.namelist()
        if has_profile:
            PROFILE.write_bytes(z.read("voice_prompt.pt"))
        else:
            (JOB / "reference.wav").write_bytes(z.read("reference.wav"))
        for name in z.namelist():
            if name.startswith("completed/") and name.endswith(".wav"):
                (out / Path(name).name).write_bytes(z.read(name))
    start = time.monotonic()
    model_path = snapshot_download(repo_id=repo, revision=revision, local_dir=str(JOB / "model"))
    timings["weight_transfer"] = round(time.monotonic() - start, 2)
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    start = time.monotonic()
    model = Qwen3TTSModel.from_pretrained(
        model_path, device_map="cuda:0", dtype=dtype, attn_implementation="sdpa"
    )
    expected_meta = {
        "model_repo": repo,
        "model_revision": revision,
        "package_version": package_version,
        "voice_sha256": manifest["voice_sha256"],
        "reference_text_sha256": hashlib.sha256(manifest["reference_text"].encode()).hexdigest(),
    }
    if has_profile:
        payload = torch.load(PROFILE, map_location="cpu", weights_only=True)
        if not isinstance(payload, dict) or payload.get("meta") != expected_meta:
            raise ValueError("音色提示与参考声或 Qwen 模型版本不匹配")
        raw_items = payload.get("items")
        if not isinstance(raw_items, list) or not raw_items:
            raise ValueError("音色提示为空")
        prompt = [VoiceClonePromptItem(**item) for item in raw_items]
        print("[profile] reused", flush=True)
    else:
        prompt = model.create_voice_clone_prompt(
            ref_audio=str(JOB / "reference.wav"),
            ref_text=manifest["reference_text"],
            x_vector_only_mode=False,
        )
        torch.save({"meta": expected_meta, "items": [asdict(item) for item in prompt]}, PROFILE)
        print("[profile] created", flush=True)
    timings["model_load"] = round(time.monotonic() - start, 2)
    start = time.monotonic()
    audio_seconds = 0.0
    for target in out.glob("*.wav"):
        with wave.open(str(target)) as f:
            audio_seconds += f.getnframes() / f.getframerate()

    def save_checkpoint():
        timings["inference"] = round(time.monotonic() - start, 2)
        result = {"job_id": manifest["job_id"], "model": "qwen", "model_revision": revision,
                  "gpu_actual": torch.cuda.get_device_name(0),
                  "audio_seconds": round(audio_seconds, 3), "timings_seconds": timings}
        temp = RESULT.with_suffix(".partial")
        with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr("result.json", json.dumps(result, ensure_ascii=False))
            z.write(PROFILE, "voice_prompt.pt")
            for target in sorted(out.glob("*.wav")):
                z.write(target, f"segments/{target.name}")
        temp.replace(RESULT)

    save_checkpoint()
    for segment in manifest["segments"]:
        target = out / f"{segment['id']}.wav"
        if target.exists():
            print(f"[resumed] {segment['id']}", flush=True)
            continue
        wavs, sr = model.generate_voice_clone(
            text=segment["text"], language="Chinese", voice_clone_prompt=prompt
        )
        sf.write(target, wavs[0], sr)
        with wave.open(str(target)) as f:
            audio_seconds += f.getnframes() / f.getframerate()
        save_checkpoint()
        print(f"[generated] {segment['id']}", flush=True)
    save_checkpoint()
    print("[done]", RESULT, flush=True)


main()
