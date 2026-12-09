from app.services.owner_report import (
    WHATSAPP_MAX_CHARS,
    build_digest_messages,
    format_report,
)


def test_report_contains_sender_question_and_reply():
    text = format_report("Ali", "923001112222", "Where is Ehsan?", "I'm an AI assistant...")
    assert "Ali" in text and "923001112222" in text
    assert "Where is Ehsan?" in text
    assert "I'm an AI assistant..." in text


def test_report_for_unreplied_sender_states_reason():
    text = format_report("Ali", "923001112222", "hello", None, not_replied_reason="do-not-reply list")
    assert "not replied: do-not-reply list" in text


def test_long_untrusted_text_is_truncated():
    text = format_report("A", "1", "x" * 5000, "y" * 5000)
    assert len(text) < 1500


def test_digest_single_message_when_small():
    assert len(build_digest_messages(["a", "b"])) == 1


def test_digest_empty_for_no_items():
    assert build_digest_messages([]) == []


def test_digest_splits_when_over_limit_and_never_exceeds_it():
    items = ["z" * 1500 for _ in range(7)]
    parts = build_digest_messages(items)
    assert len(parts) > 1
    assert all(len(p) <= WHATSAPP_MAX_CHARS for p in parts)
    assert sum(p.count("z" * 1500) for p in parts) == 7


def test_single_oversized_item_is_hard_split():
    parts = build_digest_messages(["q" * (WHATSAPP_MAX_CHARS * 2 + 10)])
    assert all(len(p) <= WHATSAPP_MAX_CHARS for p in parts)
    assert "".join(p for p in parts).count("q") >= WHATSAPP_MAX_CHARS * 2
