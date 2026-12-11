"""Runs on one disposable Colab VM. IndexTTS has its own uv environment."""
import json
import os
import os
import subprocess
import sys
import time
import zipfile
from pathlib import Path


JOB = Path("/content/tts_job")
SOURCE = Path("/content/index-tts")
RESULT = Path("/content/tts_result.zip")


def timed_command(args, cwd=None):
    start = time.monotonic()
    print("[setup]", " ".join(args), flush=True)
    subprocess.run(args, check=True, cwd=cwd)
    return round(time.monotonic() - start, 2)


INFER_SCRIPT = r'''
import json
import time
import wave
import zipfile
from pathlib import Path

import torch
from indextts.infer_v2_5 import IndexTTS2

job = Path("/content/tts_job")
manifest = json.loads((job / "manifest.json").read_text())
start = time.monotonic()
tts = IndexTTS2(cfg_path="checkpoints/config.yaml", model_dir="checkpoints",
                use_bf16=torch.cuda.is_bf16_supported(), use_cuda_kernel=False,
                use_qwen_emo=False)
model_load = round(time.monotonic() - start, 2)
out = job / "segments"
out.mkdir(exist_ok=True)
audio_seconds = 0.0
for target in out.glob("*.wav"):
    with wave.open(str(target)) as f:
        audio_seconds += f.getnframes() / f.getframerate()
start = time.monotonic()

def save_checkpoint():
    result = {"job_id": manifest["job_id"], "model": "index",
              "model_revision": os.environ["TTS_MODEL_REVISION"],
              "gpu_actual": torch.cuda.get_device_name(0),
              "audio_seconds": round(audio_seconds, 3),
              "timings_seconds": {**setup_timings, "model_load": model_load,
                                  "inference": round(time.monotonic() - start, 2)}}
    temp = Path("/content/tts_result.partial")
    with zipfile.ZipFile(temp, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("result.json", json.dumps(result, ensure_ascii=False))
        for target in sorted(out.glob("*.wav")):
            z.write(target, "segments/" + target.name)
    temp.replace("/content/tts_result.zip")

setup_timings = json.loads((job / "setup_timings.json").read_text())
save_checkpoint()
for segment in manifest["segments"]:
    target = out / (segment["id"] + ".wav")
    if target.exists():
        print("[resumed]", segment["id"], flush=True)
        continue
    tts.infer(spk_audio_prompt=str(job / "reference.wav"), text=segment["text"],
              lang="ZH", output_path=str(target), use_random=False, verbose=False)
    with wave.open(str(target)) as f:
        audio_seconds += f.getnframes() / f.getframerate()
    save_checkpoint()
    print("[generated]", segment["id"], flush=True)
save_checkpoint()
print("[done] /content/tts_result.zip", flush=True)
'''


def main():
    repo = os.environ["TTS_MODEL_REPO"]
    model_revision = os.environ["TTS_MODEL_REVISION"]
    code_revision = os.environ["TTS_CODE_REVISION"]
    JOB.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile("/content/tts_job.zip") as z:
        (JOB / "manifest.json").write_bytes(z.read("manifest.json"))
        (JOB / "reference.wav").write_bytes(z.read("reference.wav"))
        out = JOB / "segments"
        out.mkdir(exist_ok=True)
        for name in z.namelist():
            if name.startswith("completed/") and name.endswith(".wav"):
                (out / Path(name).name).write_bytes(z.read(name))
    timings = {}
    timings["dependency_setup"] = timed_command([sys.executable, "-m", "pip", "install", "-q", "uv", "huggingface_hub"])
    timings["dependency_setup"] += timed_command(["git", "clone", "--filter=blob:none", "https://github.com/index-tts/index-tts.git", str(SOURCE)])
    timed_command(["git", "fetch", "--depth", "1", "origin", code_revision], SOURCE)
    timed_command(["git", "checkout", "--detach", code_revision], SOURCE)
    timings["dependency_setup"] += timed_command(["uv", "sync"], SOURCE)
    from huggingface_hub import snapshot_download
    start = time.monotonic()
    snapshot_download(repo_id=repo, revision=model_revision, local_dir=str(SOURCE / "checkpoints"))
    timings["weight_transfer"] = round(time.monotonic() - start, 2)
    (JOB / "setup_timings.json").write_text(json.dumps(timings))
    script = SOURCE / "tts_workflow_infer.py"
    script.write_text(INFER_SCRIPT)
    timed_command(["uv", "run", "python", str(script)], SOURCE)
    print("[done]", RESULT, flush=True)


main()
