from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import subprocess
import tempfile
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
        if not shutil.which("ffmpeg"):
            raise ValueError("此 WAV 编码需要 ffmpeg 转为 PCM16") from exc
        converted = subprocess.run(
            ["ffmpeg", "-v", "error", "-i", str(voice_path), "-ac", "1", "-ar", "24000",
             "-c:a", "pcm_s16le", "-f", "wav", "pipe:1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        )
        if converted.returncode:
            raise ValueError("ffmpeg 无法解码参考音频") from exc
        voice = converted.stdout
    if not reference_text.strip():
        raise ValueError("需要参考音频的逐字文本，供 Qwen3-TTS 克隆使用")
    if reference_text.strip().lower().endswith(".txt") and Path(reference_text.strip()).is_file():
        raise ValueError("参考文字看起来是文件路径；请用 --reference-text-file 传入逐字稿文件")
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


def qwen_profile_key(manifest: dict, model_cfg: dict) -> str:
    """A cached prompt is valid only for the same voice, transcript, and model build."""
    fingerprint = ":".join((manifest["voice_sha256"], sha256(manifest["reference_text"].encode()),
                            model_cfg["repo_id"], model_cfg["revision"], model_cfg["package_version"]))
    return sha256(fingerprint.encode())[:24]


def package_with_qwen_profile(original: Path, profile: Path, destination: Path) -> Path:
    """Send a reusable prompt instead of the reference WAV to a new Colab VM."""
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(original) as source, zipfile.ZipFile(destination, "w", zipfile.ZIP_DEFLATED) as target:
        target.writestr("manifest.json", source.read("manifest.json"))
        target.write(profile, "voice_prompt.pt")
        for name in source.namelist():
            if name.startswith("completed/") and name.endswith(".wav"):
                target.writestr(name, source.read(name))
    return destination


def pack_private_assets(source: Path, destination: Path) -> Path:
    if not (source / "manifest.json").is_file():
        raise FileNotFoundError("私有素材缺少 manifest.json")
    manifest_path = source / "manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    generated = []
    for profile in sorted((source / "profiles" / "qwen").glob("*.pt")):
        sidecar = profile.with_suffix(".json")
        if not sidecar.is_file():
            raise ValueError(f"音色提示缺少校验清单：{sidecar}")
        metadata = json.loads(sidecar.read_text(encoding="utf-8"))
        digest = sha256(profile.read_bytes())
        if metadata.get("artifact_sha256") != digest:
            raise ValueError(f"音色提示校验失败：{profile}")
        generated.append({"path": profile.relative_to(source).as_posix(),
                          "sha256": digest, "kind": "qwen_voice_prompt",
                          "model_revision": metadata.get("model_revision")})
    manifest["generated_assets"] = generated
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    destination.parent.mkdir(parents=True, exist_ok=True)
    temp = destination.with_suffix(destination.suffix + ".partial")
    with zipfile.ZipFile(temp, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"私有素材不能包含符号链接：{path}")
            if path.is_file():
                archive.write(path, path.relative_to(source).as_posix())
    temp.replace(destination)
    return destination


def restore_private_assets(package: Path, destination: Path) -> None:
    """Validate the archive before copying files into a new host's private directory."""
    with tempfile.TemporaryDirectory() as temporary:
        staged = Path(temporary)
        with zipfile.ZipFile(package) as archive:
            for info in archive.infolist():
                name = Path(info.filename)
                if (name.is_absolute() or not name.parts or any(part in (".", "..") for part in name.parts)
                        or ((info.external_attr >> 16) & 0o170000) == 0o120000):
                    raise ValueError(f"私有素材包包含不安全路径：{info.filename}")
                if info.is_dir():
                    continue
                target = staged / name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(archive.read(info))
        manifest_path = staged / "manifest.json"
        if not manifest_path.is_file():
            raise ValueError("私有素材包缺少 manifest.json")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        for item in [*manifest.get("source_assets", []), *manifest.get("generated_assets", [])]:
            path = staged / item["path"]
            if not path.is_file() or sha256(path.read_bytes()) != item["sha256"]:
                raise ValueError(f"私有素材校验失败：{item['path']}")
        files = [path for path in staged.rglob("*") if path.is_file()]
        for path in files:
            target = destination / path.relative_to(staged)
            if target.exists() and sha256(target.read_bytes()) != sha256(path.read_bytes()):
                raise ValueError(f"本机文件与 Drive 备份不一致：{target}")
        for path in files:
            target = destination / path.relative_to(staged)
            target.parent.mkdir(parents=True, exist_ok=True)
            if not target.exists():
                shutil.copy2(path, target)
