

def test_tokenizer_is_linear_on_unterminated_block_comments():
    import time
    from aletheore.api_protocols import _tokens

    start = time.monotonic()
    _tokens("/* a\n" * 60_000)
    assert time.monotonic() - start < 5
