"""
CLI entry point for the Order-to-Cash pipeline.
"""
import json
import sys

import click

from .pipeline import QuotePipeline
from .payment import PaymentProofPipeline


@click.group()
@click.version_option(version="0.1.0")
def cli():
    """Axial Order-to-Cash Pipeline CLI"""
    pass


@cli.command()
@click.argument("input_file", type=click.File("r", encoding="utf-8"), default="-")
@click.option(
    "--minimal", "-m",
    is_flag=True,
    help="Output minimal format (no confidence scores)"
)
@click.option(
    "--pretty", "-p",
    is_flag=True,
    default=True,
    help="Pretty print JSON output"
)
@click.option(
    "--llm/--no-llm",
    default=False,
    help="Enable LLM fallback for low-confidence matches"
)
@click.option(
    "--llm-provider",
    type=click.Choice(["openai", "anthropic", "gemini"]),
    default="gemini",
    help="LLM provider to use (default: gemini)"
)
@click.option(
    "--llm-threshold",
    type=float,
    default=0.75,
    help="Confidence threshold below which to trigger LLM analysis"
)
def quote(input_file, minimal, pretty, llm, llm_provider, llm_threshold):
    """
    Generate a sales quote from a WhatsApp conversation.
    
    INPUT_FILE: JSON file with conversation payload (or stdin if not provided)
    
    Example:
        python -m src.cli quote conversation.json
        python -m src.cli quote conversation.json --llm
        python -m src.cli quote conversation.json --llm --llm-provider anthropic
    """
    try:
        payload = json.load(input_file)
    except json.JSONDecodeError as e:
        click.echo(f"Error: Invalid JSON input - {e}", err=True)
        sys.exit(1)
    
    pipeline = QuotePipeline(
        enable_llm=llm,
        llm_provider=llm_provider,
        llm_confidence_threshold=llm_threshold
    )
    result = pipeline.process(payload, minimal_output=minimal)
    
    indent = 2 if pretty else None
    output = json.dumps(result, indent=indent, ensure_ascii=False)
    click.echo(output)


@cli.command()
def catalog():
    """Display the product catalog."""
    from .catalog.data import CATALOG
    
    click.echo("Product Catalog:")
    click.echo("-" * 80)
    
    for item in CATALOG:
        click.echo(f"SKU: {item.sku}")
        click.echo(f"  Description: {item.description}")
        click.echo(f"  Price: {item.price} {item.currency}")
        click.echo(f"  Keywords: {', '.join(item.keywords)}")
        if item.dimensions:
            click.echo(f"  Dimensions: {item.dimensions[0]} x {item.dimensions[1]}")
        click.echo()


@cli.command()
@click.argument("text")
def match(text):
    """
    Test product matching against the catalog.
    
    TEXT: Product description to match (e.g., "lona 3.20x100")
    """
    from .catalog.matcher import CatalogMatcher
    import re
    
    matcher = CatalogMatcher()
    
    dimensions = None
    dim_match = re.search(r"(\d+(?:\.\d+)?)\s*[xX]\s*(\d+(?:\.\d+)?)", text)
    if dim_match:
        dimensions = (float(dim_match.group(1)), float(dim_match.group(2)))
    
    result = matcher.match(text, dimensions=dimensions)
    
    if result:
        click.echo(f"Match found:")
        click.echo(f"  SKU: {result.sku}")
        click.echo(f"  Description: {result.description}")
        click.echo(f"  Confidence: {result.confidence:.2f}")
        click.echo(f"  Reasons: {', '.join(result.match_reasons)}")
    else:
        click.echo("No match found")


@cli.command()
@click.argument("input_file", type=click.File("r", encoding="utf-8"), default="-")
@click.option(
    "--threshold",
    type=float,
    default=0.7,
    help="Confidence threshold for payment_verified (default 0.7)",
)
@click.option(
    "--pretty", "-p",
    is_flag=True,
    default=True,
    help="Pretty print JSON output",
)
@click.option(
    "--no-llm",
    is_flag=True,
    default=False,
    help="Disable LLM fallback when extraction/parsing cannot verify the receipt",
)
def payment_proof(input_file, threshold, pretty, no_llm):
    """
    Process a payment proof (bank receipt) and output Orden de Venta update.

    INPUT_FILE: JSON with one of: pdf_path, pdf_base64, image_base64, or text.
    Optional: "location" (e.g. "CDMX") for internal_comments.
    When deterministic parsing fails, LLM is used to analyze text or PDF/image (set GEMINI_API_KEY). Use --no-llm to disable.

    Example:
        python -m src.cli payment-proof payment_payload.json
        python -m src.cli payment-proof payment_payload.json --no-llm
    """
    try:
        payload = json.load(input_file)
    except json.JSONDecodeError as e:
        click.echo(f"Error: Invalid JSON input - {e}", err=True)
        sys.exit(1)

    pipeline = PaymentProofPipeline(
        payment_verified_threshold=threshold,
        enable_llm=not no_llm,
    )
    result = pipeline.process(payload)

    indent = 2 if pretty else None
    output = json.dumps(result, indent=indent, ensure_ascii=False)
    click.echo(output)


@cli.command()
def list_models():
    """List available Gemini models (requires GEMINI_API_KEY)."""
    import os
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    
    if not api_key:
        click.echo("Error: Set GEMINI_API_KEY environment variable", err=True)
        return
    
    try:
        from google import genai
        client = genai.Client(api_key=api_key)
        
        click.echo("Available models:")
        for model in client.models.list():
            click.echo(f"  - {model.name}")
    except Exception as e:
        click.echo(f"Error: {e}", err=True)


if __name__ == "__main__":
    cli()
