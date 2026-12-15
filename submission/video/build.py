"""Assemble demo.mp4: real UI captures, real Sentry screenshots, synthetic narration. Needs pillow + ffmpeg."""
import os, re, subprocess, sys, wave
from PIL import Image, ImageDraw, ImageFont
H = os.path.dirname(os.path.abspath(__file__)); W_, H_, BAR, FPS = 1920, 1080, 120, 30
VH = H_ - BAR; CREAM, INK, SOFT = (243,242,237), (28,26,23), (111,106,97)
GREEN, RED, AMBER, PINK = (23,102,58), (163,39,31), (138,90,0), (236,40,120)
def font(kind, size):
    path, idx = {"serif": ("/System/Library/Fonts/Supplemental/Georgia Bold.ttf", 0), "quote": ("/System/Library/Fonts/Supplemental/Georgia.ttf", 0),
                 "sans": ("/System/Library/Fonts/HelveticaNeue.ttc", 0), "bold": ("/System/Library/Fonts/HelveticaNeue.ttc", 1),
                 "mono": ("/System/Library/Fonts/Menlo.ttc", 0)}[kind]
    return ImageFont.truetype(path, size, index=idx)
def ease(x): x = max(0., min(1., x)); return x*x*(3-2*x)
def ui(first):
    im = Image.new("RGB", (1600, 1500), CREAM)
    for k, (x, y) in enumerate([(0,0),(800,0),(0,750),(800,750)]):
        im.paste(Image.open(f"{H}/work/ui/{first+k:02d}.png").convert("RGB"), (x, y))
    page = Image.new("RGB", (W_, 1500), CREAM); page.paste(im.crop((0,0,1140,1500)), (390, 0)); return page
def shot(name):
    d = f"{H}/../screenshots/"; f = [x for x in os.listdir(d) if x.startswith(name)][0]
    return Image.open(d+f).convert("RGB")
def cam(img, cx, cy, w):  # w = width of the view in source pixels
    h = w*VH/W_; x = min(max(cx-w/2, 0), img.width-w); y = min(max(cy-h/2, 0), max(img.height-h, 0))
    return img.resize((W_, VH), Image.LANCZOS, box=(x, y, x+w, min(y+h, img.height))), (x, y, W_/w)
def interp(keys, t):
    for (t0, *a), (t1, *b) in zip(keys, keys[1:]):
        if t <= t1: e = ease((t-t0)/(t1-t0)) if t1 > t0 else 1; return [p+(q-p)*e for p, q in zip(a, b)]
    return list(keys[-1][1:])
def view(img, keys, boxes=()):
    def draw(t):
        fr, (x, y, s) = cam(img, *interp(keys, t)); d = ImageDraw.Draw(fr)
        for t0, t1, (a, b, c, e) in boxes:
            if t0 <= t <= t1: d.rounded_rectangle([(a-x)*s, (b-y)*s, (c-x)*s, (e-y)*s], 12, outline=PINK, width=6)
        return fr
    return draw
def fade(base, layer, a): return Image.blend(base, layer, ease(a))
def quotes(t):
    fr = Image.new("RGB", (W_, VH), CREAM); d = ImageDraw.Draw(fr)
    d.text((160, 110), "Can I even apply?", font=font("serif", 110), fill=INK)
    d.text((166, 250), "Three real internship postings, three different sentences", font=font("sans", 40), fill=SOFT)
    for k, (q, c) in enumerate([("“…is required (CPT/OPT is accepted)”", GREEN), ("“Must be a U.S. Person due to required access…”", RED),
                                ("“Must be authorized to work in the United States”", AMBER)]):
        lay = fr.copy(); e = ImageDraw.Draw(lay); y = 370+k*175
        e.rounded_rectangle([160, y, 1760, y+140], 20, fill=(255,255,255), outline=(228,223,212), width=2); e.rectangle([160, y+14, 170, y+126], fill=c)
        e.text((215, y+42), q, font=font("quote", 50), fill=c); fr = fade(fr, lay, (t-(.04+.15*k))/.07)
    return fr
A, S, K = ui(1), ui(5), ui(9)
for im_, h in ((A, 1060), (S, 1060)): im_.paste(CREAM, (0, 866+14, W_, 1500))   # follow-up box is empty here
def answers(t):
    if t < .33: return cam(A, 960, 0, W_)[0]
    if t < .40: return fade(cam(A, 960, 0, W_)[0], cam(S, 960, 0, W_)[0], (t-.33)/.07)
    if t < .56: return cam(S, 960, 0, W_)[0]
    if t < .62: return fade(cam(S, 960, 0, W_)[0], cam(K, 960, 0, W_)[0], (t-.56)/.06)
    return cam(K, 960, 480+420*ease((t-.72)/.14), W_)[0]
def pin(t):
    fr = Image.new("RGB", (W_, VH), CREAM); d = ImageDraw.Draw(fr); m = font("mono", 40)
    d.text((160, 120), "Fetch the link the user gave", font=font("serif", 84), fill=INK)
    for y, lab, a, b, c, col in [(330, "the model typed", "…/", "andurlindustries", "/jobs/5269977007", RED), (520, "the tool fetched", "…/", "andurilindustries", "/jobs/5269977007", GREEN)]:
        d.text((166, y), lab, font=font("sans", 34), fill=SOFT); x = 160
        for s, f in ((a, INK), (b, col), (c, INK)): d.text((x, y+52), s, font=m, fill=f); x += d.textlength(s, font=m)
    d.text((166, 730), "fineprint.url_repaired = true", font=font("mono", 36), fill=SOFT); return fr
