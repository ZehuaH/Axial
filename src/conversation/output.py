"""
Output generation for sales quotes.
"""
from dataclasses import dataclass, field
from typing import Any

from .resolver import ResolvedItem


@dataclass
class LineItem:
    """A single line item in the quote."""
    sku: str
    qty: int
    confidence: float = 1.0
    needs_review: bool = False
    review_reason: str | None = None
    
    def to_dict(self, include_confidence: bool = True) -> dict[str, Any]:
        """Convert to dictionary for JSON output."""
        result = {
            "sku": self.sku,
            "qty": self.qty,
        }
        
        if include_confidence:
            result["confidence"] = round(self.confidence, 2)
        
        if self.needs_review:
            result["needs_review"] = True
            if self.review_reason:
                result["review_reason"] = self.review_reason
        
        return result


@dataclass
class QuoteOutput:
    """Complete quote output structure."""
    document_type: str = "Oferta_de_Venta"
    currency: str = "MXN"
    line_items: list[LineItem] = field(default_factory=list)
    requires_human_review: bool = False
    review_summary: list[str] = field(default_factory=list)
    
    @classmethod
    def from_resolved_items(
        cls,
        items: list[ResolvedItem],
        currency: str = "MXN"
    ) -> "QuoteOutput":
        """Create QuoteOutput from resolved items."""
        line_items = []
        review_needed = False
        review_summary = []
        
        for item in items:
            line_item = LineItem(
                sku=item.sku,
                qty=item.quantity,
                confidence=item.confidence,
                needs_review=item.needs_review,
                review_reason=item.review_reason
            )
            line_items.append(line_item)
            
            if item.needs_review:
                review_needed = True
                if item.review_reason:
                    review_summary.append(f"{item.sku}: {item.review_reason}")
        
        return cls(
            currency=currency,
            line_items=line_items,
            requires_human_review=review_needed,
            review_summary=review_summary
        )
    
    def to_dict(self, minimal: bool = False) -> dict[str, Any]:
        """
        Convert to dictionary for JSON output.
        
        Args:
            minimal: If True, output minimal format matching expected output
        """
        if minimal:
            return {
                "document_type": self.document_type,
                "currency": self.currency,
                "line_items": [
                    {"sku": item.sku, "qty": item.qty}
                    for item in self.line_items
                ]
            }
        
        result = {
            "document_type": self.document_type,
            "currency": self.currency,
            "line_items": [item.to_dict() for item in self.line_items],
        }
        
        if self.requires_human_review:
            result["requires_human_review"] = True
            result["review_summary"] = self.review_summary
        
        return result
