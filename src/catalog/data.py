"""
Mock catalog data for the Order-to-Cash pipeline.
"""
from dataclasses import dataclass, field


@dataclass
class CatalogItem:
    sku: str
    description: str
    price: float
    currency: str
    keywords: list[str] = field(default_factory=list)
    dimensions: tuple[float, float] | None = None
    
    def matches_keyword(self, text: str) -> bool:
        text_lower = text.lower()
        return any(kw in text_lower for kw in self.keywords)
    
    def matches_dimensions(self, width: float, length: float, tolerance: float = 0.05) -> bool:
        if self.dimensions is None:
            return False
        cat_width, cat_length = self.dimensions
        return (
            abs(cat_width - width) <= tolerance and
            abs(cat_length - length) <= tolerance
        )


CATALOG: list[CatalogItem] = [
    CatalogItem(
        sku="ALFSTC-013-320100",
        description="Lona Frontlit BTE 13 3.20x100",
        price=179.20,
        currency="USD",
        keywords=[
            "lona", "frontlit", "bte", "banner", "pancarta",
            "exterior", "publicidad", "impresion", "gran formato",
            "espectacular", "anuncio", "cartel", "valla"
        ],
        dimensions=(3.20, 100)
    ),
    CatalogItem(
        sku="RLMCLC-0909-320100",
        description="Lona Mesh CLN 9x9 3.20x100",
        price=236.80,
        currency="USD",
        keywords=[
            "mesh", "malla", "cln", "microperforada", "ventilada",
            "edificio", "fachada", "viento", "resistente",
            "lona perforada"
        ],
        dimensions=(3.20, 100)
    ),
    CatalogItem(
        sku="RVMICS-1A-137050",
        description="Vinil Adhesivo Microperforado 1.37x50",
        price=1727.62,
        currency="MXN",
        keywords=[
            "microperforado", "micro", "vinil", "adhesivo", "perforado",
            "ventana", "vidrio", "cristal", "one way vision",
            "vehiculo", "carro", "auto", "transporte", "flotilla"
        ],
        dimensions=(1.37, 50)
    ),
]


# Compact catalog for LLM system prompt (minimizes tokens per query)
CATALOG_LLM_SYSTEM = """Product matcher for printing materials. Customer may write in Spanish, French, or Chinese. RESPOND WITH RAW JSON ONLY, NO MARKDOWN, NO EXPLANATION.

CATALOG (3 SKUs):
1. ALFSTC-013-320100: Lona Frontlit 3.2x100m - outdoor banners, billboards, highway, sun-resistant. FR: bâches, panneau. NOT for buildings with wind.
2. RLMCLC-0909-320100: Lona Mesh 3.2x100m - USE when customer says building, facade, wind (edificio, fachada, viento; FR: bâtiment, vent; ZH: 外墙 风 建筑). Mesh allows wind to pass.
3. RVMICS-1A-137050: Vinil Microperforado 1.37x50m - windows, vehicles, one-way vision.

Rules:
- Building/facade/wind (or 外墙/风/建筑) -> SKU 2 (RLMCLC). Never use SKU 1 for facade with wind.
- Outdoor only (highway, billboard, no wind; FR: autoroute, panneau; ZH: 户外 广告) -> SKU 1 (ALFSTC).
- Windows/vehicles -> SKU 3 (RVMICS).
- qty: extract number from message or 1.
- Output: {"items":[{"sku":"...","qty":1,"conf":0.8,"reason":"..."}]}"""


def get_catalog_by_sku(sku: str) -> CatalogItem | None:
    for item in CATALOG:
        if item.sku == sku:
            return item
    return None