def end(t):
    fr = Image.new("RGB", (W_, VH), CREAM); d = ImageDraw.Draw(fr)
    d.text((160, 130), "Fine Print", font=font("serif", 130), fill=INK)
    d.text((166, 330), "Did the evidence reach the model?", font=font("quote", 60), fill=AMBER)
    d.rounded_rectangle([160, 440, 1290, 540], 16, fill=(255,255,255), outline=(228,223,212), width=2)
    d.text((195, 466), "fineprint.clause_reached_model = false", font=font("mono", 42), fill=RED)
    d.text((166, 630), "github.com/Khozhijon/fine-print", font=font("bold", 44), fill=INK)
    d.text((166, 760), "Answers are recorded from real runs. Narration is a synthetic voice (Chatterbox).", font=font("sans", 32), fill=SOFT)
    d.text((166, 808), "Built with an AI pair-programmer (Claude Code). Not legal advice.", font=font("sans", 32), fill=SOFT); return fr
s1, s2, s3, s4, s5 = (shot(f"0{n}") for n in range(1, 6))
trace = view(s2, [(0,860,400,1180),(1,860,400,1180)])
table = view(s3, [(0,728,364,1456),(.36,728,364,1456),(.45,1028,600,860),(1,1028,600,860)], [(.45,.66,(618,675,1440,720)),(.66,1,(618,577,1440,621))])
def board(t): return trace(t) if t < .24 else fade(trace(t), table(t), (t-.24)/.03) if t < .27 else table(t)
SC = [("1product", quotes, "Every internship posting hides the answer in a different sentence"),
 ("2answers", answers, "APPLY, SKIP or ASK, with the exact sentence it rests on"),
 ("3score", view(s4, [(0,728,364,1456),(.08,728,364,1456),(.3,664,322,800),(1,664,322,800)]), "Every run traced in Sentry. Improved version: 18 of 18 test postings"),
 ("4typo", view(s5, [(0,728,364,1456),(.12,728,364,1456),(.28,800,430,1080),(1,800,430,1080)], [(.14,.50,(290,420,1425,452)),(.50,.76,(290,455,1425,487)),(.76,1,(290,420,1425,452))]), "The model misspelled the link: 7 failed tool calls that accuracy never showed"),
 ("5pin", pin, "Fix: the tool ignores the model’s spelling"),
 ("6clause", view(s1, [(0,728,364,1456),(.15,728,364,1456),(.27,640,480,1130),(.50,640,480,1130),(.62,1180,560,860),(1,1180,560,860)], [(.10,.46,(280,328,974,805)),(.60,1,(996,560,1412,668))]), "Baseline: five fetches, 2.5 minutes, wrong answer. The deciding sentence was cut off"),
 ("7board", board, lambda t: "Same posting, fixed: 10 s instead of 2.5 min, right answer" if t < .255 else
  "120B model, 18 test + 24 held-out postings, one run each. Held-out: both versions 24/24"),
 ("8end", end, "One attribute on your tool span. One conversation from a run that passed.")]
def secs(p): w = wave.open(p); return w.getnframes()/w.getframerate()
GAP = .7
def bar(fr, cap):
    out = Image.new("RGB", (W_, H_), INK); out.paste(fr, (0, 0)); d = ImageDraw.Draw(out); f = font("bold", 42)
    while d.textlength(cap, font=f) > W_-120: f = font("bold", f.size-1)
    d.text((W_/2, VH+BAR/2), cap, font=f, fill=(255,255,255), anchor="mm"); return out
def ts(x): return "%02d:%02d:%02d,%03d" % (x//3600, x%3600//60, x%60, x%1*1000)
if sys.argv[1:] == ["stills"]:
    for n, fn, cap in SC:
        for t in (.05, .2, .55, .95): bar(fn(t), cap(t) if callable(cap) else cap).resize((960,540)).save(f"{H}/work/still-{n}-{int(t*100)}.png")
    sys.exit()
v = subprocess.Popen(["ffmpeg","-y","-loglevel","error","-f","rawvideo","-pix_fmt","rgb24","-s",f"{W_}x{H_}","-r",str(FPS),"-i","-","-c:v","libx264","-preset","medium","-crf","18","-threads","3","-pix_fmt","yuv420p",f"{H}/work/v.mp4"], stdin=subprocess.PIPE)
start, srt, filt, inp, n = 0., [], [], [], 0
for k, (name, fn, cap) in enumerate(SC):
    d = secs(f"{H}/nar/{name}.wav"); N = round((d+GAP)*FPS); last = None
    for i in range(N):
        t = min(1, i/FPS/d); v.stdin.write(bar(fn(t), cap(t) if callable(cap) else cap).tobytes())
    inp += ["-i", f"{H}/nar/{name}.wav"]; filt.append(f"[{k}:a]aresample=48000,adelay={int(start*1000)+200}:all=1[a{k}]")
    txt = open(f"{H}/nar/{name}.txt").read().strip().replace("F one", "F-1"); parts = re.split(r"(?<=[.:?])\s+", txt); tot = sum(map(len, parts)); p = start+.2
    for s in parts: q = p+d*len(s)/tot; srt.append(f"{len(srt)+1}\n{ts(p)} --> {ts(q)}\n{s}\n"); p = q
    start += N/FPS; print(name, "%.1f" % start, flush=True)
v.stdin.close(); v.wait()
mix = ";".join(filt)+";"+"".join(f"[a{k}]" for k in range(len(SC)))+f"amix=inputs={len(SC)}:normalize=0,loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000[a]"
subprocess.run(["ffmpeg","-y","-loglevel","error",*inp,"-i",f"{H}/work/v.mp4","-filter_complex",mix,"-map",f"{len(SC)}:v","-map","[a]","-c:v","copy","-c:a","aac","-b:a","192k","-movflags","+faststart",f"{H}/fine-print-demo.mp4"], check=True)
open(f"{H}/fine-print-demo.srt","w").write("\n".join(srt))
