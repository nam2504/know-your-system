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


def test_stems_plurals_and_past_tense():
    assert tokens.tokenize("consumers topics handlers created") == {"consumer", "topic", "handler", "create"}
    assert tokens.tokenize("status redis class policies") == {"status", "redis", "class", "policy"}
    # Known gap: the "-is" guard that protects "redis" also keeps "apis" unstemmed.
    assert tokens.tokenize("apis") == {"apis"}


def test_function_words_are_stopwords():
    assert tokens.tokenize("can they all list them") == {"list"}


def test_index_is_stamped_with_tokenizer_version():
    idx = index.build_search_index([{"id": "flow.x", "title": "X"}])
    assert tokens.index_version(idx) == tokens.TOKENIZER_VERSION


def test_unstamped_index_reads_as_v1():
    assert tokens.index_version({"n": 0, "docs": {}}) == 1
