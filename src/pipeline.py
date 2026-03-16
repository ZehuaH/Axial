"""
Main pipeline for processing WhatsApp conversations into sales quotes.
"""
import json
from typing import Any

from .catalog.matcher import CatalogMatcher
from .conversation.parser import ConversationParser
from .conversation.resolver import ContextResolver
from .conversation.output import QuoteOutput


class QuotePipeline:
    """
    Phase 1 Pipeline: Convert WhatsApp conversation to structured sales quote.
    
    Supports optional LLM fallback for low-confidence matches.
    """
    
    def __init__(
        self,
        enable_llm: bool = False,
        llm_provider: str = "gemini",
        llm_model: str | None = None,
        llm_confidence_threshold: float = 0.75
    ):
        """
        Initialize the quote pipeline.
        
        Args:
            enable_llm: Whether to enable LLM fallback for low-confidence matches
            llm_provider: LLM provider ("openai" or "anthropic")
            llm_model: Model name (defaults to provider's default)
            llm_confidence_threshold: Confidence below which to trigger LLM analysis
        """
        self.parser = ConversationParser()
        self.matcher = CatalogMatcher()
        
        llm_fallback = None
        if enable_llm:
            llm_fallback = self._init_llm_fallback(llm_provider, llm_model)
        
        self.resolver = ContextResolver(
            self.matcher,
            llm_fallback=llm_fallback,
            llm_confidence_threshold=llm_confidence_threshold
        )
    
    def _init_llm_fallback(self, provider: str, model: str | None):
        """Initialize LLM fallback if API key is available."""
        try:
            from .llm.fallback import LLMFallback, LLMConfig
            
            config = LLMConfig(provider=provider)
            if model:
                config.model = model
            
            fallback = LLMFallback(config)
            if fallback.is_available():
                return fallback
            else:
                print("Warning: LLM enabled but no API key found. Set GEMINI_API_KEY, OPENAI_API_KEY, or ANTHROPIC_API_KEY.")
                return None
        except ImportError as e:
            print(f"Warning: Could not initialize LLM fallback: {e}")
            return None
    
    def process(
        self,
        payload: dict,
        minimal_output: bool = False,
        llm_log_sink: list | None = None,
    ) -> dict[str, Any]:
        """
        Process a conversation payload and generate a sales quote.

        Args:
            payload: WhatsApp conversation JSON payload
            minimal_output: If True, return minimal output format
            llm_log_sink: If provided, append LLM log lines (tokens, "LLM not called", etc.)

        Returns:
            Structured quote dictionary
        """
        conversation = self.parser.parse(payload)
        resolved_items = self.resolver.resolve(conversation, llm_log_sink=llm_log_sink)
        quote = QuoteOutput.from_resolved_items(resolved_items)
        return quote.to_dict(minimal=minimal_output)
    
    def process_json(self, json_str: str, minimal_output: bool = False) -> str:
        """
        Process JSON string input and return JSON string output.
        
        Args:
            json_str: JSON string of conversation payload
            minimal_output: If True, return minimal output format
        
        Returns:
            JSON string of quote
        """
        payload = json.loads(json_str)
        result = self.process(payload, minimal_output)
        return json.dumps(result, indent=2, ensure_ascii=False)


def process_conversation(payload: dict, minimal: bool = False) -> dict:
    """Convenience function to process a conversation."""
    pipeline = QuotePipeline()
    return pipeline.process(payload, minimal_output=minimal)
