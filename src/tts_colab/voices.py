"""Render a private, offline voice library from the portable asset manifest."""
from __future__ import annotations

import html
import json
import os
from collections import defaultdict
from pathlib import Path

from .core import qwen_profile_key, sha256


def render_voice_library(root: Path, config: dict) -> Path:
    private = root / "assets" / "private"
    manifest = json.loads((private / "manifest.json").read_text(encoding="utf-8"))
    records = []
    for path in (root / "ledger" / "runs").glob("*.json"):
        try:
            records.append(json.loads(path.read_text(encoding="utf-8")))
        except (ValueError, OSError):
            continue
    groups: dict[str, list[dict]] = defaultdict(list)
    qwen_cfg = config["models"]["qwen"]
    for sample_id, selection in manifest["reference_selection"].items():
        reference = private / selection["clip"]
        reference_text = (private / selection["text"]).read_text(encoding="utf-8").strip()
        identity = {"voice_sha256": sha256(reference.read_bytes()), "reference_text": reference_text}
        key = qwen_profile_key(identity, qwen_cfg)
        profile = private / "profiles" / "qwen" / f"{key}.pt"
        sidecar = profile.with_suffix(".json")
        saved = False
        if profile.is_file() and sidecar.is_file():
            metadata = json.loads(sidecar.read_text(encoding="utf-8"))
            saved = metadata.get("artifact_sha256") == sha256(profile.read_bytes())
        job_id = manifest.get("job_ids", {}).get(sample_id) or manifest.get("job_ids", {}).get(sample_id + "_corrected")
        outputs = {}
        rejected = bool(job_id and any(
            record.get("job_id") == job_id and record.get("model") == "qwen"
            and record.get("review_result") == "rejected" for record in records
        ))
        invalid = bool(job_id and any(
            record.get("job_id") == job_id and record.get("model") == "qwen"
            and record.get("review_result") == "invalid" for record in records
        ))
        if job_id:
            for model in ("qwen", "index"):
                matches = [record for record in records if record.get("job_id") == job_id
                           and record.get("model") == model
                           and record.get("status") in ("generated_pending_review", "accepted")
                           and record.get("review_result") not in ("rejected", "invalid")]
                for record in sorted(matches, key=lambda value: value.get("ended_at", ""), reverse=True):
                    wav = root / record["result_dir"] / "seg_001.wav"
                    if wav.is_file():
                        outputs[model] = wav
                        break
        for model, relative in selection.get("preview_outputs", {}).items():
            preview = private / relative
            if preview.is_file():
                outputs[model] = preview
        groups[selection.get("speaker_id", sample_id)].append({
            "id": sample_id, "name": selection.get("display_name", sample_id),
            "reference": reference, "start": selection["start_seconds"],
            "end": selection["end_seconds"], "profile_saved": saved,
            "outputs": outputs, "rejected": rejected, "invalid": invalid,
        })

    def safe(value: object) -> str:
        return html.escape(str(value), quote=True)

    def audio(path: Path) -> str:
        src = safe(Path(os.path.relpath(path, private)).as_posix())
        return f'<audio controls preload="none" src="{src}"></audio>'

    labels = manifest.get("speaker_names", {})
    cards = []
    for speaker_id, samples in groups.items():
        sections = []
        for sample in samples:
            if sample["invalid"]:
                state = '<span class="badge pending">测试无效 · 待重测</span>'
            elif sample["rejected"]:
                state = '<span class="badge pending">Qwen 生成未通过</span>'
            elif sample["profile_saved"]:
                state = '<span class="badge ready">Qwen 提示已保存 · 待验收</span>'
            else:
                state = '<span class="badge pending">Qwen 提示待构建</span>'
            previews = []
            for model, label in (("qwen", "Qwen 生成样例"), ("index", "IndexTTS 生成样例")):
                wav = sample["outputs"].get(model)
                player = audio(wav) if wav else '<span class="muted">待补测</span>'
                previews.append(f'<div class="preview"><div class="preview-title">{label}</div>{player}</div>')
            sections.append(
                f'<section class="sample"><div class="sample-head"><h3>{safe(sample["name"])}</h3>{state}</div>'
                f'<p class="meta">参考片段 {sample["start"]:g}–{sample["end"]:g} 秒</p>'
                f'<div class="preview"><div class="preview-title">原始参考声</div>{audio(sample["reference"])}</div>'
                + "".join(previews) + "</section>"
            )
        cards.append(f'<article class="speaker"><div class="speaker-head"><h2>{safe(labels.get(speaker_id, speaker_id))}</h2><span>{len(samples)} 份参考样本</span></div>'
                     + "".join(sections) + "</article>")
    speaker_count = len(groups)
    sample_count = sum(map(len, groups.values()))
    profile_count = sum(sample["profile_saved"] for group in groups.values() for sample in group)
    page = f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>本地音色库</title><style>
