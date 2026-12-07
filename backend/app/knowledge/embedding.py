"""Embeddings, and the offline stub that keeps retrieval working with AI_ENABLED=false.

THE OFFLINE STUB, in full
-------------------------
There is no OpenAI key in this build, so `stub_vector` produces a DETERMINISTIC
hashed bag-of-words vector of the same width as the real model (1536):

    for every content word of the text, add 1 at index sha1(word) % 1536,
    then L2-normalise.

Two texts that share words therefore have a positive cosine, and identical texts have
cosine 1.0, so the pgvector `<=>` search returns a sensible ranking offline and the
schema (vector(1536)) and the query SQL are exactly the ones used in production. What
the stub does NOT give is a calibrated *semantic* similarity: a 6-word question against
a 120-word clause scores low however well it matches. That is why `score()` below takes
the MAX of the vector cosine and the question's lexical coverage of the chunk - with
real embeddings the cosine dominates, offline the coverage does, and the HIGH/MEDIUM/
NOT_FOUND bands mean the same thing either way.
"""

from __future__ import annotations

import hashlib
import math
import re

DIMENSIONS = 1536

_WORD = re.compile(r"[a-z0-9]+")

# Words carrying no retrieval signal; dropped from the stub vector and from coverage.
STOPWORDS = frozenset("""
a an and are as at be been but by can do does for from has have how i if in is it
its my of on or our so than that the their then there these they this to use was we
what when where which who will with would you your am does't not no
""".split())


def tokens(text: str) -> list[str]:
    return [w for w in _WORD.findall((text or "").lower()) if w not in STOPWORDS and len(w) > 1]


def stub_vector(text: str) -> list[float]:
    """Deterministic offline embedding - see the module docstring."""
    vector = [0.0] * DIMENSIONS
    for word in tokens(text):
        index = int.from_bytes(hashlib.sha1(word.encode()).digest()[:4], "big") % DIMENSIONS
        vector[index] += 1.0
    norm = math.sqrt(sum(v * v for v in vector))
    if norm:
        vector = [v / norm for v in vector]
    return vector


def to_pgvector(vector: list[float]) -> str:
    """pgvector's text input format."""
    return "[" + ",".join(f"{v:.6f}" for v in vector) + "]"


def coverage(question: str, chunk_text: str) -> float:
    """Fraction of the question's content words that appear in the chunk."""
    asked = set(tokens(question))
    if not asked:
        return 0.0
    present = set(tokens(chunk_text))
    return len(asked & present) / len(asked)


def score(question: str, chunk_text: str, cosine: float) -> float:
    """The number the confidence bands are read from. See the module docstring."""
    return max(cosine, coverage(question, chunk_text))
