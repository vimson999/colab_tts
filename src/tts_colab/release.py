"""Export a pinned Qwen prompt bundle for the separate production skill."""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from .core import qwen_profile_key, sha256


def export_qwen_release(root: Path, config: dict, voice_ids: list[str], release_id: str,
                        destination: Path, status: str = 'testing') -> Path:
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9._-]{2,79}', release_id):
        raise ValueError('无效的 release_id')
    if status not in ('testing', 'ready'):
        raise ValueError('发布状态必须是 testing 或 ready')
    private = root / 'assets/private'
    manifest = json.loads((private / 'manifest.json').read_text(encoding='utf-8'))
    selections = manifest['reference_selection']
    model = config['models']['qwen']
    if not voice_ids or len(set(voice_ids)) != len(voice_ids):
        raise ValueError('至少选择一个不重复的音色 ID')
    if destination.exists() and any(destination.iterdir()):
        raise FileExistsError('发布目标目录非空')
    entries = {}
    copies = []
    for voice_id in voice_ids:
        if not re.fullmatch(r'[a-z][a-z0-9_-]{0,63}', voice_id) or voice_id not in selections:
            raise ValueError(f'未知音色 ID：{voice_id}')
        selection = selections[voice_id]
        if status == 'ready' and (selection.get('review_status') != 'ready' or not selection.get('reviewed_at')):
            raise ValueError(f'音色未完成人工试听验收：{voice_id}')
        reference = private / selection['clip']
        transcript = (private / selection['text']).read_text(encoding='utf-8').strip()
        ref_sha = sha256(reference.read_bytes())
        text_sha = sha256(transcript.encode())
        key = qwen_profile_key({'voice_sha256': ref_sha, 'reference_text': transcript}, model)
        prompt = private / 'profiles/qwen' / f'{key}.pt'
        sidecar = json.loads(prompt.with_suffix('.json').read_text(encoding='utf-8'))
        artifact_sha = sha256(prompt.read_bytes())
        for field, expected in [('artifact_sha256', artifact_sha), ('voice_sha256', ref_sha), ('reference_text_sha256', text_sha), ('model_repo', model['repo_id']), ('model_revision', model['revision']), ('package_version', model['package_version'])]:
            if sidecar.get(field) != expected:
                raise ValueError(f'音色提示校验失败：{voice_id}/{field}')
        copies.append((prompt, destination / 'prompts' / f'{voice_id}.pt'))
        entries[voice_id] = {'name': selection.get('display_name', voice_id), 'status': status,
                             'prompt': f'prompts/{voice_id}.pt', 'sha256': artifact_sha,
                             'reference_audio_sha256': ref_sha, 'reference_text_sha256': text_sha}
        if status == 'ready':
            entries[voice_id]['reviewed_at'] = selection['reviewed_at']
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'prompts').mkdir()
    for source, target in copies:
        shutil.copy2(source, target)
    release = {'schema_version': 1, 'release_id': release_id, 'status': status,
               'model': {'repo_id': model['repo_id'], 'revision': model['revision'],
                         'package_version': model['package_version'], 'gpu': model.get('preferred_gpu', 'T4')},
               'voices': entries}
    (destination / 'release.json').write_text(json.dumps(release, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    return destination
