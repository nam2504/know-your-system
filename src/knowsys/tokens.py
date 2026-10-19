"""
tokens.py — the one tokenizer shared by the index builder and the query scorer.

Both sides MUST tokenize identically: index.py builds `search-index.json` from these
tokens and query.py looks the question's tokens up in it. Two private copies used to
live in each module; a change to one alone silently drops recall with no error.
Named `tokens`, not `tokenize`, so it never shadows the stdlib module of that name.

TOKENIZER_VERSION is written into search-index.json. Bump it on ANY change to what
tokenize() returns: an index built by an older tokenizer still loads fine but no longer
matches the question's tokens, so readers compare versions instead of guessing.
"""
import re

TOKENIZER_VERSION = 2

STOPWORDS = {
    "how", "does", "do", "what", "which", "where", "when", "why", "who",
    "the", "a", "an", "is", "are", "was", "were", "be", "of", "to", "for",
    "in", "on", "by", "and", "or", "with", "use", "uses", "used", "using",
    "work", "works", "working", "this", "that", "these", "those", "it",
    "its", "from", "into", "as", "at", "we", "you",
    # v2: general English function words (pronouns, determiners, modals, conjunctions).
    # Picked by word class, not by which eval query they fixed: "all"/"can" were letting
    # unrelated entities whose prose says "all ... can" fill the top-k.
    "all", "they", "them", "their", "there", "any", "each", "every", "some",
    "can", "should", "my", "me", "our", "i", "not", "so", "then", "than", "if",
}


def stem(t):
    """Minimal suffix folding so a plural or past-tense question meets the singular /
    base-form title ("consumers" ~ "consumer", "created" ~ "create"). Deliberately not a
    full Porter stemmer: it only has to be consistent, since index and query share it."""
    if len(t) > 3 and t.endswith("ies"):
        t = t[:-3] + "y"
    elif len(t) > 3 and t.endswith("s") and not t.endswith(("ss", "us", "is")):
        t = t[:-1]
    if len(t) > 5 and re.search(r"[aeiou][^aeiou]ed$", t):
        t = t[:-1]  # created -> create, updated -> update
    return t


def tokenize(text):
    """Lowercase, split on non-alphanumeric, drop stopwords and 1-char tokens, stem."""
    toks = re.split(r"[^a-z0-9]+", (text or "").lower())
    return {stem(t) for t in toks if len(t) > 1 and t not in STOPWORDS}


def index_version(index):
    """Tokenizer version an index was built with; indexes predating the field are v1."""
    return (index or {}).get("tokenizer", 1)
