#!/usr/bin/env python3
"""Box Score Trivia long-form renderer (free: Pillow + ffmpeg + optional Piper TTS).

Usage: python3 render.py episode.json out.mp4
Env:   PIPER_MODEL=/path/voice.onnx  (if unset, narration is replaced by silence of estimated length)
       COUNTDOWN=8                   (seconds per question)
"""
import json, math, os, shutil, struct, subprocess, sys, tempfile, wave
from PIL import Image, ImageDraw, ImageFont, ImageFilter

W, H = 1920, 1080
SR = 22050
HERE = os.path.dirname(os.path.abspath(__file__))
F = lambda name, size: ImageFont.truetype(os.path.join(HERE, 'fonts', name), size)
ANTON = lambda s: F('Anton-Regular.ttf', s)
XB = lambda s: F('Inter-ExtraBold.otf', s)
BOLD = lambda s: F('Inter-Bold.otf', s)
SEMI = lambda s: F('Inter-SemiBold.otf', s)

def hx(h): h = h.lstrip('#'); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))
def lum(c): return 0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2]
def shade(c, f): return tuple(max(0, min(255, int(v * f))) for v in c)

# Same colors as each sport's theme on boxscoretrivia.com: (background, accent, text, texture)
THEMES = {
    'nfl':    ('#0B3D2E', '#F5B700', '#FFFFFF', 'field'),
    'nba':    ('#A8410C', '#FFE3A3', '#FFFFFF', 'court'),
    'mlb':    ('#0C2340', '#E31937', '#FFFFFF', 'diamond'),
    'nhl':    ('#DCEFFA', '#0A5FA8', '#0B2545', 'rink'),
    'soccer': ('#0A0A0A', '#C6FF00', '#FFFFFF', 'pitch'),
    'cfb':    ('#0021A5', '#FA4616', '#FFFFFF', 'field'),
    'golf':   ('#1E6B45', '#F4E9C9', '#FFFFFF', 'green'),
    'mix':    ('#1B1F27', '#F5B700', '#FFFFFF', 'diamond'),
}
RIGHT, RED = (46, 184, 92), (235, 90, 70)
T = {}
def set_theme(key):
    global _bg
    bg, ac, tx, tex = THEMES.get(key, THEMES['mix'])
    bg, ac, tx = hx(bg), hx(ac), hx(tx)
    light = lum(bg) > 150
    ink = (0, 0, 0) if light else (255, 255, 255)
    T.update(dict(
        top=shade(bg, 1.05) if light else shade(bg, 1.35), bot=shade(bg, 0.86) if light else shade(bg, 0.55),
        accent=ac, text=tx, dim=tuple(int(tx[i] * 0.6 + bg[i] * 0.4) for i in range(3)),
        box=(*ink, 20 if light else 26), edge=(*ink, 50 if light else 60), faint=(*ink, 10 if light else 12),
        badge_txt=(255, 255, 255) if lum(ac) < 140 else shade(bg, 0.6),
        wrong=tuple(int(tx[i] * 0.45 + bg[i] * 0.55) for i in range(3)), texture=tex, light=light, ink=ink,
        low=tx if (ac[0] > 200 and ac[1] < 120) else RED))
    _bg = None

COUNTDOWN = int(os.environ.get('COUNTDOWN', '8'))
LETTERS = 'ABCD'

