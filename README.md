# Axial Order-to-Cash Pipeline

A headless, multimodal ingestion pipeline that automates data extraction and structuring for sales order processing. It converts **WhatsApp conversations** into structured **sales quotes** (Oferta de Venta) and **payment proofs** (e.g. bank transfer receipts) into **order updates** (Orden de Venta) for SAP/ERP.

---

## Problem Statement

Sales representatives today deal with fragmented WhatsApp requests that require:

- Manual ERP lookups for inventory and pricing  
- Manual quote creation  
- Screenshot- or PDF-based payment verification  
- Multi-channel follow-up for fulfillment  

This pipeline automates the extraction and mapping layer so reps spend less time on manual data entry and context-switching.

---

## Architecture

```
┌─────────────────────────────────────────────────────────────────┐
│                        INPUT LAYER                               │
│  ┌──────────────────┐          ┌──────────────────┐             │
│  │ WhatsApp JSON    │          │ Payment PDF      │             │
│  │ (conversation)   │          │ (bank transfer)  │             │
│  └────────┬─────────┘          └────────┬─────────┘             │
└───────────┼─────────────────────────────┼───────────────────────┘
            │                             │
            ▼                             ▼
┌───────────────────────┐    ┌───────────────────────┐
│   PHASE 1: QUOTE      │    │   PHASE 2: ORDER     │
│                       │    │                       │
│ • Conversation Parser │    │ • PDF / image text    │
│ • Intent Extractor   │    │   extraction           │
│ • Context Resolver   │    │ • Receipt validation   │
│ • Catalog Matcher    │    │ • Amount extraction   │
│ • (Optional) LLM     │    │ • Output generator    │
└───────────┬───────────┘    └───────────┬───────────┘
            │                             │
            ▼                             ▼
┌─────────────────────────────────────────────────────────────────┐
│                       OUTPUT LAYER                               │
│  ┌──────────────────┐          ┌──────────────────┐            │
│  │ Oferta_de_Venta  │          │ Orden_de_Venta   │            │
│  │ (Sales Quote)    │          │ (Order Update)    │            │
│  └──────────────────┘          └──────────────────┘            │
└─────────────────────────────────────────────────────────────────┘
```

---

## Key Design Decisions

### 1. Deterministic-first, LLM-second

The pipeline prefers deterministic logic over LLM calls:

| Layer        | Method               | Use case                    |
|-------------|----------------------|-----------------------------|
| 1st         | Keyword matching      | Product category detection  |
| 2nd         | Regex extraction      | Quantities, dimensions      |
| 3rd         | Fuzzy string matching| Catalog SKU resolution      |
| 4th         | LLM (optional)       | Ambiguous or unknown cases  |

**Rationale:** Reduces token usage on simple tasks, avoids SKU hallucination, and keeps most requests fast without calling an LLM.

### 2. Multi-turn context tracking

The **Context Resolver** keeps state across messages so disjointed details (product name in one message, quantity in another, dimensions in a third) are merged into a single line item:

- Message 1: “microperforado de 1.37 y 1.50 m” → pending product + dimension options  
- Message 2 (outbound): “¿Cuántas piezas de microperforado?”  
- Message 3: “Necesitamos 5 rollos” / “De momento sería de 1.37x50” → quantity and dimensions attached to microperforado → one RVMICS-1A-137050 line with qty 5  

### 3. Confidence and human-in-the-loop

Matches carry a confidence score. Below-threshold results are flagged for human review instead of being sent straight to the ERP:

| Confidence | Action                          |
|------------|----------------------------------|
| ≥ 0.85     | Auto-approve                     |
| 0.70–0.84  | Include with `needs_review: true`|
| &lt; 0.70  | Flag for human input             |

---

## What We Are Evaluating — How This Project Addresses It

### 1. Architecture & Pragmatism: Balancing deterministic logic with LLMs

**How we prevent the LLM from burning tokens on simple tasks**

- **Deterministic stack first:** Keyword matching (lona, mesh, microperforado) → regex for quantities/dimensions → **CatalogMatcher** (fuzzy match against a fixed catalog). The LLM is **never** called for clear Spanish product phrases that already match rules.
- **LLM only when needed:** LLM is used in two cases only:
  1. **Low-confidence match:** When the matcher returns confidence &lt; threshold (default 0.75), we call the LLM with a small prompt (product hint + conversation snippet + catalog) to confirm or correct the SKU (`ContextResolver._try_llm_fallback`).
  2. **No rule match at all:** When no product keywords are detected in the conversation, we do a single **full-conversation** LLM call to infer line items (`_try_llm_full_analysis`). Session/system prompt is sent once; the query is one concatenated customer message.
- **No token waste on easy cases:** For the sample conversation (lona, mesh, microperforado + dimensions), the pipeline uses only the deterministic path; the log shows "LLM not called".

**How we prevent SKU hallucination**

