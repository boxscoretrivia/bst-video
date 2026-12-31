#!/usr/bin/env python3
"""Flag repeat questions before rendering.
Usage: python3 tools/check_repeats.py [--shorts shorts.tsv] episodes/new-1.json [episodes/new-2.json ...]
Compares each new episode against every other episode in episodes/, the other new files,
itself, and (optionally) a TSV of Shorts questions (columns: title<TAB>question<TAB>answer).
Uses the same rules as the Shorts render guard. Exit code 1 if anything is flagged."""
import glob, json, re, sys, unicodedata
STOP = set('a an the of in on at to for by with and or is was are were did does do which who what when where how many much first very ever most in nfl nba mlb nhl history season career game games team player players as his her their it its that this from after before'.split())
def norm(s):
    s = unicodedata.normalize('NFD', str(s or '').lower()); s = ''.join(c for c in s if unicodedata.category(c) != 'Mn')
    return re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]+', ' ', s)).strip()
def stem(w): return 'win' if w == 'won' else (w[:-1] if len(w) > 4 and w.endswith('s') else w)
def toks(s): return {stem(w) for w in norm(s).split() if w and w not in STOP}
def jac(a, b):
    A, B = toks(a), toks(b)
    return len(A & B) / len(A | B) if A and B else 0
def trivial(a): n = norm(a); return not n or re.fullmatch(r'[0-9 ]+', n) or n in ('true', 'false') or len(n) < 3
def ans_in(a, q): n = norm(a); return not trivial(a) and len(n) >= 5 and f' {n} ' in f' {norm(q)} '
def dup(q1, q2):
    j = jac(q1['q'], q2['q'])
    if j >= 0.6: return 'same question'
    if not trivial(q1['answer']) and norm(q1['answer']) == norm(q2['answer']) and j >= 0.3: return 'same fact, reworded'
    if (ans_in(q1['answer'], q2['q']) or ans_in(q2['answer'], q1['q'])) and j >= 0.2: return 'same fact, flipped'
    return ''
args = sys.argv[1:]; shorts = []
if '--shorts' in args:
    i = args.index('--shorts'); path = args[i + 1]; del args[i:i + 2]
    for line in open(path):
        p = line.rstrip('\n').split('\t')
        if len(p) >= 3: shorts.append(('Short: ' + p[0], {'q': p[1], 'answer': p[2]}))
new = {f: json.load(open(f))['questions'] for f in args}
others = [(f, q) for f in sorted(glob.glob('episodes/*.json')) if f not in new for q in json.load(open(f))['questions']]
hits = 0
names = list(new)
for f in names:
    qs = new[f]
    pool = others + shorts + [(g, q) for g in names if g != f for q in new[g]]
    for i, q in enumerate(qs):
        for k in range(i + 1, len(qs)):
            if dup(q, qs[k]): hits += 1; print(f'{f}: Q{i+1} vs Q{k+1} same episode: {q["q"]}')
        for src, pq in pool:
            why = dup(q, pq)
            if why: hits += 1; print(f'{f}: Q{i+1} {why} with {src}: "{q["q"]}" / "{pq["q"]}"')
        if q['answer'] not in q['choices']: hits += 1; print(f'{f}: Q{i+1} answer not in choices')
    if len(qs) != 40: hits += 1; print(f'{f}: has {len(qs)} questions, needs 40')
print(f'{hits} issue(s)'); sys.exit(1 if hits else 0)
