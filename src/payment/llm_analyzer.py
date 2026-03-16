"""
Phase 2 LLM fallback: analyze payment receipt when deterministic extraction fails.
Supports text-only and, for Gemini, PDF/image input for vision-based analysis.
"""
import base64
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .parser import ReceiptParseResult


@dataclass
class PaymentLLMResult:
    """Result from LLM receipt analysis."""
    is_receipt: bool
    amount: float | None
    currency: str
    confidence: float
    reasoning: str = ""


def _get_pdf_first_page_base64(pdf_path: str | Path) -> str | None:
    """Render first page of PDF to PNG and return base64, or None."""
    path = Path(pdf_path)
    if not path.exists():
        return None
    try:
        import fitz
        from PIL import Image
        import io
        doc = fitz.open(path)
        if len(doc) == 0:
            doc.close()
            return None
        page = doc[0]
        pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        img = Image.frombytes("RGB", [pix.width, pix.height], pix.samples)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        doc.close()
        return base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception:
        return None


def _get_pdf_base64_from_payload(payload: dict) -> str | None:
    """Get base64 image of first PDF page from payload (pdf_path or pdf_base64)."""
    if not payload:
        return None
    if "pdf_path" in payload and payload["pdf_path"]:
        path = Path(payload["pdf_path"])
        if path.exists():
            return _get_pdf_first_page_base64(path)
    if "pdf_base64" in payload and payload["pdf_base64"]:
        try:
            raw = base64.b64decode(payload["pdf_base64"], validate=True)
        except Exception:
            return None
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
            f.write(raw)
            path = f.name
        try:
            return _get_pdf_first_page_base64(path)
        finally:
            Path(path).unlink(missing_ok=True)
    if "image_base64" in payload and payload["image_base64"]:
        return payload["image_base64"]
    return None


RECEIPT_LLM_PROMPT_TEXT = """You are a payment receipt analyst. Determine if the following text is from a bank transfer/payment receipt (comprobante de pago, traspaso, etc.) and extract the payment amount (Importe) if present.

Return JSON only, no other text:
{
  "is_receipt": true or false,
  "amount": number or null,
  "currency": "MXN",
  "confidence": 0.0 to 1.0,
  "reasoning": "Brief explanation"
}

Text to analyze:
---
{text}
---
"""

RECEIPT_LLM_PROMPT_IMAGE = """You are a payment receipt analyst. This image is a document (possibly a bank transfer receipt / comprobante de pago). Determine:
1. Is it a payment receipt (comprobante de traspaso, transfer receipt)?
2. If yes, what is the payment amount (Importe)? Extract the number only.

Return JSON only, no other text:
{
  "is_receipt": true or false,
  "amount": number or null,
  "currency": "MXN",
  "confidence": 0.0 to 1.0,
  "reasoning": "Brief explanation"
}
"""


