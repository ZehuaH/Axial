"""
Phase 2 pipeline: Payment proof -> Orden de Venta update.
Deterministic extraction + parser; optional LLM when analysis fails.
"""
from typing import Any

from .extractor import extract_text_from_payload
from .parser import parse_receipt_text, ReceiptParseResult
from .llm_analyzer import (
    PaymentReceiptLLM,
    receipt_parse_result_from_llm,
)


# Default confidence above which we set payment_verified = True
DEFAULT_PAYMENT_VERIFIED_THRESHOLD = 0.7


class PaymentProofPipeline:
    """
    Process a payment proof payload (PDF path or base64) and produce
    an Orden_de_Venta_Update payload for SAP.
    When deterministic parsing cannot verify the receipt, optionally call LLM to analyze text or PDF/image.
    """

    def __init__(
        self,
        payment_verified_threshold: float = DEFAULT_PAYMENT_VERIFIED_THRESHOLD,
        enable_llm: bool = True,
        llm_provider: str = "gemini",
        llm_log_sink: list | None = None,
    ):
        self.payment_verified_threshold = payment_verified_threshold
        self.enable_llm = enable_llm
        self.llm_provider = llm_provider
        self.llm_log_sink = llm_log_sink
        self._llm: PaymentReceiptLLM | None = None

    @property
    def llm(self) -> PaymentReceiptLLM | None:
        if self._llm is None and self.enable_llm:
            self._llm = PaymentReceiptLLM(provider=self.llm_provider)
            if not self._llm.is_available():
                self._llm = None
        return self._llm

    def process(self, payload: dict) -> dict[str, Any]:
        """
        Process payment proof and return structured update.

        Args:
            payload: dict with one of pdf_path, pdf_base64, image_base64, or text

        Returns:
            Orden_de_Venta_Update structure with status, payment_verified, internal_comments
        """
        log_sink = self.llm_log_sink or []
        text = extract_text_from_payload(payload)
        parsed = parse_receipt_text(text)

        payment_verified = (
            parsed.is_receipt
            and parsed.amount is not None
            and parsed.confidence >= self.payment_verified_threshold
        )

        # When deterministic path could not verify, try LLM (text or PDF/image)
        if not payment_verified and self.enable_llm and self.llm is not None:
            llm_result = self.llm.analyze_document(payload, text, log_sink=log_sink)
            if llm_result is not None:
                parsed_llm = receipt_parse_result_from_llm(llm_result)
                if (
                    parsed_llm.is_receipt
                    and parsed_llm.amount is not None
                    and parsed_llm.confidence >= self.payment_verified_threshold
                ):
                    parsed = parsed_llm
                    payment_verified = True
                    if log_sink is not None:
                        log_sink.append("  Payment verified via LLM fallback")

        status = "PAGADO" if payment_verified else "PENDIENTE_REVISION"

        # Internal comments: for SAP Orden de Venta (e.g. "PAGADO / CDMX")
        if payment_verified and payload.get("location"):
            internal_comments = f"{status} / {payload['location']}"
        else:
            comments_parts = [status]
            if parsed.amount is not None:
                comments_parts.append(f"Importe: {parsed.currency} {parsed.raw_amount_str or parsed.amount}")
            if parsed.review_reason and not payment_verified:
                comments_parts.append(parsed.review_reason or "")
            if payload.get("location"):
                comments_parts.append(payload["location"])
            internal_comments = " / ".join(p for p in comments_parts if p)

        return {
            "document_type": "Orden_de_Venta_Update",
            "status": status,
            "payment_verified": payment_verified,
            "internal_comments": internal_comments,
        }