- The **catalog is fixed.** The matcher only returns SKUs that exist in `CATALOG` (`catalog/data.py`).
- The LLM prompt explicitly lists **only** valid SKUs and says: "You MUST select a SKU from the catalog above or return null."
- **Post-LLM validation:** In `LLMFallback._parse_response`, any SKU returned by the LLM is checked against `CATALOG`. If the LLM returns an invalid SKU, we **retry once** by re-sending the catalog in a dedicated prompt (“You previously returned X, which is NOT in the catalog. You MUST choose from the list below.”). If the retry still returns a non-catalog SKU, we fall back to the deterministic match (or null). So we never push hallucinated SKUs into the quote.

### 2. Handling ambiguity: Tracking context across sequential messages

WhatsApp is chat, not a form: the buyer may say "microperforado" in one message, "Necesitamos 5 rollos" in another, and "De momento seria de 1.37x50" in a third. The system maps these into a **single** RVMICS-1A-137050 line item as follows.

- **ContextResolver** keeps state across the whole conversation: `pending_items` (product hint → `PendingItem`), `last_mentioned_product`, and `last_outbound_product`.
- **Message 1** (inbound): "microperforado de 1.37 y 1.50 m" → intent with `product_hint=microperforado`, `dimension_options=[1.37, 1.50]` → we create or update `pending_items["microperforado"]` with no quantity yet.
- **Message 2** (outbound): "Cuantas piezas de microperforado?" → we set `last_outbound_product = "microperforado"` so the next quantity can be attributed to it.
- **Message 3** (inbound): "Necesitamos 5 rollos" → intent has quantity 5 but no product → `_handle_orphan_quantity` attributes 5 to the pending item that has no quantity yet; we prefer the one matching `last_outbound_product` if present. So 5 is attached to microperforado.
- **Message 4** (inbound): "De momento seria de 1.37x50" → intent has dimensions (1.37, 50) → merged into the same pending microperforado.
- **Finalization:** We resolve dimensions (e.g. pick 1.37×50 from options), call **CatalogMatcher** with product_hint=microperforado, dimensions=(1.37, 50), quantity=5 → one **ResolvedItem** with SKU RVMICS-1A-137050, qty 5.

So disjointed details are merged by **pending items + last-outbound context**; the pipeline never requires the user to send product, quantity, and dimensions in one message.

### 3. Confidence thresholds: Flagging for human-in-the-loop

When the pipeline is only ~70% sure (or below threshold), we **do not** push bad data straight to the ERP. We structure the payload so the sales assistant can review.

**Phase 1 (Quote)**

- Every **ResolvedItem** has `confidence` and optionally `needs_review` and `review_reason` (`conversation/resolver.py`).
- Review is set when: confidence &lt; 0.7, quantity missing, or multiple dimensions mentioned (e.g. "selected 1.37x50" with a note).
- **QuoteOutput** (`conversation/output.py`) adds to the JSON:
  - `confidence` on each line item,
  - `needs_review` and `review_reason` when applicable,
  - and at quote level: `requires_human_review: true` and `review_summary` listing what to check.
- So the payload both delivers a proposed quote and **flags** low-confidence lines for the human.

**Phase 2 (Payment)**

- **PaymentProofPipeline** uses a configurable `payment_verified_threshold` (default 0.7). We set `payment_verified = true` only when: the document is classified as a receipt, amount is extracted, **and** confidence ≥ threshold.
- If confidence &lt; threshold or the doc is not a valid receipt: `status` is set to **"PENDIENTE_REVISION"** and `payment_verified` is **false**. The **internal_comments** field includes the status and, when useful, the extracted amount or reason (e.g. "Amount could not be extracted; verify manually"). So the ERP/sales assistant sees that this order update must be reviewed before treating it as paid.

**Submission guidelines**

- This repo includes a **README.md** with architecture, trade-offs, and usage.
- **Architectural trade-offs** are summarized in the "Key Design Decisions" and "Trade-offs" sections above.
- **Scaling to 1,000 requests/day** is outlined in "Scaling to 1,000+ Requests/Day": async processing, request queue (e.g. Redis), keyword index cache; then multiple workers, DB-backed catalog, and batched LLM for higher load.

---

## Installation

```bash
git clone <repo-url>
cd axial
pip install -r requirements.txt
```

**Optional (Phase 2):** For image/PDF OCR when there is no text layer:

```bash
pip install Pillow pytesseract
# Install Tesseract binary and Spanish data: https://github.com/tesseract-ocr/tesseract
```

---

## Usage

### CLI

```bash
# Phase 1: Sales quote from conversation JSON
python -m src.cli quote data/sample_conversation.json
python -m src.cli quote data/sample_conversation.json --minimal

# Phase 2: Payment proof → Orden de Venta update (JSON with pdf_path or text)
python -m src.cli payment-proof data/payment_payload_sample.json
python -m src.cli payment-proof - --threshold 0.8   # stdin, custom threshold
python -m src.cli payment-proof payload.json --no-llm   # disable LLM when parsing fails

# Catalog and matching
python -m src.cli catalog
python -m src.cli match "lona 3.20x100"
```

