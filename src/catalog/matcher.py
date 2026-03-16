"""
Catalog matching engine using keyword filtering and fuzzy string matching.
"""
from dataclasses import dataclass
from rapidfuzz import fuzz

from .data import CATALOG, CatalogItem


@dataclass
class MatchResult:
    sku: str
    description: str
    confidence: float
    match_reasons: list[str]


class CatalogMatcher:
    def __init__(self, catalog: list[CatalogItem] | None = None):
        self.catalog = catalog or CATALOG
    
    def match(
        self,
        product_hint: str,
        dimensions: tuple[float, float] | None = None,
        quantity: int | None = None
    ) -> MatchResult | None:
        """
        Match a product description against the catalog.
        
        Args:
            product_hint: Natural language product description (e.g., "lona", "mesh")
            dimensions: Optional (width, length) tuple
            quantity: Optional quantity (used for confidence scoring)
        
        Returns:
            MatchResult with SKU and confidence score, or None if no match
        """
        candidates = self._filter_by_keywords(product_hint)
        
        if not candidates:
            return None
        
        if dimensions:
            dim_candidates = self._filter_by_dimensions(candidates, dimensions)
            if dim_candidates:
                candidates = dim_candidates
        
        return self._rank_and_select(candidates, product_hint, dimensions, quantity)
    
    def _filter_by_keywords(self, product_hint: str) -> list[CatalogItem]:
        """Filter catalog items by keyword match."""
        return [item for item in self.catalog if item.matches_keyword(product_hint)]
    
    def _filter_by_dimensions(
        self,
        candidates: list[CatalogItem],
        dimensions: tuple[float, float]
    ) -> list[CatalogItem]:
        """Filter candidates by dimension match."""
        width, length = dimensions
        return [
            item for item in candidates
            if item.matches_dimensions(width, length)
        ]
    
    def _rank_and_select(
        self,
        candidates: list[CatalogItem],
        product_hint: str,
        dimensions: tuple[float, float] | None,
        quantity: int | None
    ) -> MatchResult:
        """Rank candidates and return the best match with confidence score."""
        best_item = None
        best_score = 0.0
        match_reasons = []
        
        for item in candidates:
            score, reasons = self._calculate_score(
                item, product_hint, dimensions, quantity
            )
            if score > best_score:
                best_score = score
                best_item = item
                match_reasons = reasons
        
        if best_item is None:
            return None
        
        return MatchResult(
            sku=best_item.sku,
            description=best_item.description,
            confidence=best_score,
            match_reasons=match_reasons
        )
    
    def _calculate_score(
        self,
        item: CatalogItem,
        product_hint: str,
        dimensions: tuple[float, float] | None,
        quantity: int | None
    ) -> tuple[float, list[str]]:
        """
        Calculate confidence score for a catalog item match.
        
        Scoring breakdown:
        - Keyword match: 30%
        - Fuzzy string similarity: 30%
        - Dimension match: 30%
        - Quantity present: 10%
        """
        score = 0.0
        reasons = []
        
        # Keyword match (30%)
        if item.matches_keyword(product_hint):
            score += 0.30
            reasons.append("keyword_match")
        
        # Fuzzy string similarity (30%)
        fuzzy_score = fuzz.partial_ratio(
            product_hint.lower(),
            item.description.lower()
        ) / 100.0
        score += fuzzy_score * 0.30
        if fuzzy_score > 0.5:
            reasons.append(f"fuzzy_match:{fuzzy_score:.2f}")
        
        # Dimension match (30%)
        if dimensions:
            width, length = dimensions
            if item.matches_dimensions(width, length):
                score += 0.30
                reasons.append("exact_dimension_match")
            elif item.dimensions:
                cat_width, cat_length = item.dimensions
                if abs(cat_width - width) < 0.2:
                    score += 0.15
                    reasons.append("partial_dimension_match")
        else:
            score += 0.10
            reasons.append("no_dimension_provided")
        
        # Quantity present (10%)
        if quantity is not None and quantity > 0:
            score += 0.10
            reasons.append("quantity_specified")
        
        return min(score, 1.0), reasons
