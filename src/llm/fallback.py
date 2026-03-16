"""
LLM fallback for low-confidence product matching.
Only invoked when deterministic matching confidence is below threshold.
"""
import json
import os
from dataclasses import dataclass
from typing import Any

from ..catalog.data import CATALOG, CatalogItem


@dataclass
class LLMConfig:
    """Configuration for LLM fallback."""
    provider: str = "gemini"  # "openai", "anthropic", or "gemini"
    model: str | None = None  # Auto-selected based on provider if None
    confidence_threshold: float = 0.75
    api_key: str | None = None
    
    def __post_init__(self):
        # Auto-select model based on provider
        if self.model is None:
            if self.provider == "openai":
                self.model = "gpt-4o-mini"
            elif self.provider == "anthropic":
                self.model = "claude-3-haiku-20240307"
            elif self.provider == "gemini":
                self.model = "gemini-2.5-flash"
        
        # Auto-detect API key from environment
        if self.api_key is None:
            if self.provider == "openai":
                self.api_key = os.getenv("OPENAI_API_KEY")
            elif self.provider == "anthropic":
                self.api_key = os.getenv("ANTHROPIC_API_KEY")
            elif self.provider == "gemini":
                self.api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")


@dataclass
class LLMMatchResult:
    """Result from LLM analysis."""
    sku: str | None
    confidence: float
    reasoning: str
    raw_response: dict | None = None