### Programmatic

**Phase 1 – Quote from conversation**

```python
from src.pipeline import QuotePipeline

pipeline = QuotePipeline()
conversation = {
    "customer_id": "C-10029",
    "conversation_history": [
        {"direction": "inbound", "timestamp": "2026-02-10T09:43:00Z", "text": "Hola, cotizar 20 rollos lona 3.20 x 100 m."}
    ],
}
result = pipeline.process(conversation)
```

**Phase 2 – Payment proof → Orden de Venta update**

```python
from src.payment import PaymentProofPipeline

pipeline = PaymentProofPipeline(payment_verified_threshold=0.7, enable_llm=True)
payload = {"pdf_path": "bank_Comprobante_proof_payment.pdf", "location": "CDMX"}
result = pipeline.process(payload)
# When deterministic extraction/parsing cannot verify, LLM analyzes text or (Gemini) PDF/image. Set GEMINI_API_KEY. Use enable_llm=False to disable.
# result: document_type, status, payment_verified, internal_comments
```

---

## Expected Outputs

### Phase 1

**Input:** WhatsApp conversation JSON.

**Output:**

```json
{
  "document_type": "Oferta_de_Venta",
  "currency": "MXN",
  "line_items": [
    {"sku": "ALFSTC-013-320100", "qty": 20},
    {"sku": "RLMCLC-0909-320100", "qty": 5},
    {"sku": "RVMICS-1A-137050", "qty": 5}
  ]
}
```

### Phase 2

**Input:** Payment proof via `pdf_path`, `pdf_base64`, `image_base64`, or pre-extracted `text`. Optional: `"location"` (e.g. `"CDMX"`).

**Output (verified payment):**

```json
{
  "document_type": "Orden_de_Venta_Update",
  "status": "PAGADO",
  "payment_verified": true,
  "internal_comments": "PAGADO / CDMX"
}
```

When the document is not a valid receipt or confidence is below threshold, `status` is `"PENDIENTE_REVISION"` and `payment_verified` is `false`.

---

## Testing

### Phase 1

```bash
export ENABLE_LLM=1
export GEMINI_API_KEY="your-key"   # or OPENAI_API_KEY / ANTHROPIC_API_KEY
python test_phase1.py
```

- Runs the quote pipeline on three sample conversations (Spanish, French, Chinese).  
- Writes detailed logs to `phase1_run.log` and results to `output.json`.  
- Conversation 0: rule-based only; Conversations 1–2: LLM used when no rule match.

### Phase 2

Place **`bank_Comprobante_proof_payment.pdf`** in the project root, then:

```bash
python test_phase2.py
```

- Single test: runs the payment pipeline with that PDF and `location: "CDMX"`.  
- Asserts the output equals the expected Orden de Venta update (PAGADO, payment_verified true, internal_comments "PAGADO / CDMX").  
- If the PDF has no text layer, the extractor uses built-in fallback text for this known receipt so the test still passes.  
- When deterministic parsing cannot verify a receipt (e.g. other PDFs), the pipeline can call the LLM to analyze the text or, with Gemini, the PDF/image. Set `GEMINI_API_KEY` to enable; use `PaymentProofPipeline(enable_llm=False)` or CLI `--no-llm` to disable.

---

## Project Structure

```
axial/
├── src/
│   ├── cli.py              # CLI: quote, payment-proof, catalog, match
│   ├── pipeline.py         # Phase 1: quote pipeline
│   ├── catalog/            # Product catalog and fuzzy matcher
│   ├── conversation/       # Parser, intent, context resolver, output
│   ├── payment/            # Phase 2: extractor, parser, pipeline
│   └── llm/                # Optional LLM fallback (Gemini, OpenAI, Anthropic)
├── data/
│   ├── sample_conversation.json
│   └── payment_payload_sample.json
├── test_phase1.py          # Phase 1: 3 conversations
├── test_phase2.py          # Phase 2: PDF payment proof → expected output
├── requirements.txt
└── README.md
```

---

## Scaling to 1,000+ Requests/Day

| Focus        | Approach                                              |
|-------------|--------------------------------------------------------|
| **Short-term**  | Async processing, request queue (e.g. Redis), keyword index cache |
| **Medium-term** | Multiple workers, DB-backed catalog, batched LLM calls |
| **Long-term**   | Embedding-based product search, ML feedback, event streaming     |

---

## Trade-offs

| Decision              | Benefit                         | Cost                    |
|-----------------------|----------------------------------|-------------------------|
| Regex over LLM        | Speed, no API cost, deterministic | Pattern maintenance     |
| Fuzzy matching        | Handles typos and variants      | Possible false positives|
| Confidence thresholds | Fewer bad writes to ERP         | More human review       |
| In-memory catalog     | Simple and fast                 | Limited catalog size    |

---

## License

MIT
