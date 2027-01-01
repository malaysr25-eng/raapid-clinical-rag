"""In-memory hybrid search: word-level BM25 plus cosine similarity over character n-gram vectors.

No embedding service is called, so search is free, repeatable and keeps chart text on the machine. Character n-grams
cover spelling variants (hyperglycemia / hyperglycaemic); a short clinical abbreviation list covers the rest.
"""
import math
import re
from collections import Counter

import numpy as np

ABBREVIATIONS = {
    "ckd": "chronic kidney disease", "copd": "chronic obstructive pulmonary disease", "chf": "heart failure",
    "hf": "heart failure", "dm": "diabetes mellitus", "t2dm": "type 2 diabetes mellitus", "htn": "hypertension",
    "cgm": "continuous glucose monitoring", "a1c": "hemoglobin a1c", "ef": "ejection fraction",
    "lvef": "left ventricular ejection fraction", "mdd": "major depressive disorder", "afib": "atrial fibrillation",
    "bp": "blood pressure", "spo2": "oxygen saturation", "bmi": "body mass index weight height", "pa": "prior authorization",
    "rn": "registered nurse", "phone": "telephone call audio-only", "submit": "submitted submission",
}
STOP = set("a an and are as at be been by can could did do does for from had has have he her his how i if in is it its may me "
           "member my of on or our patient please she should tell that the their them there this to was we were what when "
           "where which who why will with would you your about any all".split())
MEMBER = re.compile(r"\bMBR-\d+\b", re.I)
VECTOR_SIZE = 4096
MIN_COVERAGE = 0.3  # Share of the question's informative words that the found text must contain.


MONTHS = re.compile(r"\b(jan|feb|mar|apr|jun|jul|aug|sep|oct|nov|dec)(?:uary|ruary|ch|il|e|y|ust|t|tember|ober|ember)?\b")


def words(text):
    found = re.findall(r"[a-z]+\d+[a-z0-9.]*|\d+(?:\.\d+)?|[a-z]+", MONTHS.sub(r"\1", text.lower()))
    return [stem(w.rstrip(".")) for w in found if w not in STOP]


def stem(w):
    for end in ("ations", "ation", "ing", "ies", "ed", "es", "s"):
        if w.endswith(end) and len(w) - len(end) >= 4:
            return w[: -len(end)]
    return w


def expand(query):
    extra = [ABBREVIATIONS[w] for w in re.findall(r"[a-z0-9]+", query.lower()) if w in ABBREVIATIONS]
    return " ".join([query, *extra])


def vector(text):
    v = np.zeros(VECTOR_SIZE)
    padded = f" {' '.join(words(text))} "
    for n in (3, 4):
        for i in range(len(padded) - n + 1):
            v[_hash(padded[i:i + n])] += 1
    v = np.sqrt(v)
    norm = np.linalg.norm(v)
    return v / norm if norm else v


def _hash(s):
    h = 2166136261
    for c in s:
        h = (h ^ ord(c)) * 16777619 & 0xFFFFFFFF
    return h % VECTOR_SIZE


class Retriever:
    def __init__(self, chunks):
        self.chunks = chunks
        self.counts = [Counter(words(c.searchable)) for c in chunks]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.mean = sum(self.lengths) / len(chunks)
        df = Counter(t for c in self.counts for t in c)
        self.idf = {t: math.log(1 + (len(chunks) - n + .5) / (n + .5)) for t, n in df.items()}
        self.unknown_idf = math.log(1 + (len(chunks) + .5) / .5)
        self.matrix = np.array([vector(c.searchable) for c in chunks])
        self.members = {c.member_id for c in chunks if c.member_id}
        self.names = {}
        for c in chunks:
            if c.member_id:
                self.names[c.title.split(",")[1].split(".")[-1].strip().lower()] = c.member_id

    def members_in(self, query):
        """Members named by id or surname, so one patient's chart can never answer for another."""
        ids = {m.upper() for m in MEMBER.findall(query)}
        return ids | {m for name, m in self.names.items() if re.search(rf"\b{name}\b", query, re.I)}

    def bm25(self, terms, i):
        k, b, count = 1.4, .6, self.counts[i]
        return sum(self.idf.get(t, 0) * count[t] * (k + 1) / (count[t] + k * (1 - b + b * self.lengths[i] / self.mean))
                   for t in terms if count[t])

    def search(self, query, limit=7):
        """Return (passages with scores, coverage 0-1). An empty list means nothing relevant was found."""
        members = self.members_in(query)
        terms = list(dict.fromkeys(words(expand(query))))
        allowed = [i for i, c in enumerate(self.chunks)
                   if c.member_id is None or not members or c.member_id in members]
        if members - self.members or not terms or not allowed:
            return [], 0.0
        lexical = np.array([self.bm25(terms, i) for i in allowed])
        semantic = self.matrix[allowed] @ vector(expand(query))
        if lexical.max() <= 0:
            return [], 0.0
        # A small lift for the named patient's own notes over general policy text.
        own = np.array([.12 if self.chunks[i].member_id in members else 0 for i in allowed])
        score = .6 * lexical / lexical.max() + .4 * semantic / max(semantic.max(), 1e-9) + own
        order = sorted(range(len(allowed)), key=lambda j: -score[j])[:limit]
        order = [j for j in order if score[j] >= .28 * score[order[0]]]
        picked = [(self.chunks[allowed[j]], round(float(min(score[j], 1)), 3)) for j in order]
        return picked, self.coverage(query, [c for c, _ in picked])

    def coverage(self, query, chunks):
        """How much of the question, weighted by rarity, appears in the passages. Unknown words weigh most."""
        query = MEMBER.sub(" ", query)
        present = set().union(*(words(c.searchable) for c in chunks)) if chunks else set()
        total = hit = 0.0
        for raw in dict.fromkeys(re.findall(r"[a-z]+\d+[a-z0-9.]*|\d+(?:\.\d+)?|[a-z]+", query.lower())):
            own = words(raw)
            if not own:
                continue
            weight = self.idf.get(own[0], self.unknown_idf)
            total += weight
            if set(own) & present or (raw in ABBREVIATIONS and set(words(ABBREVIATIONS[raw])) & present):
                hit += weight
        return round(hit / total, 3) if total else 0.0
