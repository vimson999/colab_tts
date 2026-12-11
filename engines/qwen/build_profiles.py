"""Build reusable Qwen voice prompts for several private references in one VM."""
import hashlib
import json
import os
import subprocess
import sys
import time
import zipfile
from dataclasses import asdict
from pathlib import Path


JOB = Path("/content/tts_profiles_job")
RESULT = Path("/content/tts_result.zip")


def main():
    repo = os.environ["TTS_MODEL_REPO"]
    revision = os.environ["TTS_MODEL_REVISION"]
    package_version = os.environ["TTS_QWEN_PACKAGE_VERSION"]
    start = time.monotonic()
    subprocess.run([sys.executable, "-m", "pip", "install", "-q",
                    f"qwen-tts=={package_version}", "huggingface_hub"], check=True)
    dependency_setup = round(time.monotonic() - start, 2)
    from huggingface_hub import snapshot_download
    import torch
    from qwen_tts import Qwen3TTSModel

    JOB.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile("/content/tts_job.zip") as archive:
        manifest = json.loads(archive.read("manifest.json"))
        for entry in manifest["voices"]:
            audio = archive.read(f"references/{entry['id']}.wav")
            if hashlib.sha256(audio).hexdigest() != entry["voice_sha256"]:
                raise ValueError(f"参考音频校验失败：{entry['id']}")
            (JOB / f"{entry['id']}.wav").write_bytes(audio)
    start = time.monotonic()
    model_path = snapshot_download(repo_id=repo, revision=revision, local_dir=str(JOB / "model"))
    weight_transfer = round(time.monotonic() - start, 2)
    start = time.monotonic()
    dtype = torch.bfloat16 if torch.cuda.is_bf16_supported() else torch.float16
    model = Qwen3TTSModel.from_pretrained(model_path, device_map="cuda:0", dtype=dtype,
                                          attn_implementation="sdpa")
    model_load = round(time.monotonic() - start, 2)
    generated = []
    prompt_start = time.monotonic()

    def checkpoint():
        summary = {"job_id": manifest["job_id"], "model": "qwen",
                   "model_revision": revision, "gpu_actual": torch.cuda.get_device_name(0),
                   "completed_profiles": generated,
                   "timings_seconds": {"dependency_setup": dependency_setup,
                                       "weight_transfer": weight_transfer,
                                       "model_load": model_load,
                                       "profile_build": round(time.monotonic() - prompt_start, 2)}}
        temp = RESULT.with_suffix(".partial")
        with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("result.json", json.dumps(summary, ensure_ascii=False))
            for voice_id in generated:
                archive.write(JOB / f"{voice_id}.pt", f"profiles/{voice_id}.pt")
        temp.replace(RESULT)

    checkpoint()
    for entry in manifest["voices"]:
        prompt = model.create_voice_clone_prompt(
            ref_audio=str(JOB / f"{entry['id']}.wav"),
            ref_text=entry["reference_text"], x_vector_only_mode=False)
        meta = {"model_repo": repo, "model_revision": revision,
                "package_version": package_version,
                "voice_sha256": entry["voice_sha256"],
                "reference_text_sha256": hashlib.sha256(entry["reference_text"].encode()).hexdigest()}
        torch.save({"meta": meta, "items": [asdict(item) for item in prompt]},
                   JOB / f"{entry['id']}.pt")
        generated.append(entry["id"])
        checkpoint()
        print("[profile]", entry["id"], flush=True)
    print("[done]", RESULT, flush=True)


main()
