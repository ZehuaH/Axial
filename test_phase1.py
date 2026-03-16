"""
Test script for Phase 1: Conversation to Quote pipeline.

Run with LLM enabled: processes 3 conversations (conv0 traditional match,
conv1/conv2 via LLM). Logs go to phase1_run.log; console shows only
output vs expected; results written to output.json.
"""
import json
import os
import sys
from io import StringIO
from src.pipeline import QuotePipeline


# Load all test data from JSON file
with open("data/sample_conversation.json", "r", encoding="utf-8") as f:
    _DATA = json.load(f)

_SAMPLES = _DATA["conversations"]
_EXPECTED = _DATA["expected_outputs"]

# Paths for run output
LOG_FILE_PATH = "phase1_run.log"
OUTPUT_JSON_PATH = "output.json"


def run_conversations_and_save_output():
    """
    Run pipeline on all 3 conversations with LLM enabled.
    - Conv 0: traditional matching (Spanish keywords + catalog).
    - Conv 1, 2: no traditional match (French/Chinese) -> LLM full analysis.
    Detailed logs (including LLM call info) go to phase1_run.log.
    Console: only concise output vs expected per conversation.
    Results written to output.json.
    """
    enable_llm = os.getenv("ENABLE_LLM", "1") == "1"  # Set ENABLE_LLM=1 to enable LLM for conv1/conv2
    if os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY"):
        provider = "gemini"
    elif os.getenv("OPENAI_API_KEY"):
        provider = "openai"
    else:
        provider = "anthropic"

    log_lines = []
    # Redirect stdout during pipeline init so "no API key" warning goes to log, not console
    _old_stdout = sys.stdout
    _capture = StringIO()
    try:
        sys.stdout = _capture
        pipeline = QuotePipeline(
            enable_llm=enable_llm,
            llm_provider=provider,
            llm_confidence_threshold=0.75,
        )
    finally:
        sys.stdout = _old_stdout
        _init_log = _capture.getvalue().strip()
        if _init_log:
            log_lines.append(_init_log)
            log_lines.append("")

    results_for_json = []
    has_key = bool(
        os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        or os.getenv("OPENAI_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
    )
    log_lines.append("Phase 1 run: ENABLE_LLM=%s, API key set=%s. Conv0=traditional, Conv1/2=LLM when no rule match." % (os.getenv("ENABLE_LLM", "1"), has_key))
    if enable_llm and not has_key:
        log_lines.append("(Conv 1/2 will have empty line_items until you set GEMINI_API_KEY, OPENAI_API_KEY, or ANTHROPIC_API_KEY)")
    log_lines.append("")

    _pipe_stdout = StringIO()
    for i, conv in enumerate(_SAMPLES):
        llm_log = []
        try:
            sys.stdout = _pipe_stdout
            result = pipeline.process(
                conv,
                minimal_output=True,
                llm_log_sink=llm_log,
            )
        finally:
            sys.stdout = _old_stdout
        _run_log = _pipe_stdout.getvalue()
        if _run_log:
            log_lines.append("[Pipeline/stdout during process]:")
            log_lines.append(_run_log.strip())
            log_lines.append("")
        _pipe_stdout.truncate(0)
        _pipe_stdout.seek(0)

        expected = _EXPECTED[i]
        results_for_json.append({
            "conversation_index": i,
            "output": result,
            "expected": expected,
        })

        # Build detailed log for this conversation
        label = f"Conversation {i}"
        log_lines.append("=" * 60)
        log_lines.append(label)
        log_lines.append("=" * 60)
        log_lines.append("Input (customer_id, first message):")
        log_lines.append(f"  customer_id: {conv.get('customer_id', '')}")
        if conv.get("conversation_history"):
            log_lines.append(f"  first message: {conv['conversation_history'][0].get('text', '')[:120]}...")
        log_lines.append("")
        log_lines.append("LLM call status:")
        if llm_log:
            for line in llm_log:
                log_lines.append(f"  {line}")
        else:
            log_lines.append("  LLM not called (traditional catalog match used)")
        log_lines.append("")
        log_lines.append("Output:")
        log_lines.append(json.dumps(result, indent=2, ensure_ascii=False))
        log_lines.append("")
        log_lines.append("Expected:")
        log_lines.append(json.dumps(expected, indent=2, ensure_ascii=False))
        log_lines.append("")

    # Write all detailed logs to file
    with open(LOG_FILE_PATH, "w", encoding="utf-8") as f:
        f.write("\n".join(log_lines))

    # Write output.json
    with open(OUTPUT_JSON_PATH, "w", encoding="utf-8") as f:
        json.dump(
            {"results": results_for_json},
            f,
            indent=2,
            ensure_ascii=False,
        )

    # Console: only concise output and expected per conversation
    for i, item in enumerate(results_for_json):
        print(f"--- Conversation {i} ---")
        print("output:")
        print(json.dumps(item["output"], indent=2, ensure_ascii=False))
        print("expected:")
        print(json.dumps(item["expected"], indent=2, ensure_ascii=False))
        print()
    print(f"Logs written to {LOG_FILE_PATH}")
    print(f"Results written to {OUTPUT_JSON_PATH}")


if __name__ == "__main__":
    # Run 3 conversations with LLM enabled. Conv0=traditional, Conv1/2=LLM.
    # Logs (including LLM call info) -> phase1_run.log; concise output/expected -> console; results -> output.json
    run_conversations_and_save_output()
