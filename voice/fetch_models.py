"""Download the voice models into /models at image build time, so the service works offline."""
import os
import sys
import urllib.request
import zipfile
from pathlib import Path

from huggingface_hub import snapshot_download

M = Path(os.getenv("VOICE_MODELS", "/models"))
STT = sys.argv[1] if len(sys.argv) > 1 else "small.en"


def get(url: str, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    print("fetching", url, flush=True)
    urllib.request.urlretrieve(url, dest)


get("https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip", M / "vosk.zip")
with zipfile.ZipFile(M / "vosk.zip") as z:
    z.extractall(M)
(M / "vosk-model-small-en-us-0.15").rename(M / "vosk")
(M / "vosk.zip").unlink()

snapshot_download(f"Systran/faster-whisper-{STT}", local_dir=M / "whisper" / STT)

kokoro = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
for f in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin"):
    get(kokoro + f, M / "kokoro" / f)
