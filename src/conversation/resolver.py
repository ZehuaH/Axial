"""
Context resolver - tracks and merges product information across multiple messages.
"""
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .parser import Message, ParsedConversation
from .intent import IntentExtractor, ProductIntent
from ..catalog.matcher import CatalogMatcher, MatchResult

if TYPE_CHECKING:
    from ..llm.fallback import LLMFallback, LLMConfig


@dataclass
class PendingItem:
    """A product item being accumulated across messages."""
    product_hint: str
    quantity: int | None = None
    dimensions: tuple[float, float] | None = None
    dimension_options: list[float] = field(default_factory=list)
    source_messages: list[int] = field(default_factory=list)
    
    def is_complete(self) -> bool:
        """Check if we have enough info to match against catalog."""
        return self.product_hint and self.quantity is not None
    
    def merge(self, intent: ProductIntent):
        """Merge new intent information into this pending item."""
        if intent.quantity is not None and self.quantity is None:
            self.quantity = intent.quantity
        
        if intent.dimensions and not self.dimensions:
            self.dimensions = intent.dimensions
        
        if intent.dimension_options:
            for opt in intent.dimension_options:
                if opt not in self.dimension_options:
                    self.dimension_options.append(opt)
        
        if intent.source_message_idx not in self.source_messages:
            self.source_messages.append(intent.source_message_idx)


@dataclass
class ResolvedItem:
    """A fully resolved line item ready for output."""
    sku: str
    quantity: int
    confidence: float
    match_reasons: list[str]
    source_messages: list[int]
    needs_review: bool = False
    review_reason: str | None = None


