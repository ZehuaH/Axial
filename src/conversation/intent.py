"""
Intent extraction from conversation messages using regex patterns.
"""
import re
from dataclasses import dataclass, field

from .parser import Message


@dataclass
class ProductIntent:
    """Represents an extracted product intent from a message."""
    product_hint: str
    quantity: int | None = None
    dimensions: tuple[float, float] | None = None
    dimension_options: list[float] = field(default_factory=list)
    source_message_idx: int = 0
    raw_text: str = ""


# Regex patterns for quantity extraction
QUANTITY_PATTERNS = [
    r"(\d+)\s*(?:rollos?|piezas?|pzas?|unidades?|lonas?)",  # "20 rollos", "5 piezas", "3 lonas"
    r"(?:necesitamos?|necesito|quiero|queremos|cotizar|dame)\s*(\d+)",  # "necesitamos 5", "necesito 3"
    r"(\d+)\s*(?:de\s+)?(?:cada|c/u)",  # "10 de cada"
]

# Regex patterns for dimension extraction
DIMENSION_PATTERNS = [
    # Full dimensions: "3.20 x 100", "1.37x50"
    r"(\d+(?:[.,]\d+)?)\s*[xX×]\s*(\d+(?:[.,]\d+)?)\s*(?:m(?:ts?)?\.?)?",
    # Width only with "de": "de 1.37 m", "de 3.20"
    r"de\s+(\d+(?:[.,]\d+)?)\s*(?:m(?:ts?)?\.?)?(?:\s+y\s+(\d+(?:[.,]\d+)?))?",
]

# Product keyword mapping
PRODUCT_KEYWORDS = {
    "lona": ["lona", "frontlit", "banner", "vinilo"],
    "mesh": ["mesh", "malla"],
    "microperforado": ["microperforado", "micro perforado", "microperf", "perforado"],
}


class IntentExtractor:
    """Extract product intents from conversation messages."""
    
    def extract_from_message(self, message: Message) -> list[ProductIntent]:
        """
        Extract all product intents from a single message.
        
        Args:
            message: Parsed message object
        
        Returns:
            List of ProductIntent objects found in the message
        """
        text = message.text
        intents = []
        
        products_found = self._detect_products(text)
        quantities = self._extract_quantities(text)
        dimensions = self._extract_dimensions(text)
        
        if not products_found:
            if quantities:
                intents.append(ProductIntent(
                    product_hint="",
                    quantity=quantities[0],
                    source_message_idx=message.index,
                    raw_text=text
                ))
            return intents
        
        # Parse product segments to correctly associate quantities and dimensions
        product_segments = self._segment_by_product(text, products_found)
        
        for product in products_found:
            segment = product_segments.get(product, "")
            
            # Extract quantity specific to this product segment
            segment_qty = self._extract_quantities(segment)
            qty = segment_qty[0] if segment_qty else None
            
            # Extract dimensions specific to this product segment
            segment_dims = self._extract_dimensions(segment)
            dim = segment_dims[0] if segment_dims else None
            
            # Dimension options only for products that have "de X y Y" pattern nearby
            dim_options = self._extract_dimension_options(segment, product)
            
            intents.append(ProductIntent(
                product_hint=product,
                quantity=qty,
                dimensions=dim,
                dimension_options=dim_options,
                source_message_idx=message.index,
                raw_text=segment or text
            ))
        
        return intents
    
    def _segment_by_product(self, text: str, products: list[str]) -> dict[str, str]:
        """
        Segment text by product mentions to correctly associate quantities/dimensions.
        E.g., "20 rollos lona 3.20x100, 5 rollos mesh 3.20x100"
        -> {"lona": "20 rollos lona 3.20x100", "mesh": "5 rollos mesh 3.20x100"}
        """
        segments = {}
        text_lower = text.lower()
        
        # Find positions of each product mention
        positions = []
        for product in products:
            keywords = PRODUCT_KEYWORDS.get(product, [product])
            for kw in keywords:
                pos = text_lower.find(kw)
                if pos != -1:
                    positions.append((pos, product))
                    break
        
        # Sort by position
        positions.sort(key=lambda x: x[0])
        
        # Extract segments
        for i, (pos, product) in enumerate(positions):
            # Find the start of this segment (look backwards for quantity)
            start = max(0, pos - 30)  # Look back up to 30 chars for quantity
            
            # Find a better start by looking for previous segment end or comma/period
            for j in range(pos - 1, start - 1, -1):
                if j < 0:
                    start = 0
                    break
                if text[j] in ".,;":
                    start = j + 1
                    break
            
            # Find the end of this segment
            if i < len(positions) - 1:
                next_pos = positions[i + 1][0]
                end = next_pos
            else:
                end = len(text)
            
            segments[product] = text[start:end].strip()
        
        return segments
    
    def _detect_products(self, text: str) -> list[str]:
        """Detect product keywords in text."""
        found = []
        text_lower = text.lower()
        
        for product, keywords in PRODUCT_KEYWORDS.items():
            if any(kw in text_lower for kw in keywords):
                found.append(product)
        
        return found
    
    def _extract_quantities(self, text: str) -> list[int]:
        """Extract quantities from text using regex patterns."""
        quantities = []
        
        for pattern in QUANTITY_PATTERNS:
            matches = re.findall(pattern, text, re.IGNORECASE)
            for match in matches:
                try:
                    qty = int(match) if isinstance(match, str) else int(match[0])
                    if qty > 0:
                        quantities.append(qty)
                except (ValueError, IndexError):
                    continue
        
        return quantities
    
    def _extract_dimensions(self, text: str) -> list[tuple[float, float]]:
        """Extract full dimensions (width x length) from text."""
        dimensions = []
        
        pattern = DIMENSION_PATTERNS[0]
        matches = re.findall(pattern, text, re.IGNORECASE)
        
        for match in matches:
            try:
                width = float(match[0].replace(",", "."))
                length = float(match[1].replace(",", "."))
                dimensions.append((width, length))
            except (ValueError, IndexError):
                continue
        
        return dimensions
    
    def _extract_dimension_options(self, text: str, product: str) -> list[float]:
        """
        Extract dimension options when multiple widths are mentioned.
        E.g., "microperforado de 1.37 y 1.50 m" -> [1.37, 1.50]
        """
        options = []
        
        pattern = r"de\s+(\d+(?:[.,]\d+)?)\s*(?:y|,)\s*(\d+(?:[.,]\d+)?)"
        match = re.search(pattern, text, re.IGNORECASE)
        
        if match:
            try:
                options.append(float(match.group(1).replace(",", ".")))
                options.append(float(match.group(2).replace(",", ".")))
            except ValueError:
                pass
        
        return options