class PaymentReceiptLLM:
    """
    LLM-based analysis of payment receipts when deterministic parsing fails.
    Uses Gemini by default (supports text and image); can use OpenAI for text-only.
    """

    def __init__(
        self,
        provider: str = "gemini",
        api_key: str | None = None,
        model: str | None = None,
    ):
        self.provider = provider
        self.api_key = api_key or (
            os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
            if provider == "gemini"
            else os.getenv("OPENAI_API_KEY")
        )
        if model:
            self.model = model
        elif provider == "gemini":
            self.model = "gemini-2.5-flash"
        else:
            self.model = "gpt-4o-mini"
        self._client = None

    @property
    def client(self):
        if self._client is None:
            self._client = self._init_client()
        return self._client

    def _init_client(self):
        if self.provider == "gemini":
            try:
                from google import genai
                return genai.Client(api_key=self.api_key)
            except ImportError:
                return None
        if self.provider == "openai":
            try:
                from openai import OpenAI
                return OpenAI(api_key=self.api_key)
            except ImportError:
                return None
        return None

    def is_available(self) -> bool:
        return bool(self.api_key and self._init_client() is not None)

    def analyze_text(self, text: str, log_sink: list | None = None) -> PaymentLLMResult | None:
        """Analyze receipt from extracted text. Returns None if LLM unavailable or fails."""
        if not text or not text.strip():
            return None
        prompt = RECEIPT_LLM_PROMPT_TEXT.format(text=text[:8000])
        try:
            if self.provider == "gemini":
                response = self._call_gemini_text(prompt, log_sink=log_sink)
            else:
                response = self._call_openai_text(prompt, log_sink=log_sink)
            return self._parse_response(response)
        except Exception as e:
            if log_sink is not None:
                log_sink.append(f"  Payment LLM analyze_text failed: {e}")
            return None

    def analyze_document(
        self,
        payload: dict,
        extracted_text: str,
        log_sink: list | None = None,
    ) -> PaymentLLMResult | None:
        """
        Analyze receipt from document: use image/PDF when text is missing or parse failed.
        Prefer vision (Gemini image) when we have PDF/image and little or no text.
        """
        img_b64 = _get_pdf_base64_from_payload(payload)
        if img_b64 and self.provider == "gemini" and (not extracted_text or len(extracted_text.strip()) < 50):
            try:
                response = self._call_gemini_image(img_b64, log_sink=log_sink)
                return self._parse_response(response)
            except Exception as e:
                if log_sink is not None:
                    log_sink.append(f"  Payment LLM analyze_document (image) failed: {e}")
        if extracted_text and extracted_text.strip():
            return self.analyze_text(extracted_text, log_sink=log_sink)
        return None

    def _call_gemini_text(self, prompt: str, log_sink: list | None = None) -> dict:
        from google.genai import types
        response = self.client.models.generate_content(
            model=self.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=500,
                response_mime_type="application/json",
            ),
        )
        if log_sink is not None:
            usage = getattr(response, "usage_metadata", None)
            if usage:
                log_sink.append(f"  Payment LLM (Gemini text) tokens: {getattr(usage, 'prompt_token_count', '?')} in, {getattr(usage, 'candidates_token_count', '?')} out")
        return json.loads(response.text)

    def _call_gemini_image(self, image_base64: str, log_sink: list | None = None) -> dict:
        from google.genai import types
        part_image = types.Part.from_bytes(
            data=base64.b64decode(image_base64),
            mime_type="image/png",
        )
        response = self.client.models.generate_content(
            model=self.model,
            contents=[part_image, RECEIPT_LLM_PROMPT_IMAGE],
            config=types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=500,
                response_mime_type="application/json",
            ),
        )
        if log_sink is not None:
            log_sink.append("  Payment LLM (Gemini vision) called for PDF/image")
            usage = getattr(response, "usage_metadata", None)
            if usage:
                log_sink.append(f"  Payment LLM tokens: {getattr(usage, 'prompt_token_count', '?')} in, {getattr(usage, 'candidates_token_count', '?')} out")
        return json.loads(response.text)

    def _call_openai_text(self, prompt: str, log_sink: list | None = None) -> dict:
        response = self.client.chat.completions.create(
            model=self.model,
            messages=[
                {"role": "system", "content": "You are a payment receipt analyst. Respond with JSON only."},
                {"role": "user", "content": prompt},
            ],
            temperature=0.1,
            max_tokens=500,
            response_format={"type": "json_object"},
        )
        if log_sink is not None:
            u = getattr(response, "usage", None)
            if u:
                log_sink.append(f"  Payment LLM (OpenAI) tokens: {getattr(u, 'prompt_tokens', '?')} in, {getattr(u, 'completion_tokens', '?')} out")
        return json.loads(response.choices[0].message.content)

    def _parse_response(self, data: dict) -> PaymentLLMResult:
        is_receipt = bool(data.get("is_receipt", False))
        amount = data.get("amount")
        if amount is not None:
            try:
                amount = float(amount)
            except (TypeError, ValueError):
                amount = None
        if amount is not None and amount <= 0:
            amount = None
        currency = str(data.get("currency", "MXN")).strip() or "MXN"
        confidence = float(data.get("confidence", 0.5))
        confidence = max(0.0, min(1.0, confidence))
        reasoning = str(data.get("reasoning", ""))
        return PaymentLLMResult(
            is_receipt=is_receipt,
            amount=amount,
            currency=currency,
            confidence=confidence,
            reasoning=reasoning,
        )


def receipt_parse_result_from_llm(llm_result: PaymentLLMResult) -> ReceiptParseResult:
    """Convert PaymentLLMResult to ReceiptParseResult for pipeline merge."""
    return ReceiptParseResult(
        is_receipt=llm_result.is_receipt,
        amount=llm_result.amount,
        currency=llm_result.currency,
        raw_amount_str=str(llm_result.amount) if llm_result.amount is not None else None,
        confidence=llm_result.confidence,
        match_reasons=[f"llm: {llm_result.reasoning}"],
        needs_review=llm_result.confidence < 0.7,
        review_reason=f"LLM-verified: {llm_result.reasoning}" if llm_result.confidence < 0.9 else None,
    )
