"""
tokens.py — the one tokenizer shared by the index builder and the query scorer.

Both sides MUST tokenize identically: index.py builds `search-index.json` from these
tokens and query.py looks the question's tokens up in it. Two private copies used to
live in each module; a change to one alone silently drops recall with no error.
Named `tokens`, not `tokenize`, so it never shadows the stdlib module of that name.
"""
import re

STOPWORDS = {
    "how", "does", "do", "what", "which", "where", "when", "why", "who",
    "the", "a", "an", "is", "are", "was", "were", "be", "of", "to", "for",
    "in", "on", "by", "and", "or", "with", "use", "uses", "used", "using",
    "work", "works", "working", "this", "that", "these", "those", "it",
    "its", "from", "into", "as", "at", "we", "you",
}


def tokenize(text):
    """Lowercase, split on non-alphanumeric, drop stopwords and 1-char tokens."""
    toks = re.split(r"[^a-z0-9]+", (text or "").lower())
    return {t for t in toks if len(t) > 1 and t not in STOPWORDS}
