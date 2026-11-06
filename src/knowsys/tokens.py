"""
tokens.py — the one tokenizer shared by the index builder and the query scorer.

Both sides MUST tokenize identically: index.py builds `search-index.json` from these
tokens and query.py looks the question's tokens up in it. Two private copies used to
live in each module; a change to one alone silently drops recall with no error.
Named `tokens`, not `tokenize`, so it never shadows the stdlib module of that name.

TOKENIZER_VERSION is written into search-index.json. Bump it on ANY change to what
tokenize() returns: an index built by an older tokenizer still loads fine but no longer
matches the question's tokens, so readers compare versions instead of guessing.

v3: text is accent-folded before splitting (Vietnamese "gửi tin nhắn" -> "gui tin nhan";
v2 split on every non-ASCII letter and kept only fragments like "nh"), and Vietnamese
function words (accent-folded) join the stopword list.
"""
import re
import unicodedata

TOKENIZER_VERSION = 4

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

# v3: Vietnamese function words, accent-folded (fold() runs before the stopword check).
# Picked by word class (question words, particles, prepositions, conjunctions, auxiliaries),
# same rule as the English v2 set. Deliberately NOT included: words that are also real
# English/tech tokens in an English KB ("ai", "tin", "ban").
VI_STOPWORDS = {
    "dau", "la", "gi", "thi", "lam", "nao", "sao", "cua", "va", "cho", "co", "khong",
    "duoc", "bi", "trong", "nhu", "nay", "khi", "tai", "vi", "voi", "mot", "nhung",
    "cac", "de", "den", "tu", "ra", "vao", "ma", "neu", "hay", "hoac", "da", "dang",
    "se", "roi", "phai", "bao", "nhieu", "o", "van", "cung",
}

# Combining marks / letters only Vietnamese uses (hook above, tilde, dot below; đ ă ơ ư).
_VI_MARKS = re.compile("[\u0303\u0309\u0323\u0102\u0103\u01a0\u01a1\u01af\u01b0\u0110\u0111]")


def is_vietnamese(text):
    """True when `text` carries Vietnamese-only diacritics. Unaccented Vietnamese is
    indistinguishable from English here and is treated as English."""
    return bool(_VI_MARKS.search(unicodedata.normalize("NFD", text or "")) or
                _VI_MARKS.search(text or ""))


def fold(text):
    """Strip diacritics so accented and unaccented spellings meet ("tạo" == "tao"):
    NFD-decompose, drop combining marks, map the stroked đ/Đ (not decomposable) to d/D."""
    text = (text or "").replace("đ", "d").replace("Đ", "D")
    return "".join(c for c in unicodedata.normalize("NFD", text)
                   if unicodedata.category(c) != "Mn")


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


def tokenize(text, vi=None):
    """Accent-fold, lowercase, split on non-alphanumeric, drop stopwords and 1-char
    tokens, stem. `vi` forces the Vietnamese-stopword decision (None = detect). Vietnamese stopwords apply only to text with Vietnamese diacritics, so an
    English KB keeps words like "to"/"de"/"ma" that happen to fold onto them."""
    stop = STOPWORDS | VI_STOPWORDS if (is_vietnamese(text) if vi is None else vi) else STOPWORDS
    toks = re.split(r"[^a-z0-9]+", fold(text).lower())
    return {stem(t) for t in toks if len(t) > 1 and t not in stop}


def index_version(index):
    """Tokenizer version an index was built with; indexes predating the field are v1."""
    return (index or {}).get("tokenizer", 1)