class LLMFallback:
    """
    LLM-based product matching fallback.
    
    Key features:
    - Only selects from valid catalog SKUs (prevents hallucination)
    - Provides reasoning for match decisions
    - Returns structured output with confidence scores
    """
    
    def __init__(self, config: LLMConfig | None = None):
        self.config = config or LLMConfig()
        self._client = None
    
    @property
    def client(self):
        """Lazy initialization of API client."""
        if self._client is None:
            self._client = self._init_client()
        return self._client
    
    def _init_client(self):
        """Initialize the appropriate API client."""
        if self.config.provider == "openai":
            try:
                from openai import OpenAI
                return OpenAI(api_key=self.config.api_key)
            except ImportError:
                raise ImportError("openai package not installed. Run: pip install openai")
        elif self.config.provider == "anthropic":
            try:
                import anthropic
                return anthropic.Anthropic(api_key=self.config.api_key)
            except ImportError:
                raise ImportError("anthropic package not installed. Run: pip install anthropic")
        elif self.config.provider == "gemini":
            try:
                from google import genai
                client = genai.Client(api_key=self.config.api_key)
                return client
            except ImportError:
                raise ImportError("google-genai package not installed. Run: pip install google-genai")
        else:
            raise ValueError(f"Unsupported provider: {self.config.provider}")
    
    def analyze(
        self,
        product_hint: str,
        conversation_context: list[str],
        current_match_sku: str | None = None,
        current_confidence: float = 0.0,
        log_sink: list | None = None,
    ) -> LLMMatchResult:
        """
        Analyze a low-confidence match using LLM.

        Args:
            product_hint: Extracted product description
            conversation_context: List of relevant message texts
            current_match_sku: SKU from deterministic matching (if any)
            current_confidence: Confidence from deterministic matching
            log_sink: If provided, append LLM log lines (e.g. tokens)
        """
        if not self.config.api_key:
            return LLMMatchResult(
                sku=current_match_sku,
                confidence=current_confidence,
                reasoning="LLM analysis skipped: No API key configured"
            )
        prompt = self._build_prompt(
            product_hint,
            conversation_context,
            current_match_sku,
            current_confidence
        )
        try:
            response = self._call_llm(prompt, log_sink=log_sink)
            result, invalid_sku = self._parse_response(
                response, current_match_sku, current_confidence
            )
            # If LLM returned a non-catalog SKU, retry once with catalog re-sent and stressed
            if invalid_sku is not None:
                retry_prompt = self._build_retry_prompt(
                    product_hint,
                    conversation_context,
                    invalid_sku,
                    current_match_sku,
                    current_confidence,
                )
                if log_sink is not None:
                    log_sink.append(f"  LLM returned invalid SKU {invalid_sku!r}, retrying with catalog re-sent")
                retry_response = self._call_llm(retry_prompt, log_sink=log_sink)
                result, still_invalid = self._parse_response(
                    retry_response, current_match_sku, current_confidence
                )
                if still_invalid is not None and log_sink is not None:
                    log_sink.append(f"  LLM retry still invalid {still_invalid!r}, using fallback")
            return result
        except Exception as e:
            return LLMMatchResult(
                sku=current_match_sku,
                confidence=current_confidence,
                reasoning=f"LLM analysis failed: {str(e)}"
            )
    
    def _build_prompt(
        self,
        product_hint: str,
        conversation_context: list[str],
        current_match_sku: str | None,
        current_confidence: float
    ) -> str:
        """Build the prompt for LLM analysis."""
        catalog_info = self._format_catalog()
        context_str = "\n".join(f"- {msg}" for msg in conversation_context)
        
        return f"""You are a product matching assistant for a printing materials distributor.

## Task
Analyze the customer's request and match it to the correct product SKU from our catalog.

## Product Catalog (ONLY select from these SKUs)
{catalog_info}

## Customer Conversation Context
{context_str}

## Extracted Product Request
Product hint: "{product_hint}"
Current best match: {current_match_sku or "None"} (confidence: {current_confidence:.2f})

## Instructions
1. Analyze the conversation to understand what product the customer wants
2. Consider Spanish colloquialisms and abbreviations
3. Match dimensions if mentioned (e.g., "3.20 x 100" means 3.20m width x 100m length)
4. You MUST select a SKU from the catalog above or return null if no match
5. DO NOT invent or hallucinate SKUs

## Response Format (JSON only)
{{
  "sku": "SKU_CODE or null",
  "confidence": 0.0 to 1.0,
  "reasoning": "Brief explanation of your match decision"
}}

Respond with JSON only, no other text."""

    def _build_retry_prompt(
        self,
        product_hint: str,
        conversation_context: list[str],
        invalid_sku_returned: str,
        current_match_sku: str | None,
        current_confidence: float,
    ) -> str:
        """Build retry prompt when LLM returned an SKU not in catalog. Re-send catalog and stress valid SKUs only."""
        catalog_info = self._format_catalog()
        valid_skus = [item.sku for item in CATALOG]
        context_str = "\n".join(f"- {msg}" for msg in conversation_context)
        return f"""You are a product matching assistant. You previously returned the SKU "{invalid_sku_returned}", which is NOT in our catalog.

You MUST choose exactly one SKU from the list below, or return "sku": null if no match.

## Valid catalog (ONLY these SKUs are accepted)
{catalog_info}

Valid SKU codes are: {", ".join(valid_skus)}

## Customer conversation
{context_str}

## Product hint
"{product_hint}"
Current best match from rules: {current_match_sku or "None"} (confidence: {current_confidence:.2f})

## Response (JSON only)
{{
  "sku": "ONE_OF_THE_VALID_SKUS_ABOVE or null",
  "confidence": 0.0 to 1.0,
  "reasoning": "Brief explanation"
}}

Respond with JSON only."""
    
    def _format_catalog(self) -> str:
        """Format catalog for prompt inclusion."""
        lines = []
        for item in CATALOG:
            dims = f"{item.dimensions[0]}x{item.dimensions[1]}" if item.dimensions else "N/A"
            lines.append(
                f"- SKU: {item.sku}\n"
                f"  Description: {item.description}\n"
                f"  Dimensions: {dims}\n"
                f"  Keywords: {', '.join(item.keywords)}"
            )
        return "\n".join(lines)
    
    def _call_llm(self, prompt: str, log_sink: list | None = None) -> dict[str, Any]:
        """Call the LLM API and return parsed response."""
        if self.config.provider == "openai":
            return self._call_openai(prompt, log_sink=log_sink)
        elif self.config.provider == "anthropic":
            return self._call_anthropic(prompt, log_sink=log_sink)
        elif self.config.provider == "gemini":
            return self._call_gemini(prompt, log_sink=log_sink)
        else:
            raise ValueError(f"Unsupported provider: {self.config.provider}")

    def _append_usage(self, log_sink: list | None, kind: str, response: Any) -> None:
        """Append usage/token info to log_sink when available (for debug)."""
        if not log_sink:
            return
        usage = getattr(response, "usage_metadata", None) or getattr(
            response, "usage", None
        )
        inp = out = None
        if usage:
            inp = getattr(usage, "prompt_token_count", None) or getattr(
                usage, "input_tokens", None
            )
            out = getattr(usage, "candidates_token_count", None) or getattr(
                usage, "output_tokens", None
            )
        log_sink.append(f"LLM called ({kind})")
        log_sink.append(f"  input_tokens={inp}, output_tokens={out}")

    def _call_openai(self, prompt: str, log_sink: list | None = None) -> dict[str, Any]:
        """Call OpenAI API."""
        response = self.client.chat.completions.create(
            model=self.config.model,
            messages=[
                {"role": "system", "content": "You are a product matching assistant. Respond with JSON only."},
                {"role": "user", "content": prompt}
            ],
            temperature=0.1,
            max_tokens=500,
            response_format={"type": "json_object"}
        )
        self._append_usage(log_sink, "fallback", response)
        content = response.choices[0].message.content
        return json.loads(content)
    
    def _call_anthropic(self, prompt: str, log_sink: list | None = None) -> dict[str, Any]:
        """Call Anthropic API."""
        response = self.client.messages.create(
            model=self.config.model,
            max_tokens=500,
            messages=[
                {"role": "user", "content": prompt}
            ]
        )
        self._append_usage(log_sink, "fallback", response)
        content = response.content[0].text
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            import re
            json_match = re.search(r'\{.*\}', content, re.DOTALL)
            if json_match:
                return json.loads(json_match.group())
            raise ValueError("Could not parse JSON from response")

    def _call_gemini(self, prompt: str, log_sink: list | None = None) -> dict[str, Any]:
        """Call Google Gemini API."""
        import re
        from google.genai import types

        response = self.client.models.generate_content(
            model=self.config.model,
            contents=prompt,
            config=types.GenerateContentConfig(
                temperature=0.1,
                max_output_tokens=500,
                response_mime_type="application/json"
            )
        )
        self._append_usage(log_sink, "fallback", response)
        content = response.text
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            json_match = re.search(r'\{.*\}', content, re.DOTALL)
            if json_match:
                return json.loads(json_match.group())
            raise ValueError("Could not parse JSON from response")
    
    def _parse_response(
        self,
        response: dict[str, Any],
        fallback_sku: str | None,
        fallback_confidence: float
    ) -> tuple[LLMMatchResult, str | None]:
        """
        Parse and validate LLM response.
        Returns (result, invalid_sku). invalid_sku is the SKU string if LLM returned a non-catalog SKU (caller may retry with catalog re-sent).
        """
        sku = response.get("sku")
        confidence = response.get("confidence", 0.0)
        reasoning = response.get("reasoning", "No reasoning provided")
        valid_skus = {item.sku for item in CATALOG}

        if sku and sku not in valid_skus:
            return (
                LLMMatchResult(
                    sku=fallback_sku,
                    confidence=fallback_confidence,
                    reasoning=f"LLM returned invalid SKU '{sku}', falling back to deterministic match",
                    raw_response=response
                ),
                sku,
            )

        return (
            LLMMatchResult(
                sku=sku,
                confidence=float(confidence),
                reasoning=reasoning,
                raw_response=response
            ),
            None,
        )
    
    def is_available(self) -> bool:
        """Check if LLM fallback is available (API key configured)."""
        return bool(self.config.api_key)
