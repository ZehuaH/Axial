"""
Parse extracted receipt text: verify it is a payment receipt and extract amount.
Deterministic regex-based; confidence score for human-in-the-loop.
"""
import re
from dataclasses import dataclass, field


# Keywords that indicate a bank transfer receipt (BBVA-style)
RECEIPT_KEYWORDS = [
    "comprobante",
    "traspaso",
    "importe",
    "resultado del traspaso",
    "cuenta de retiro",
    "cuenta de depósito",
    "referencia numérica",
    "clave de rastreo",
]

# Amount patterns: $ 13,406.1 or $13,406.10 or 13406.1 MXN
AMOUNT_PATTERNS = [
    r"\$\s*([\d,]+(?:\.\d+)?)",  # $ 13,406.1
    r"importe[:\s]+\$?\s*([\d,]+(?:\.\d+)?)",  # Importe: $ 13,406.1
    r"([\d,]+(?:\.\d+)?)\s*(?:MXN|USD)",  # 13406.1 MXN
]


@dataclass
class ReceiptParseResult:
    """Result of parsing a payment receipt."""
    is_receipt: bool
    amount: float | None
    currency: str
    raw_amount_str: str | None
    confidence: float
    match_reasons: list[str] = field(default_factory=list)
    needs_review: bool = False
    review_reason: str | None = None


def parse_receipt_text(text: str) -> ReceiptParseResult:
    """
    Parse extracted text to verify receipt and extract amount.
    Returns confidence in [0, 1]; below threshold should flag for human review.
    """
    if not text or not text.strip():
        return ReceiptParseResult(
            is_receipt=False,
            amount=None,
            currency="MXN",
            raw_amount_str=None,
            confidence=0.0,
            match_reasons=[],
            needs_review=True,
            review_reason="No text extracted from document",
        )
    text_lower = text.lower().strip()
    reasons: list[str] = []
    keyword_hits = sum(1 for kw in RECEIPT_KEYWORDS if kw in text_lower)
    is_receipt = keyword_hits >= 2
    if is_receipt:
        reasons.append(f"receipt_keywords:{keyword_hits}")

    amount: float | None = None
    raw_amount_str: str | None = None
    for pattern in AMOUNT_PATTERNS:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            raw = m.group(1).replace(",", "")
            try:
                amount = float(raw)
                raw_amount_str = m.group(1)
                reasons.append("amount_extracted")
                break
            except ValueError:
                continue
    if amount is not None and amount <= 0:
        amount = None
        raw_amount_str = None
        reasons.append("amount_invalid")

    # Confidence: receipt + amount = high; receipt only = medium; nothing = low
    if is_receipt and amount is not None:
        confidence = 0.9
    elif is_receipt:
        confidence = 0.5
        reasons.append("amount_missing")
    else:
        confidence = 0.2

    needs_review = confidence < 0.7
    review_reason = None
    if not is_receipt:
        review_reason = "Document may not be a payment receipt"
    elif amount is None:
        review_reason = "Amount could not be extracted; verify manually"

    return ReceiptParseResult(
        is_receipt=is_receipt,
        amount=amount,
        currency="MXN",
        raw_amount_str=raw_amount_str,
        confidence=confidence,
        match_reasons=reasons,
        needs_review=needs_review,
        review_reason=review_reason,
    )