class ContextResolver:
    """
    Resolve product intents across a multi-turn conversation.
    
    Handles:
    - Accumulating product details from multiple messages
    - Attributing orphan quantities to pending products
    - Resolving dimension ambiguities
    - LLM fallback for low-confidence matches
    """
    
    def __init__(
        self,
        matcher: CatalogMatcher | None = None,
        llm_fallback: "LLMFallback | None" = None,
        llm_confidence_threshold: float = 0.75
    ):
        self.matcher = matcher or CatalogMatcher()
        self.extractor = IntentExtractor()
        self.pending_items: dict[str, PendingItem] = {}
        self.last_mentioned_product: str | None = None
        self.last_outbound_product: str | None = None
        self.llm_fallback = llm_fallback
        self.llm_confidence_threshold = llm_confidence_threshold
        self._conversation_messages: list[str] = []
    
    def resolve(
        self,
        conversation: ParsedConversation,
        llm_log_sink: list | None = None,
    ) -> list[ResolvedItem]:
        """
        Process entire conversation and return resolved line items.

        Args:
            conversation: Parsed conversation object
            llm_log_sink: If provided, append LLM log lines (tokens, "LLM not called", etc.)

        Returns:
            List of ResolvedItem objects ready for quote generation
        """
        if llm_log_sink is not None:
            llm_log_sink.clear()
        self.pending_items.clear()
        self.last_mentioned_product = None
        self.last_outbound_product = None
        self._conversation_messages = [msg.text for msg in conversation.messages]

        for message in conversation.messages:
            self._process_message(message)

        resolved = self._finalize_items(llm_log_sink=llm_log_sink)

        if not resolved and self._conversation_messages:
            llm_results = self._try_llm_full_analysis(llm_log_sink=llm_log_sink)
            if llm_results:
                resolved = llm_results

        if llm_log_sink is not None and len(llm_log_sink) == 0:
            llm_log_sink.append("LLM not called")

        return resolved
    
    def _process_message(self, message: Message):
        """Process a single message and update pending items."""
        if message.is_outbound:
            self._process_outbound(message)
            return
        
        intents = self.extractor.extract_from_message(message)
        
        for intent in intents:
            self._process_intent(intent)
    
    def _process_outbound(self, message: Message):
        """
        Process outbound message to track context.
        Used for attributing quantities mentioned in subsequent inbound messages.
        """
        text = message.text.lower()
        
        for product in ["lona", "mesh", "microperforado"]:
            if product in text:
                self.last_outbound_product = product
                break
    
    def _process_intent(self, intent: ProductIntent):
        """Process a single product intent."""
        if not intent.product_hint:
            self._handle_orphan_quantity(intent)
            return
        
        product = intent.product_hint
        self.last_mentioned_product = product
        
        if product in self.pending_items:
            self.pending_items[product].merge(intent)
        else:
            self.pending_items[product] = PendingItem(
                product_hint=product,
                quantity=intent.quantity,
                dimensions=intent.dimensions,
                dimension_options=intent.dimension_options,
                source_messages=[intent.source_message_idx]
            )
    
    def _handle_orphan_quantity(self, intent: ProductIntent):
        """
        Handle a quantity without an associated product.
        Attribute it to the most likely pending item.
        """
        if intent.quantity is None:
            return
        
        target_product = None
        
        if self.last_outbound_product and self.last_outbound_product in self.pending_items:
            pending = self.pending_items[self.last_outbound_product]
            if pending.quantity is None:
                target_product = self.last_outbound_product
        
        if not target_product:
            for product, pending in self.pending_items.items():
                if pending.quantity is None:
                    target_product = product
                    break
        
        if target_product:
            self.pending_items[target_product].quantity = intent.quantity
            self.pending_items[target_product].source_messages.append(intent.source_message_idx)
    
    def _conversation_has_wind_building_context(self) -> bool:
        """True if any message mentions building, facade, or wind (Mesh use case)."""
        keywords = ("viento", "fachada", "edificio", "edificios", "construccion")
        combined = " ".join(self._conversation_messages).lower()
        return any(k in combined for k in keywords)

    def _finalize_items(
        self,
        llm_log_sink: list | None = None,
    ) -> list[ResolvedItem]:
        """Convert pending items to resolved items by matching against catalog."""
        resolved = []

        for product, pending in self.pending_items.items():
            dimensions = self._resolve_dimensions(pending)

            match_result = self.matcher.match(
                product_hint=pending.product_hint,
                dimensions=dimensions,
                quantity=pending.quantity
            )

            if match_result is None:
                continue

            final_sku = match_result.sku
            final_confidence = match_result.confidence
            match_reasons = list(match_result.match_reasons)
            needs_review = False
            review_reason = None

            # Deterministic override: building/facade/wind context -> prefer Mesh over Frontlit
            if (
                final_sku == "ALFSTC-013-320100"
                and self._conversation_has_wind_building_context()
            ):
                mesh_match = self.matcher.match(
                    product_hint="mesh",
                    dimensions=dimensions,
                    quantity=pending.quantity,
                )
                if mesh_match and mesh_match.sku == "RLMCLC-0909-320100":
                    final_sku = mesh_match.sku
                    final_confidence = mesh_match.confidence
                    match_reasons.append("override: edificio/fachada/viento -> Mesh")

            if match_result.confidence < self.llm_confidence_threshold:
                llm_result = self._try_llm_fallback(
                    pending,
                    match_result.sku,
                    match_result.confidence,
                    llm_log_sink=llm_log_sink,
                )
                if llm_result:
                    final_sku = llm_result["sku"]
                    final_confidence = llm_result["confidence"]
                    match_reasons.append(f"llm_analysis: {llm_result['reasoning']}")
                    
                    if final_confidence < 0.7:
                        needs_review = True
                        review_reason = f"LLM confidence still low ({final_confidence:.2f}): {llm_result['reasoning']}"
            
            # Other review conditions
            if not needs_review:
                if final_confidence < 0.7:
                    needs_review = True
                    review_reason = f"Low confidence match ({final_confidence:.2f})"
                elif pending.quantity is None:
                    needs_review = True
                    review_reason = "Quantity not specified"
                elif len(pending.dimension_options) > 1 and dimensions:
                    needs_review = True
                    selected = f"{dimensions[0]}x{dimensions[1]}"
                    options = ", ".join(str(o) for o in pending.dimension_options)
                    review_reason = f"Multiple dimensions mentioned ({options}), selected {selected}"
            
            resolved.append(ResolvedItem(
                sku=final_sku,
                quantity=pending.quantity or 0,
                confidence=final_confidence,
                match_reasons=match_reasons,
                source_messages=pending.source_messages,
                needs_review=needs_review,
                review_reason=review_reason
            ))
        
        return resolved
    
    def _try_llm_fallback(
        self,
        pending: PendingItem,
        current_sku: str | None,
        current_confidence: float,
        llm_log_sink: list | None = None,
    ) -> dict | None:
        """
        Attempt LLM analysis for low-confidence match.

        Returns dict with sku, confidence, reasoning or None if LLM not available.
        """
        if not self.llm_fallback:
            return None
        if not self.llm_fallback.is_available():
            return None

        context = [
            self._conversation_messages[idx]
            for idx in pending.source_messages
            if idx < len(self._conversation_messages)
        ]
        result = self.llm_fallback.analyze(
            product_hint=pending.product_hint,
            conversation_context=context,
            current_match_sku=current_sku,
            current_confidence=current_confidence,
            log_sink=llm_log_sink,
        )
        
        if result.sku:
            return {
                "sku": result.sku,
                "confidence": result.confidence,
                "reasoning": result.reasoning
            }
        
        return None
    
    def _try_llm_full_analysis(
        self,
        llm_log_sink: list | None = None,
    ) -> list[ResolvedItem]:
        """
        Use LLM to analyze the full conversation when no products were detected.
        Uses session-based approach: system prompt sent once, queries are minimal.
        """
        if not self.llm_fallback or not self.llm_fallback.is_available():
            return []

        inbound_messages = [msg for msg in self._conversation_messages if msg]
        if not inbound_messages:
            return []

        from ..catalog.data import CATALOG
        from ..llm.session import get_llm_session

        session = get_llm_session(
            provider=self.llm_fallback.config.provider,
            model=self.llm_fallback.config.model,
            api_key=self.llm_fallback.config.api_key
        )
        if llm_log_sink is not None:
            llm_log_sink.append("LLM full analysis (no products detected by rules)")
        if not session.initialize():
            if llm_log_sink is not None:
                llm_log_sink.append("LLM session init failed")
            return []

        conversation_text = " | ".join(inbound_messages)
        user_query = f"Customer: {conversation_text}"
        data = session.query(user_query, log_sink=llm_log_sink)
        
        if not data:
            if llm_log_sink is not None:
                llm_log_sink.append("  LLM full analysis: data is None, returning []")
            return []
        
        # Accept both "items" (prompt format) and "line_items" (quote format) from LLM
        raw_items = data.get("items", []) or data.get("line_items", [])
        if llm_log_sink is not None:
            llm_log_sink.append(f"  Resolver: data keys={list(data.keys())}, raw_items count={len(raw_items)}")
        valid_skus = {item.sku for item in CATALOG}
        resolved = []
        
        for item in raw_items:
            if not isinstance(item, dict):
                if llm_log_sink is not None:
                    llm_log_sink.append(f"  Resolver: skip non-dict item {type(item)!r}")
                continue
            sku = item.get("sku")
            if sku and sku in valid_skus:
                qty = item.get("qty") or item.get("quantity", 1)
                try:
                    qty = int(qty) if qty is not None else 1
                except (TypeError, ValueError):
                    qty = 1
                conf = item.get("conf") or item.get("confidence", 0.7)
                try:
                    conf = float(conf) if conf is not None else 0.7
                except (TypeError, ValueError):
                    conf = 0.7
                reason = item.get("reason") or item.get("reasoning", "LLM matched")
                
                resolved.append(ResolvedItem(
                    sku=sku,
                    quantity=qty,
                    confidence=conf,
                    match_reasons=[f"llm_analysis: {reason}"],
                    source_messages=list(range(len(inbound_messages))),
                    needs_review=True,
                    review_reason="Matched by LLM (no keyword detection)"
                ))
            elif llm_log_sink is not None and sku:
                llm_log_sink.append(f"  Resolver: SKU {sku!r} not in catalog (valid={list(valid_skus)})")
        
        if llm_log_sink is not None and not resolved and raw_items:
            llm_log_sink.append("  Resolver: no valid items after filtering (check SKU names)")
        return resolved
    
    def _resolve_dimensions(self, pending: PendingItem) -> tuple[float, float] | None:
        """
        Resolve dimensions from pending item.
        If full dimensions exist, use them.
        Otherwise, try to match dimension options against catalog.
        """
        if pending.dimensions:
            return pending.dimensions
        
        if not pending.dimension_options:
            return None
        
        for width in pending.dimension_options:
            for length in [50, 100]:
                match = self.matcher.match(
                    product_hint=pending.product_hint,
                    dimensions=(width, length)
                )
                if match and match.confidence > 0.7:
                    return (width, length)
        
        if pending.dimension_options:
            return (pending.dimension_options[0], 50)
        
        return None
