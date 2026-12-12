import io
import json
import contextlib
import tempfile
import unittest
import wave
import zipfile
from pathlib import Path
from unittest.mock import patch

from tts_colab.colab import run_job
from tts_colab.core import (pack_private_assets, prepare_job, read_manifest,
                            restore_private_assets, resume_package, sha256)
from tts_colab.cli import main as cli_main


def wav_bytes() -> bytes:
    stream = io.BytesIO()
    with wave.open(stream, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16000)
        audio.writeframes(b"\x00\x00" * 16000)
    return stream.getvalue()


class WorkflowTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        text = self.root / "text.txt"
        voice = self.root / "voice.wav"
        text.write_text("第一段。\n\n第二段。", encoding="utf-8")
        voice.write_bytes(wav_bytes())
        self.package = prepare_job(text, voice, "这是参考音频。", self.root / ".cache")
        self.config = {"models": {"qwen": {"repo_id": "Qwen/test", "revision": "abc", "package_version": "0.1.1"}}}

    def tearDown(self):
        self.tmp.cleanup()

    def test_reference_text_file_path_is_rejected(self):
        reference_text_file = self.root / "reference.txt"
        reference_text_file.write_text("这是参考音频。", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "--reference-text-file"):
            prepare_job(self.root / "text.txt", self.root / "voice.wav",
                        str(reference_text_file), self.root / ".cache")

    def fake_command(self, calls, fail_exec=False):
        def command(args, log_path=None, echo=True, timeout_seconds=300):
            calls.append(args)
            if args[1] == "exec" and args[-1].endswith("launch.py"):
                return "TTS_LAUNCHED 123"
            if args[1] == "exec" and args[-1].endswith("poll.py"):
                return "TTS_STATUS: failed" if fail_exec else "TTS_STATUS: success"
            if args[1] == "download":
                destination = Path(args[-1])
                manifest = read_manifest(self.package)
                with zipfile.ZipFile(destination, "w") as z:
                    z.writestr("result.json", json.dumps({"job_id": manifest["job_id"], "model": "qwen",
                                                           "model_revision": "abc", "audio_seconds": 2,
                                                           "gpu_actual": "T4", "timings_seconds": {"inference": 1}}))
                    z.writestr("voice_prompt.pt", b"test prompt artifact")
                    segments = manifest["segments"][:1] if fail_exec else manifest["segments"]
                    for segment in segments:
                        z.writestr(f"segments/{segment['id']}.wav", wav_bytes())
            return "ok"
        return command

    def test_run_records_cost_and_releases_session(self):
        calls = []
        with patch("tts_colab.colab.command", side_effect=self.fake_command(calls)), \
             patch("tts_colab.colab.sleep"), \
             patch("tts_colab.colab.usage", side_effect=[(100.0, 0.0, 0, "before"),
                                                        (100.0, 1.2, 1, "active"),
                                                        (97.5, 0.0, 0, "after")]):
            ledger = run_job(self.root, self.config, self.package, "qwen", "T4")
        record = json.loads(ledger.read_text())
        self.assertEqual(record["cu_used_observed"], 2.5)
        self.assertEqual(record["cu_usage_rate_per_hour"], 1.2)
        self.assertEqual(record["status"], "generated_pending_review")
        self.assertTrue(record["qwen_profile_saved"])
        self.assertNotIn("cu_balance_before", record)
        self.assertIn("stop", [c[1] for c in calls])
        self.assertEqual(len(list((self.root / "outbox").rglob("*.wav"))), 2)

    def test_second_qwen_run_uses_saved_profile_without_reference_audio_upload(self):
        calls = []
        usage_samples = [(100.0, 0.0, 0, "before"), (100.0, 1.2, 1, "active"),
                         (99.9, 0.0, 0, "after")]
        with patch("tts_colab.colab.command", side_effect=self.fake_command(calls)), \
             patch("tts_colab.colab.sleep"), \
             patch("tts_colab.colab.usage", side_effect=usage_samples * 2):
            run_job(self.root, self.config, self.package, "qwen", "T4")
            ledger = run_job(self.root, self.config, self.package, "qwen", "T4")
        record = json.loads(ledger.read_text())
        self.assertTrue(record["qwen_profile_reused"])
        uploaded = [Path(call[4]) for call in calls if call[1] == "upload" and call[5] == "/content/tts_job.zip"]
        self.assertEqual(len(uploaded), 2)
        with zipfile.ZipFile(uploaded[1]) as archive:
            self.assertIn("voice_prompt.pt", archive.namelist())
            self.assertNotIn("reference.wav", archive.namelist())

    def test_failed_run_still_records_cost_and_stops(self):
        calls = []
        with patch("tts_colab.colab.command", side_effect=self.fake_command(calls, fail_exec=True)), \
             patch("tts_colab.colab.sleep"), \
             patch("tts_colab.colab.usage", side_effect=[(100.0, 0.0, 0, "before"),
                                                        (100.0, 1.2, 1, "active"),
                                                        (99.0, 0.0, 0, "after")]):
            with self.assertRaisesRegex(RuntimeError, "Colab 推理进程失败"):
                run_job(self.root, self.config, self.package, "qwen", "T4")
        ledger = next((self.root / "ledger" / "runs").glob("*.json"))
        record = json.loads(ledger.read_text())
        self.assertEqual(record["cu_used_observed"], 1.0)
        self.assertEqual(record["status"], "partial")
        self.assertEqual(len(record["completed_segments"]), 1)
        self.assertIn("stop", [c[1] for c in calls])

    def test_resume_package_carries_only_matching_model_segments(self):
        manifest = read_manifest(self.package)
        previous = self.root / "previous.zip"
        with zipfile.ZipFile(previous, "w") as z:
            z.writestr("result.json", json.dumps({"job_id": manifest["job_id"], "model": "qwen",
                                                   "model_revision": "abc"}))
            z.writestr("segments/seg_001.wav", wav_bytes())
        resumed = resume_package(self.package, previous, self.root / "resumed.zip", "qwen", "abc")
        with zipfile.ZipFile(resumed) as z:
            self.assertIn("completed/seg_001.wav", z.namelist())
        with self.assertRaisesRegex(ValueError, "模型或版本不一致"):
            resume_package(self.package, previous, self.root / "bad.zip", "index", "abc")

    def test_report_includes_failed_run_cost(self):
        ledger_dir = self.root / "ledger" / "runs"
        ledger_dir.mkdir(parents=True)
        (ledger_dir / "ok.json").write_text(json.dumps({
            "model": "qwen", "status": "accepted", "audio_minutes_accepted": 2.0,
            "cu_used_observed": 1.0,
        }))
        (ledger_dir / "failed.json").write_text(json.dumps({
            "model": "qwen", "status": "failed", "audio_minutes_accepted": None,
            "cu_used_observed": 0.5,
        }))
        output = io.StringIO()
        with patch("tts_colab.cli.ROOT", self.root), patch("sys.argv", ["tts-colab", "report"]), \
             contextlib.redirect_stdout(output):
            cli_main()
        self.assertIn("1.50 CU（含失败运行）", output.getvalue())
        self.assertIn("0.750 CU/合格分钟", output.getvalue())

    def test_private_assets_archive_roundtrip_and_integrity(self):
        source = self.root / "assets" / "private"
        source.mkdir(parents=True)
        (source / "originals").mkdir()
        (source / "originals" / "voice.wav").write_bytes(wav_bytes())
        (source / "manifest.json").write_text(json.dumps({
            "source_assets": [{"path": "originals/voice.wav",
                               "sha256": sha256(wav_bytes())}]}))
        archive = pack_private_assets(source, self.root / "backup.zip")
        recovered = self.root / "recovered"
        restore_private_assets(archive, recovered)
        self.assertEqual((recovered / "originals" / "voice.wav").read_bytes(), wav_bytes())
        (recovered / "originals" / "voice.wav").write_bytes(b"wrong")
        with self.assertRaisesRegex(ValueError, "不一致"):
            restore_private_assets(archive, recovered)


if __name__ == "__main__":
    unittest.main()
