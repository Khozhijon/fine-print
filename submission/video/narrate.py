# Narration: Chatterbox (Resemble AI, MIT licence), built-in default voice, CPU. No voice cloning.
import glob, os, re, sys, torch, soundfile as sf
torch.set_num_threads(3); torch.manual_seed(7)
from chatterbox.tts import ChatterboxTTS
H = os.path.join(os.path.dirname(os.path.abspath(__file__)), "nar")
m = ChatterboxTTS.from_pretrained(device="cpu")
for t in sorted(glob.glob(H + "/*.txt")):
    out = t[:-4] + ".wav"
    if os.path.exists(out) and len(sys.argv) == 1: continue
    if len(sys.argv) > 1 and os.path.basename(t)[:-4] not in sys.argv[1:]: continue
    parts = [p.strip() for p in re.split(r"(?<=[.:?])\s+", open(t).read()) if p.strip()]
    gap = torch.zeros(1, int(m.sr * 0.28)); ch = []
    for p in parts: ch += [m.generate(p), gap]
    w = torch.cat(ch[:-1], 1)
    sf.write(out, w[0].numpy(), m.sr, subtype="PCM_16")
    print(os.path.basename(out), "%.1f" % (w.shape[1] / m.sr), flush=True)
