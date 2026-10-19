"""The index builder and the query scorer must share one tokenizer (knowsys.tokens)."""
from knowsys import index, query, tokens


def test_index_and_query_share_the_tokenizer():
    assert index.tokenize is tokens.tokenize
    assert query.tokenize is tokens.tokenize


def test_drops_stopwords_and_single_chars():
    assert tokens.tokenize("How does the a X consumer work?") == {"consumer"}


def test_splits_on_non_alphanumeric():
    assert tokens.tokenize("flow.split-active_segment v2") == {"flow", "split", "active", "segment", "v2"}


def test_none_and_empty():
    assert tokens.tokenize(None) == set()
    assert tokens.tokenize("") == set()
