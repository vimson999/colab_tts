"""Short Colab kernel cell: launch the long worker outside the websocket request."""
import os
import subprocess
import sys
from pathlib import Path

status = Path("/content/tts_status.txt")
status.unlink(missing_ok=True)
wrapper = """
import runpy, traceback
from pathlib import Path
status = Path('/content/tts_status.txt')
try:
    runpy.run_path('/content/tts_worker.py', run_name='__main__')
except BaseException:
    traceback.print_exc()
    status.write_text('failed')
else:
    status.write_text('success')
"""
log = open("/content/tts_worker.log", "w", buffering=1)
process = subprocess.Popen([sys.executable, "-u", "-c", wrapper], stdout=log,
                           stderr=subprocess.STDOUT, env=os.environ.copy(),
                           cwd="/content", start_new_session=True)
Path("/content/tts_worker.pid").write_text(str(process.pid))
print("TTS_LAUNCHED", process.pid, flush=True)
