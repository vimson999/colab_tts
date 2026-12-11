from __future__ import annotations

import hashlib
import io
import json
import re
import wave
import zipfile
from pathlib import Path


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def split_text(text: str, max_chars: int = 180) -> list[str]:
    """Keep paragraphs and sentence boundaries; refuse empty input."""
    paragraphs = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text)]
    chunks: list[str] = []
    for paragraph in filter(None, paragraphs):
        sentences = re.split(r"(?<=[。！？!?；;])", paragraph)
        current = ""
        for sentence in sentences:
            sentence = sentence.strip()
            if not sentence:
                continue
            while len(sentence) > max_chars:
                if current:
                    chunks.append(current)
                    current = ""
                chunks.append(sentence[:max_chars])
                sentence = sentence[max_chars:]
            if len(current) + len(sentence) > max_chars and current:
                chunks.append(current)
                current = ""
            current += sentence
        if current:
            chunks.append(current)
    if not chunks:
        raise ValueError("稿件为空")
    return chunks


def prepare_job(text_path: Path, voice_path: Path, reference_text: str, cache_dir: Path) -> Path:
    if voice_path.suffix.lower() != ".wav":
        raise ValueError("首版参考音频必须是 WAV")
    text = text_path.read_text(encoding="utf-8").strip()
    voice = voice_path.read_bytes()
    if not voice:
        raise ValueError("参考音频为空")
    try:
        with wave.open(io.BytesIO(voice)) as audio:
            if audio.getnframes() == 0:
                raise ValueError("参考音频没有采样帧")
    except (wave.Error, EOFError) as exc:
        raise ValueError("参考音频不是有效 WAV") from exc
    if not reference_text.strip():
        raise ValueError("需要参考音频的逐字文本，供 Qwen3-TTS 克隆使用")
    segments = split_text(text)
    job_id = sha256((sha256(text.encode()) + sha256(voice) + reference_text.strip()).encode())[:16]
    manifest = {
        "schema_version": 1,
        "job_id": job_id,
        "text_sha256": sha256(text.encode()),
        "voice_sha256": sha256(voice),
        "reference_text": reference_text.strip(),
        "segments": [{"id": f"seg_{i:03d}", "text": s} for i, s in enumerate(segments, 1)],
    }
    cache_dir.mkdir(parents=True, exist_ok=True)
    package = cache_dir / f"{job_id}.zip"
    with zipfile.ZipFile(package, "w", compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2))
        z.writestr("reference.wav", voice)
    return package


def read_manifest(package: Path) -> dict:
    with zipfile.ZipFile(package) as z:
        manifest = json.loads(z.read("manifest.json"))
    if manifest.get("schema_version") != 1 or not manifest.get("segments"):
        raise ValueError("无效的任务包")
    if not re.fullmatch(r"[0-9a-f]{16}", str(manifest.get("job_id", ""))):
        raise ValueError("无效的 job_id")
    ids = []
    for segment in manifest["segments"]:
        if not isinstance(segment, dict) or not re.fullmatch(r"seg_\d{3,}", str(segment.get("id", ""))):
            raise ValueError("无效的片段 ID")
        if not isinstance(segment.get("text"), str) or not segment["text"].strip():
            raise ValueError("空片段文本")
        ids.append(segment["id"])
    if len(ids) != len(set(ids)):
        raise ValueError("重复的片段 ID")
    return manifest


def extract_results(package: Path, destination: Path, expected_ids: set[str], expected_job_id: str,
                    allow_partial: bool = False) -> dict:
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(package) as z:
        names = set(z.namelist())
        result = json.loads(z.read("result.json"))
        if result.get("job_id") != expected_job_id:
            raise ValueError("结果包 job_id 与输入任务不一致")
        available = {name.removeprefix("segments/").removesuffix(".wav") for name in names
                     if name.startswith("segments/") and name.endswith(".wav")}
        if not allow_partial and available != expected_ids:
            raise ValueError(f"结果片段不完整：{len(available)}/{len(expected_ids)}")
        for segment_id in expected_ids & available:
            name = f"segments/{segment_id}.wav"
            data = z.read(name)
            try:
                with wave.open(io.BytesIO(data)) as audio:
                    if audio.getnframes() == 0:
                        raise ValueError(f"空 WAV：{name}")
            except (wave.Error, EOFError) as exc:
                raise ValueError(f"无效 WAV：{name}") from exc
            (destination / f"{segment_id}.wav").write_bytes(data)
    result["completed_segments"] = sorted(expected_ids & available)
    return result


def resume_package(original: Path, previous_result: Path, destination: Path,
                   model: str, revision: str) -> Path:
    """Carry validated completed segments into the next disposable VM."""
    manifest = read_manifest(original)
    ids = {s["id"] for s in manifest["segments"]}
    with zipfile.ZipFile(previous_result) as old:
        result = json.loads(old.read("result.json"))
        if result.get("job_id") != manifest["job_id"]:
            raise ValueError("续跑结果不属于此任务")
        if result.get("model") != model or result.get("model_revision") != revision:
            raise ValueError("续跑结果的模型或版本不一致")
        completed = {name for name in old.namelist() if name.startswith("segments/") and name.endswith(".wav")}
        if any(name.removeprefix("segments/").removesuffix(".wav") not in ids for name in completed):
            raise ValueError("续跑结果包含未知片段")
        with zipfile.ZipFile(original) as source, zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as target:
            target.writestr("manifest.json", source.read("manifest.json"))
            target.writestr("reference.wav", source.read("reference.wav"))
            for name in sorted(completed):
                target.writestr("completed/" + Path(name).name, old.read(name))
    return destination
