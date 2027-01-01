"""Loads the documents and splits them into chunks.

Strategy: split on the document's own section headings first, because in notes and policies a section is one idea.
A section longer than MAX_WORDS is cut at sentence ends into windows that repeat the last OVERLAP sentences, so a rule
and its exception are never separated without shared text. Each chunk carries its title and section name, which a bare
"2. Possible peripheral neuropathy" needs to be found and understood. Nothing ever needs the whole document in the
model's context, so a 300-page chart is chunked in exactly the same way.
"""
import re
from dataclasses import dataclass
from pathlib import Path

MAX_WORDS = 110
OVERLAP = 1
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(])")
LIST_MARK = re.compile(r"(?m)^\d+\.$")


@dataclass(frozen=True)
class Chunk:
    id: str
    doc_id: str
    title: str
    section: str
    kind: str
    member_id: str | None
    patient: str | None
    date: str
    text: str

    @property
    def searchable(self):
        return f"{self.title}. {self.section}. {self.text}"

    @property
    def evidence(self):
        """Everything a claim may rely on: the text plus the facts in the document header."""
        return f"{self.title} {self.section} {self.member_id or ''} {self.patient or ''} {self.date} {self.text}"


def parse(path):
    raw = Path(path).read_text(encoding="utf-8")
    _, head, body = raw.split("---", 2)
    meta = dict(line.split(":", 1) for line in head.strip().splitlines())
    return {k.strip(): v.strip() for k, v in meta.items()}, body.strip()


def sentences(text):
    """Keep '1. Diagnosis ...' together: a list number is not a sentence of its own."""
    parts = []
    for line in text.splitlines():
        for s in SENTENCE.split(line.strip()):
            if parts and LIST_MARK.match(parts[-1]):
                parts[-1] += " " + s
            elif s:
                parts.append(s)
    return parts


def windows(items, limit=MAX_WORDS, overlap=OVERLAP):
    """Group sentences up to the word limit; each window repeats the last sentence(s) of the one before."""
    current, out = [], []
    for s in items:
        if current and sum(len(x.split()) for x in current) + len(s.split()) > limit:
            out.append(current)
            current = current[-overlap:] if overlap else []
        current = current + [s]
    if current:
        out.append(current)
    return [" ".join(w) for w in out]


def chunk_document(path):
    meta, body = parse(path)
    doc_id, chunks = Path(path).stem, []
    for block in re.split(r"(?m)^## ", body):
        if not block.strip():
            continue
        section, _, text = block.partition("\n")
        for part in windows(sentences(text)):
            chunks.append(Chunk(f"{doc_id}#{len(chunks) + 1}", doc_id, meta["title"], section.strip(),
                                meta["type"], meta.get("member_id"), meta.get("patient"), meta["date"], part))
    return {"id": doc_id, **meta, "body": body}, chunks


def load_corpus(folder):
    docs, chunks = [], []
    for path in sorted(Path(folder).glob("*.md")):
        doc, parts = chunk_document(path)
        docs.append(doc)
        chunks += parts
    return docs, chunks
