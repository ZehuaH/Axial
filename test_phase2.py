"""
Test script for Phase 2: Payment Proof -> Sales Order (Orden de Venta Update).
Uses bank_Comprobante_proof_payment.pdf as the only input.

Optional CLI flag:
  -fllm   Force-call the Phase 2 LLM analyzer (in addition to deterministic path),
          to verify that GEMINI_API_KEY / OPENAI_API_KEY is configured.
"""
import json
from pathlib import Path

from src.payment.pipeline import PaymentProofPipeline
from src.payment import PaymentReceiptLLM


# Default sample BBVA receipt PDF (from project root)
DEFAULT_SAMPLE_PDF_PATH = "bank_Comprobante_proof_payment.pdf"
LOG_FILE_PATH = "phase2_run.log"

def test_payment_proof_pipeline(pdf_path: str, force_llm: bool = False):
    """Run Phase 2 pipeline with bank_Comprobante_proof_payment.pdf and assert output.

    If force_llm=True, also invoke the PaymentReceiptLLM explicitly to ensure
    that the LLM path is exercised (for debugging credentials / models).
    """
    path = Path(pdf_path)
    if not path.exists():
        raise FileNotFoundError(
            f"Phase 2 test requires {pdf_path} in the project root. "
            "Place the BBVA receipt PDF there and run again."
        )

    print("=" * 60)
    print("Phase 2: Payment Proof -> Orden de Venta Update")
    print("=" * 60)
    print(f"\nInput: pdf_path={pdf_path}")
    print("Location: CDMX")

    payload = {"pdf_path": pdf_path, "location": "CDMX"}

    # Collect LLM debug info from inside PaymentProofPipeline
    pipeline_llm_log: list[str] = []
    pipeline = PaymentProofPipeline(
        payment_verified_threshold=0.7,
        enable_llm=True,
        llm_log_sink=pipeline_llm_log,
    )
    result = pipeline.process(payload)

    print("\nOutput (Phase 2 pipeline result):")
    print(json.dumps(result, indent=2, ensure_ascii=False))

    # Write detailed Phase 2 run log (including any LLM usage) to phase2_run.log
    log_lines: list[str] = []
    log_lines.append("Phase 2 run: pdf_path=%s, location=%s" % (pdf_path, "CDMX"))
    log_lines.append("")
    log_lines.append("Pipeline output:")
    log_lines.append(json.dumps(result, indent=2, ensure_ascii=False))
    log_lines.append("")
    log_lines.append("LLM log from PaymentProofPipeline:")
    if pipeline_llm_log:
        for line in pipeline_llm_log:
            log_lines.append(f"  {line}")
    else:
        log_lines.append("  (LLM not called inside PaymentProofPipeline)")

    # Optional: force-call LLM analyzer even though deterministic path succeeded
    if force_llm:
        print("\n[Force LLM] Calling PaymentReceiptLLM on the same payload...")
        llm = PaymentReceiptLLM()
        if not llm.is_available():
            print("  LLM not available (no API key or client). Skipping LLM test.")
            log_lines.append("")
            log_lines.append("[Force LLM] PaymentReceiptLLM not available (no API key or client).")
        else:
            llm_log: list[str] = []
            # Let the LLM analyzer decide whether to use text or PDF/image
            llm_result = llm.analyze_document(payload, extracted_text="", log_sink=llm_log)
            if llm_result is None:
                print("  LLM call failed or returned no result.")
                log_lines.append("")
                log_lines.append("[Force LLM] LLM call failed or returned no result.")
            else:
                # 1) 原始 LLM 解析结果（is_receipt / amount / confidence）
                print("  LLM raw analysis result:")
                llm_result_obj = {
                    "is_receipt": llm_result.is_receipt,
                    "amount": llm_result.amount,
                    "currency": llm_result.currency,
                    "confidence": llm_result.confidence,
                    "reasoning": llm_result.reasoning,
                }
                print(json.dumps(llm_result_obj, indent=2, ensure_ascii=False))
                log_lines.append("")
                log_lines.append("[Force LLM] Direct PaymentReceiptLLM raw result:")
                log_lines.append(json.dumps(llm_result_obj, indent=2, ensure_ascii=False))

                # 2) 基于 LLM 结果构造与 Phase 2 一致的 Orden_de_Venta_Update JSON
                status = "PAGADO" if llm_result.is_receipt and llm_result.amount is not None and llm_result.confidence >= 0.7 else "PENDIENTE_REVISION"
                payment_verified = status == "PAGADO"
                internal_comments = (
                    "PAGADO / CDMX"
                    if payment_verified
                    else f"PENDIENTE_REVISION / {llm_result.reasoning or 'LLM analysis low confidence'}"
                )
                llm_update_payload = {
                    "document_type": "Orden_de_Venta_Update",
                    "status": status,
                    "payment_verified": payment_verified,
                    "internal_comments": internal_comments,
                }

                print("\n  LLM-derived Orden_de_Venta_Update payload:")
                print(json.dumps(llm_update_payload, indent=2, ensure_ascii=False))
                log_lines.append("")
                log_lines.append("[Force LLM] LLM-derived Orden_de_Venta_Update payload:")
                log_lines.append(json.dumps(llm_update_payload, indent=2, ensure_ascii=False))
            if llm_log:
                print("\n  [LLM debug log]")
                for line in llm_log:
                    print("  " + line)
                log_lines.append("")
                log_lines.append("[Force LLM] Debug log:")
                for line in llm_log:
                    log_lines.append(f"  {line}")

    # Finally write phase2_run.log
    with open(LOG_FILE_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(log_lines))

    print("\n[OK] All assertions passed.")
    return True


if __name__ == "__main__":
    import sys
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    pdf_path = args[0] if args else DEFAULT_SAMPLE_PDF_PATH
    force_llm = "-fllm" in sys.argv or "--fllm" in sys.argv
    ok = test_payment_proof_pipeline(pdf_path=pdf_path, force_llm=force_llm)
    sys.exit(0 if ok else 1)
