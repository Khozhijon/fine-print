import glob, os, sys
from faster_whisper import WhisperModel
m = WhisperModel("small.en", device="cpu", compute_type="int8", cpu_threads=3)
for f in sys.argv[1:]:
    print(os.path.basename(f), "|", " ".join(s.text.strip() for s in m.transcribe(f)[0]), flush=True)