# ---------- drawing helpers ----------
_bg = None
def background():
    global _bg
    if _bg is None:
        img = Image.new('RGB', (W, H)); d = ImageDraw.Draw(img)
        a, b = T['top'], T['bot']
        for y in range(H):
            t = y / H
            d.line([(0, y), (W, y)], fill=tuple(int(a[i] + (b[i] - a[i]) * t) for i in range(3)))
        o = ImageDraw.Draw(img, 'RGBA'); c = (*T['ink'], 20); ca = (*T['accent'], 45); tex = T['texture']
        if tex == 'diamond':
            cx, cy, r = W // 2, H + 260, 900
            o.polygon([(cx, cy - r), (cx + r, cy), (cx, cy + r), (cx - r, cy)], outline=c, width=6)
        elif tex == 'field':
            for x in range(160, W, 200): o.line([(x, 0), (x, H)], fill=c, width=4)
        elif tex == 'court':
            o.arc((W // 2 - 700, H - 420, W // 2 + 700, H + 980), 180, 360, fill=c, width=6)
            o.ellipse((W // 2 - 240, -240, W // 2 + 240, 240), outline=c, width=6)
        elif tex == 'rink':
            o.line([(W // 2, 0), (W // 2, H)], fill=ca, width=8)
            o.ellipse((W // 2 - 300, H // 2 - 300, W // 2 + 300, H // 2 + 300), outline=ca, width=6)
        elif tex == 'pitch':
            o.line([(W // 2, 0), (W // 2, H)], fill=c, width=5)
            o.ellipse((W // 2 - 260, H // 2 - 260, W // 2 + 260, H // 2 + 260), outline=c, width=5)
        elif tex == 'green':
            for r in range(300, 1500, 260): o.ellipse((W // 2 - r, H - r // 3, W // 2 + r, H + r), outline=c, width=4)
        _bg = img
    return _bg.copy()

def wrap(d, text, font, maxw):
    words, lines, cur = text.split(), [], ''
    for w in words:
        t = (cur + ' ' + w).strip()
        if d.textlength(t, font=font) <= maxw: cur = t
        else:
            if cur: lines.append(cur)
            cur = w
    if cur: lines.append(cur)
    return lines

def fit_text(d, text, maker, maxw, maxlines, start, minsize=40):
    s = start
    while s > minsize:
        f = maker(s); lines = wrap(d, text, f, maxw)
        if len(lines) <= maxlines: return f, lines
        s -= 4
    f = maker(minsize); return f, wrap(d, text, f, maxw)

def centered(d, y, lines, font, fill, spacing=1.18):
    lh = font.size * spacing
    for i, ln in enumerate(lines):
        d.text((W / 2, y + i * lh), ln, font=font, fill=fill, anchor='ma')
    return y + len(lines) * lh

def header(d, ep, label):
    d.text((70, 52), 'BOX SCORE TRIVIA', font=ANTON(46), fill=T['accent'])
    d.text((70, 112), 'Play free daily games: boxscoretrivia.com', font=SEMI(26), fill=T['dim'])
    d.text((W - 70, 52), ep['title'].upper(), font=ANTON(46), fill=T['text'], anchor='ra')
    if label:
        d.text((W / 2, 58), label, font=BOLD(34), fill=T['dim'], anchor='ma')

def rrect(d, box, fill, outline=None, width=3, r=26):
    d.rounded_rectangle(box, r, fill=fill, outline=outline, width=width)

def choice_boxes(img, q, state, answer):
    d = ImageDraw.Draw(img, 'RGBA')
    bw, bh, gx, gy = 820, 150, 60, 40
    x0 = (W - (2 * bw + gx)) / 2; y0 = 560
    for i, c in enumerate(q['choices']):
        x = x0 + (i % 2) * (bw + gx); y = y0 + (i // 2) * (bh + gy)
        correct = c == answer
        if state == 'reveal' and correct:
            fill, edge, tcol, bcol, btxt = (*RIGHT, 255), (255, 255, 255, 230), (255, 255, 255), (255, 255, 255), RIGHT
        elif state == 'reveal':
            fill, edge, tcol, bcol, btxt = T['faint'], (*T['ink'], 30), T['wrong'], (*T['ink'], 40), T['wrong']
        else:
            fill, edge, tcol, bcol, btxt = T['box'], T['edge'], T['text'], T['accent'], T['badge_txt']
        rrect(d, (x, y, x + bw, y + bh), fill, edge)
        d.ellipse((x + 28, y + bh / 2 - 42, x + 112, y + bh / 2 + 42), fill=bcol)
        d.text((x + 70, y + bh / 2), LETTERS[i], font=XB(46), fill=btxt, anchor='mm')
        f, lines = fit_text(d, c, BOLD, bw - 170, 2, 52, 30)
        lh = f.size * 1.12; ty = y + bh / 2 - (len(lines) * lh) / 2 + lh / 2
        for j, ln in enumerate(lines):
            d.text((x + 140, ty + j * lh), ln, font=f, fill=tcol, anchor='lm')

def question_card(ep, n, total, q, state='ask', secs=None):
    img = background(); d = ImageDraw.Draw(img, 'RGBA')
    header(d, ep, f'QUESTION {n} OF {total}')
    f, lines = fit_text(d, q['q'], XB, 1640, 3, 76, 48)
    centered(d, 200 if len(lines) == 3 else 240, lines, f, T['text'])
    choice_boxes(img, q, state, q['answer'])
    d = ImageDraw.Draw(img, 'RGBA')
    if state == 'count':
        # countdown dial + bar
        frac = secs / COUNTDOWN
        d.rounded_rectangle((260, 985, W - 260, 1009), 12, fill=(*T['ink'], 30))
        if frac > 0:
            col = T['accent'] if secs > 3 else T['low']
            d.rounded_rectangle((260, 985, 260 + (W - 520) * frac, 1009), 12, fill=col)
        d.text((W - 70, H - 60), f'{secs}', font=ANTON(90), fill=T['accent'] if secs > 3 else T['low'], anchor='rs')
    if state == 'reveal':
        txt = q.get('reveal', '')
        if txt:
            f2, l2 = fit_text(d, txt, SEMI, 1600, 2, 40, 30)
            centered(d, 960, l2, f2, T['text'])
    return img.convert('RGB')

def title_card(ep, kicker, big, sub, foot=None):
    img = background(); d = ImageDraw.Draw(img, 'RGBA')
    d.text((W / 2, 200), kicker, font=ANTON(64), fill=T['accent'], anchor='ma')
    f, lines = fit_text(d, big, ANTON, 1720, 1, 180, 90)
    y = centered(d, 330, lines, f, T['text'], 1.12)
    f2, l2 = fit_text(d, sub, BOLD, 1500, 3, 56, 36)
    centered(d, y + 50, l2, f2, T['text'])
    if foot:
        rrect(d, (W / 2 - 560, 880, W / 2 + 560, 980), T['box'], T['edge'])
        d.text((W / 2, 930), foot, font=BOLD(44), fill=T['accent'], anchor='mm')
    return img.convert('RGB')

# ---------- audio helpers ----------
def silence(sec): return b'\x00\x00' * int(sec * SR)

def tone(freq, sec, vol=0.35, decay=8.0):
    n = int(sec * SR); out = bytearray()
    for i in range(n):
        t = i / SR
        v = vol * math.exp(-decay * t) * math.sin(2 * math.pi * freq * t)
        out += struct.pack('<h', int(max(-1, min(1, v)) * 32767))
    return bytes(out)

def mix(base, over):
    a = list(struct.unpack('<%dh' % (len(base) // 2), base))
    b = struct.unpack('<%dh' % (len(over) // 2), over)
    for i in range(min(len(a), len(b))): a[i] = max(-32768, min(32767, a[i] + b[i]))
    return struct.pack('<%dh' % len(a), *a)

TICK = tone(1200, 0.06, 0.25, 40)
TOCK = tone(900, 0.06, 0.25, 40)
DING = mix(tone(1318, 0.9, 0.3, 4), tone(1975, 0.9, 0.15, 5))

def tts(text, tmp, idx):
    model = os.environ.get('PIPER_MODEL')
    if not model:
        return silence(max(1.2, len(text.split()) / 2.6))
    out = os.path.join(tmp, f'v{idx}.wav')
    subprocess.run(['piper', '--model', model, '--output_file', out, '--length_scale', os.environ.get('PIPER_SPEED', '1.0'),
                    '--sentence_silence', '0.25'], input=text.encode(), check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    with wave.open(out) as w:
        global SR
        if w.getframerate() != SR: SR = w.getframerate()
        return w.readframes(w.getnframes())

def spoken(s):
    return s.replace('MLB', 'M L B').replace('.400', 'four hundred').replace('.406', 'four oh six')

# ---------- build ----------
def build(ep, out):
    tmp = tempfile.mkdtemp()
    segs = []  # (image_path, seconds)
    chapters = []
    def mark(label): chapters.append((sum(x for _, x in segs), label))
    audio = bytearray(); k = [0]
    def add(img, sec):
        p = os.path.join(tmp, f'f{len(segs):04d}.png'); img.save(p); segs.append((p, sec))
    def voice(text):
        k[0] += 1; return tts(spoken(text), tmp, k[0])
    def say_over(img, text, pad=0.6):
        v = voice(text); clip = mix(silence(len(v) / 2 / SR + pad), v)
        add(img, len(clip) / 2 / SR); audio.extend(clip)

    qs = ep['questions']; total = len(qs)
    mark('Intro')
    say_over(title_card(ep, 'BOX SCORE TRIVIA', ep['title'], ep['subtitle'], 'Grab a pen and keep score'),
             ep.get('intro', f"Only true {ep['sport'].lower()} fans get all {total} of these. Grab a pen, keep score, and let's see how many you can get. Here we go.") + ' And after this, play our free daily trivia games at box score trivia dot com.', 1.0)
    for n, q in enumerate(qs, 1):
        if n == 1 or (n - 1) % 10 == 0: mark(f'Questions {n}-{min(n + 9, total)}')
        opts = '; '.join(f'{LETTERS[i]}, {c}' for i, c in enumerate(q['choices'][:-1])) + f'; or {LETTERS[len(q["choices"]) - 1]}, {q["choices"][-1]}?'
        say_over(question_card(ep, n, total, q, 'ask'), f"Question {n}. {q['q']} Is it {opts}", 0.5)
        for s in range(COUNTDOWN, 0, -1):
            add(question_card(ep, n, total, q, 'count', s), 1.0)
            audio.extend(mix(silence(1.0), TICK if s % 2 else TOCK))
        letter = LETTERS[q['choices'].index(q['answer'])]
        v = voice(f"The answer is {letter}: {q['answer']}. {q.get('reveal', '')}")
        lead = 0.5; clip = mix(silence(lead + len(v) / 2 / SR + 1.2), DING)
        clip = clip[:int(lead * SR) * 2] + mix(clip[int(lead * SR) * 2:], v)
        add(question_card(ep, n, total, q, 'reveal'), len(clip) / 2 / SR); audio.extend(clip)
        if n == total // 2 and total >= 8:
            say_over(title_card(ep, 'HALFTIME', f'{n} down, {total - n} to go', 'How many have you got so far?', 'Free daily games: boxscoretrivia.com'),
                     f"That's halftime. {n} down, {total - n} to go. How many have you got so far? Keep that number, the back half gets tougher. And remember, there are new free trivia games every day at box score trivia dot com.", 0.8)
    mark('Final score')
    say_over(title_card(ep, 'FINAL SCORE', 'How many did you get?', 'Tell me your score and your team in the comments.', 'Play free daily games: boxscoretrivia.com'),
             ep.get('outro', f"That's all {total}. How many did you get? Tell me your score, and your team, in the comments. And if you want more, play our free daily games at box score trivia dot com."), 2.0)

    wav = os.path.join(tmp, 'audio.wav')
    with wave.open(wav, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(SR); w.writeframes(bytes(audio))
    lst = os.path.join(tmp, 'list.txt')
    with open(lst, 'w') as fh:
        for p, s in segs: fh.write(f"file '{p}'\nduration {s:.4f}\n")
        fh.write(f"file '{segs[-1][0]}'\n")
    subprocess.run(['ffmpeg', '-y', '-loglevel', 'error', '-f', 'concat', '-safe', '0', '-i', lst, '-i', wav,
                    '-vf', 'fps=30,format=yuv420p', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-tune', 'stillimage',
                    '-c:a', 'aac', '-b:a', '160k', '-ar', '44100', '-shortest', '-movflags', '+faststart', out], check=True)
    shutil.rmtree(tmp)
    return sum(s for _, s in segs), chapters

def thumbnail(ep, path):
    img = background().resize((1280, 720)); d = ImageDraw.Draw(img, 'RGBA')
    n = len(ep['questions'])
    kick = ep.get('sport', '').upper() + ' TRIVIA NIGHT'; ks = 96
    while ks > 50 and d.textlength(kick, font=ANTON(ks)) > 1120: ks -= 4
    d.text((640, 70 + (96 - ks) // 2), kick, font=ANTON(ks), fill=T['accent'], anchor='ma')
    d.text((640, 200), f'{n} QUESTIONS', font=ANTON(210), fill=T['text'], anchor='ma')
    import hashlib
    tags = {'classic': ['HOW MANY CAN YOU GET?', 'OLD SCHOOL EDITION', 'REAL FANS ONLY', 'THE GLORY YEARS'],
            'mix': ['THEN & NOW', 'OLD SCHOOL TO TODAY', 'EVERY ERA', 'HOW MANY CAN YOU GET?']}[ep.get('era', 'classic')]
    tag = ep.get('thumb_tag') or tags[int(hashlib.md5(ep.get('youtube_title', ep['title']).encode()).hexdigest(), 16) % len(tags)]
    rrect(d, (240, 500, 1040, 610), T['accent'], None, 0, 30)
    d.text((640, 555), tag, font=ANTON(64), fill=T['badge_txt'] if lum(T['accent']) < 140 else shade(T['bot'], 0.6), anchor='mm')
    d.text((640, 662), 'BOX SCORE TRIVIA  ·  BOXSCORETRIVIA.COM', font=ANTON(36), fill=T['dim'], anchor='mm')
    img.convert('RGB').save(path, quality=92)

def ts(sec):
    sec = int(sec); return f'{sec // 3600}:{sec % 3600 // 60:02d}:{sec % 60:02d}' if sec >= 3600 else f'{sec // 60}:{sec % 60:02d}'

def description(ep, chapters, minutes):
    n = len(ep['questions'])
    lines = [ep.get('intro', ''), '',
             'Play free daily sports trivia games (Scoregories, Daily Darts, Crosscourt): https://boxscoretrivia.com',
             'Daily 60-second trivia Shorts: https://www.youtube.com/@boxscoretrivia/shorts', '',
             'Chapters:'] + [f'{ts(t)} {label}' for t, label in chapters] + ['',
             'How many did you get? Tell me your score and your team in the comments.', '',
             ep.get('hashtags') or f"#{''.join(ch for ch in ep.get('sport', 'Sports') if ch.isalnum())}Trivia #SportsTrivia #TriviaNight"]
    return '\n'.join(lines)

if __name__ == '__main__':
    ep = json.load(open(sys.argv[1])); out = sys.argv[2]
    set_theme(ep.get('theme', 'mix'))
    if out.endswith('.mp4'):
        dur, _ = build(ep, out); print(f'rendered {out} ({dur / 60:.1f} min)'); sys.exit()
    os.makedirs(out, exist_ok=True)
    dur, chapters = build(ep, os.path.join(out, 'video.mp4'))
    thumbnail(ep, os.path.join(out, 'thumb.jpg'))
    meta = dict(title=ep.get('youtube_title', ep['title'])[:100], description=description(ep, chapters, dur / 60),
                sport=ep.get('sport_label', ep.get('sport', 'Mix')), minutes=round(dur / 60, 1), publish_at=ep.get('publish_at', ''),
                tags=ep.get('tags', f"{ep.get('sport', 'sports')} trivia,sports trivia,trivia night,sports quiz"),
                questions=json.dumps([{'q': q['q'], 'answer': q['answer']} for q in ep['questions']]))
    json.dump(meta, open(os.path.join(out, 'meta.json'), 'w'), indent=1)
    print(f'rendered {out} ({dur / 60:.1f} min)')