:root{{--bg:#f6f5f1;--ink:#1f2926;--sub:#6d7670;--line:#d9ddd6;--accent:#286a54;--card:#fff}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
main{{max-width:1080px;margin:auto;padding:48px 24px 80px}}h1{{font-size:clamp(32px,5vw,52px);letter-spacing:-.04em;margin:0 0 8px}}
.intro{{color:var(--sub);margin:0 0 30px}}.stats{{display:grid;grid-template-columns:repeat(3,1fr);gap:14px;margin-bottom:28px}}
.stat,.speaker{{background:var(--card);border:1px solid var(--line);border-radius:18px;box-shadow:0 8px 24px #243b2d0a}}
.stat{{padding:20px 24px}}.stat strong{{display:block;font-size:36px;line-height:1.1}}.stat span{{color:var(--sub);font-size:14px}}
.speaker{{margin:20px 0;padding:26px}}.speaker-head,.sample-head{{display:flex;justify-content:space-between;align-items:center;gap:12px}}
.speaker-head{{border-bottom:1px solid var(--line);padding-bottom:14px;margin-bottom:8px}}.speaker-head h2{{font-size:25px;margin:0}}.speaker-head span,.meta,.muted{{color:var(--sub);font-size:14px}}
.sample{{padding:18px 0;border-bottom:1px solid var(--line)}}.sample:last-child{{border-bottom:0;padding-bottom:0}}h3{{font-size:18px;margin:0}}
.badge{{border-radius:999px;padding:5px 10px;font-size:12px;white-space:nowrap}}.ready{{background:#e4f2ea;color:var(--accent)}}.pending{{background:#fff1d7;color:#8e621d}}
.meta{{margin:5px 0 14px}}.preview{{display:inline-flex;vertical-align:top;flex-direction:column;gap:7px;margin:0 14px 12px 0;min-width:225px}}
.preview-title{{font-size:13px;color:var(--sub)}}audio{{width:225px;height:36px}}footer{{color:var(--sub);font-size:13px;margin-top:32px}}
@media(max-width:640px){{main{{padding:28px 14px 54px}}.stats{{gap:8px}}.stat{{padding:14px}}.stat strong{{font-size:27px}}.speaker{{padding:18px}}.preview,audio{{width:100%}}.preview{{min-width:0}}}}
</style></head><body><main>
<h1>本地音色库</h1><p class="intro">按说话人整理的私有参考样本与可复用提示。黑猫 1 和黑猫 2 属于同一位说话人。</p>
<div class="stats"><div class="stat"><strong>{speaker_count}</strong><span>位说话人</span></div><div class="stat"><strong>{sample_count}</strong><span>份参考样本</span></div><div class="stat"><strong>{profile_count}</strong><span>份 Qwen 提示</span></div></div>
{''.join(cards)}
<footer>此页面由本机私有素材清单生成。参考音频、提示文件和生成音频均不提交 GitHub；换机器后恢复私有素材并运行 <code>tts-colab voices</code> 即可重建。</footer>
</main></body></html>'''
    target = private / "voices.html"
    target.write_text(page, encoding="utf-8")
    return target
