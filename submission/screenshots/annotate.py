"""Make the readable versions of the Sentry screenshots used in the write-up.

Each output is the original screenshot cropped to the Sentry panel, with a red box on the part the
text talks about and that same part enlarged underneath. Nothing inside a screenshot is edited:
the only things added are the heading, the red boxes and the enlarged copy. The untouched originals
stay next to these files. Usage: python submission/screenshots/annotate.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent
W, PAD, RED, INK, PAPER = 1600, 28, (214, 40, 40), (28, 26, 23), (250, 247, 240)
BOLD = "/System/Library/Fonts/Supplemental/Georgia Bold.ttf"
PLAIN = "/System/Library/Fonts/Supplemental/Georgia.ttf"


def font(size, bold=True):
    return ImageFont.truetype(BOLD if bold else PLAIN, size)


def wrap(draw, text, f, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if draw.textlength(trial, font=f) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + [line]


def make(source, out, heading, crop, boxes=(), zoom=None, note="Enlarged from the red box above", cap=3.2):
    src = Image.open(HERE / source).convert("RGB")
    crops = crop if isinstance(crop[0], (tuple, list)) else [crop]  # several crops are stacked
    pieces, top = [], 0
    for x0, y0, x1, y1 in crops:
        scale = (W - 2 * PAD) / (x1 - x0)
        piece = src.crop((x0, y0, x1, y1)).resize((W - 2 * PAD, round((y1 - y0) * scale)), Image.LANCZOS)
        d = ImageDraw.Draw(piece)
        for bx0, by0, bx1, by1 in boxes:
            if y0 <= by0 and by1 <= y1:
                d.rectangle([(bx0 - x0) * scale, (by0 - y0) * scale, (bx1 - x0) * scale, (by1 - y0) * scale],
                            outline=RED, width=5)
        pieces.append((piece, top))
        top += piece.height + 6
    main = Image.new("RGB", (W - 2 * PAD, top - 6), (200, 196, 186))
    for piece, y in pieces:
        main.paste(piece, (0, y))
    parts = []
    if zoom:
        zx0, zy0, zx1, zy1 = zoom
        zscale = min((W - 2 * PAD - 10) / (zx1 - zx0), cap)
        z = src.crop(zoom).resize((round((zx1 - zx0) * zscale), round((zy1 - zy0) * zscale)), Image.LANCZOS)
        framed = Image.new("RGB", (z.width + 10, z.height + 10), RED)
        framed.paste(z, (5, 5))
        parts.append(framed)
    probe = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    hf, nf = font(46), font(24, bold=False)
    lines = wrap(probe, heading, hf, W - 2 * PAD)
    head_h = PAD + len(lines) * 58 + 14
    height = head_h + main.height + PAD + sum(p.height + 44 + PAD for p in parts)
    page = Image.new("RGB", (W, height), PAPER)
    draw = ImageDraw.Draw(page)
    for i, line in enumerate(lines):
        draw.text((PAD, PAD + i * 58), line, font=hf, fill=INK)
    page.paste(main, (PAD, head_h))
    draw.rectangle([PAD - 1, head_h - 1, PAD + main.width, head_h + main.height], outline=(200, 196, 186))
    y = head_h + main.height + PAD
    for p in parts:
        draw.text((PAD, y), note, font=nf, fill=INK)
        page.paste(p, (PAD, y + 40))
        y += p.height + 44 + PAD
    page.save(HERE / out, quality=92)
    print(out, page.size)


if __name__ == "__main__":
    make("05-conversation-model-misspells-url-then-follow-up.jpg", "z05-misspelled-link-in-a-passing-run.jpg",
         "A passing run. The model retypes the link wrong, then notices.",
         (270, 250, 1440, 558), boxes=[(288, 424, 1112, 484)], zoom=(636, 462, 1000, 482),
         note="Enlarged: the model's own note on the two spellings")
    make("01-hero-loop-and-clause-never-reached-120b.jpg", "z01-five-fetches-sentence-never-sent.jpg",
         "First version: five fetches, and the deciding sentence never arrived.",
         (270, 55, 1450, 815), boxes=[(1138, 62, 1444, 86), (998, 560, 1414, 668)], zoom=(998, 582, 1270, 668),
         cap=5)
    make("02-same-posting-all-fixes-12-spans-120b.jpg", "z02-same-posting-after-the-fixes.jpg",
         "The same posting after three fixes: 12 spans, 10 seconds.",
         (270, 55, 1445, 570), boxes=[(1150, 62, 1444, 86)])
    make("06-which-schema-causes-the-typo.jpg", "z06-misspelled-links-by-schema.jpg",
         "Misspelled links, of 18 each: clause 17, 15, 10. verdict 2.",
         [(598, 55, 1392, 104), (610, 470, 1392, 752)], boxes=[(626, 556, 1380, 746)])
    make("03-sentry-as-eval-board-variant-by-correct.jpg", "z03-scoreboard-in-sentry.jpg",
         "The scoreboard in Sentry: 42 right against 40.",
         [(598, 55, 1445, 128), (610, 492, 1445, 725)], boxes=[(620, 576, 1438, 720)])
    make("04-sentry-agents-overview-cost-runs-conversations.jpg", "z04-agents-page-cost-runs-tools.jpg",
         "Sentry's Agents page: cost per model, agent runs, tool calls.",
         (270, 115, 1445, 525))
    make("07-unselected-probe-misspelled-by-schema-and-company.jpg", "z07-all-postings-by-field-and-company.jpg",
         "Rename: 5 Anduril links each. Scale AI: 1 under every name.",
         [(14, 0, 1242, 106), (20, 512, 1236, 936)], boxes=[(26, 578, 1230, 714)])
    make("10-controls-rename-against-unrelated-edits.jpg", "z10-control-rename-against-other-edits.jpg",
         "Control: with clause, Anduril's link broke 10 times of 10.",
         [(14, 0, 1242, 106), (20, 655, 1236, 936)], boxes=[(26, 720, 1230, 786)])
    make("08-failed-fetch-posting-calls-by-version.jpg", "z08-failed-tool-calls-by-version.jpg",
         "Failed fetch_posting calls: nine, all in the version with the rename.",
         [(552, 55, 1560, 96), (552, 440, 1560, 570)], boxes=[(590, 524, 1552, 566)])
    make("09-after-pin-url-repaired-on-the-tool-span.jpg", "z09-after-all-four-fixes.jpg",
         "All four fixes: 6 spans, and the tool repairs the misspelled link.",
         (262, 55, 1425, 725), boxes=[(1160, 60, 1422, 84), (980, 540, 1395, 720)], zoom=(981, 560, 1360, 718),
         cap=4)
