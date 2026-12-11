"""Runs on one disposable Colab VM. Input: /content/tts_job.zip."""
import json
import os
import subprocess
import sys
import time
import wave
import zipfile
from pathlib import Path


JOB = Path("/content/tts_job")
RESULT = Path("/content/tts_result.zip")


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
    from qwen_tts import Qwen3TTSModel

    JOB.mkdir(parents=True, exist_ok=True)
    out = JOB / "segments"
    out.mkdir(exist_ok=True)
    with zipfile.ZipFile("/content/tts_job.zip") as z:
        manifest = json.loads(z.read("manifest.json"))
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
    prompt = model.create_voice_clone_prompt(
        ref_audio=str(JOB / "reference.wav"),
        ref_text=manifest["reference_text"],
        x_vector_only_mode=False,
    )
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
