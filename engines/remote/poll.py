"""Short Colab kernel cell: report worker state without waiting for the model."""
from pathlib import Path

status_file = Path("/content/tts_status.txt")
log_file = Path("/content/tts_worker.log")
pid_file = Path("/content/tts_worker.pid")
status = (status_file.read_text().strip() if status_file.exists()
          else "running" if pid_file.exists() else "not_started")
print("TTS_STATUS:", status, flush=True)
if log_file.exists():
    print(log_file.read_text(errors="replace")[-1200:], flush=True)
