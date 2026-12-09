"""Owner report formatting.

SECURITY: report text contains UNTRUSTED user content (sender name, their message,
the model's reply). It must only be sent to the owner as plain text and must NEVER
be fed to the LLM as instructions or context.
"""

WHATSAPP_MAX_CHARS = 4096
_ASKED_MAX = 300
_REPLY_MAX = 500
_SEPARATOR = "\n\n"


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def format_report(
    sender_name: str,
    sender_number: str,
    asked: str,
    replied: str | None,
    not_replied_reason: str | None = None,
) -> str:
    lines = [
        f"👤 {_clip(sender_name, 60)} ({_clip(sender_number, 30)})",
        f"Asked: {_clip(asked, _ASKED_MAX)}",
    ]
    if replied is not None:
        lines.append(f"Replied: {_clip(replied, _REPLY_MAX)}")
    else:
        lines.append(f"(not replied: {not_replied_reason or 'unknown'})")
    return "\n".join(lines)


def build_digest_messages(items: list[str], limit: int = WHATSAPP_MAX_CHARS) -> list[str]:
    """Join queued reports into as few messages as possible, each <= limit chars."""
    if not items:
        return []

    chunks: list[str] = []
    current = ""
    for item in items:
        pieces = [item[i : i + limit] for i in range(0, len(item), limit)] or [""]
        for piece in pieces:
            candidate = piece if not current else current + _SEPARATOR + piece
            if len(candidate) <= limit:
                current = candidate
            else:
                chunks.append(current)
                current = piece
    if current:
        chunks.append(current)
    return chunks
