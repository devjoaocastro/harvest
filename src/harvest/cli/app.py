"""Harvest CLI — single entrypoint for all commands.

Commands:
  harvest <urls...>          Extract + transcribe one or more links
  harvest config             Show current configuration
  harvest cache stats        Show cache statistics
  harvest cache clear        Wipe the cache
  harvest models             List available Whisper models

Global options work on the `harvest` command:
  --transcribe / --no-transcribe   (default: on)
  --analyse / --no-analyse         (default: off)
  --format json|markdown|text      (default: text)
  --model tiny|base|small|medium|large-v3
  --force                          Re-process even if cached
  --output PATH                    Save output to file
  --verbose                        Show transcript previews
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Annotated, Optional

import structlog
import typer
from rich.console import Console

from harvest.cli.display import (
    console,
    print_banner,
    print_batch_summary,
    print_error,
    print_result,
    print_warning,
    make_progress,
)
from harvest.core.config import load_config
from harvest.core.models import ExtractionStatus, HarvestResult, OutputFormat

# ─── App setup ────────────────────────────────────────────────────────────────

app = typer.Typer(
    name="harvest",
    help="Harvest intelligence from any social media link.",
    add_completion=True,
    rich_markup_mode="rich",
    no_args_is_help=True,
)
cache_app = typer.Typer(help="Cache management commands.")
app.add_typer(cache_app, name="cache")


# ─── Main extract command ─────────────────────────────────────────────────────


@app.command(name="extract", help="Extract, transcribe, and optionally analyse URLs.")
@app.callback(invoke_without_command=True)
def extract(
    ctx: typer.Context,
    urls: Annotated[
        Optional[list[str]],
        typer.Argument(help="One or more URLs to process."),
    ] = None,
    transcribe: Annotated[bool, typer.Option("--transcribe/--no-transcribe", help="Run Whisper transcription.")] = True,
    analyse: Annotated[bool, typer.Option("--analyse/--no-analyse", help="Run LLM analysis (requires provider config).")] = False,
    format: Annotated[OutputFormat, typer.Option("--format", "-f", help="Output format.")] = OutputFormat.TEXT,
    model: Annotated[Optional[str], typer.Option("--model", "-m", help="Whisper model size.")] = None,
    force: Annotated[bool, typer.Option("--force", help="Ignore cache and re-process.")] = False,
    output: Annotated[Optional[Path], typer.Option("--output", "-o", help="Save output to file.")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Show more detail.")] = False,
    config_file: Annotated[Optional[Path], typer.Option("--config", help="Path to config.toml.")] = None,
) -> None:
    # If a subcommand was invoked (cache, config, etc.) let it handle
    if ctx.invoked_subcommand is not None:
        return

    if not urls:
        console.print("[dim]No URLs provided. Use [bold]harvest --help[/] for usage.[/]")
        raise typer.Exit()

    cfg = load_config(config_file)
    if model:
        cfg.whisper.model = model

    _configure_logging(cfg.log_level)

    print_banner()
    console.print(f"  Processing [bold cyan]{len(urls)}[/] URL(s)...\n")

    results = asyncio.run(
        _run_pipeline(
            urls=urls,
            cfg=cfg,
            transcribe=transcribe,
            analyse=analyse,
            force=force,
            verbose=verbose,
            output=output,
            format=format,
        )
    )

    if results:
        batch_results = [r for r in results]
        from harvest.core.models import HarvestBatch
        import time
        batch = HarvestBatch.from_results(batch_results, elapsed=0)
        print_batch_summary(batch)


async def _run_pipeline(
    urls: list[str],
    cfg,
    transcribe: bool,
    analyse: bool,
    force: bool,
    verbose: bool,
    output: Path | None,
    format: OutputFormat,
) -> list[HarvestResult]:
    from harvest.core.pipeline import Pipeline

    results: list[HarvestResult] = []

    with Pipeline(cfg) as pipeline:
        with make_progress() as progress:
            task_id = progress.add_task("Harvesting...", total=len(urls))

            async for result in pipeline.run_stream(
                urls,
                transcribe=transcribe,
                analyse=analyse,
                force=force,
            ):
                results.append(result)
                progress.advance(task_id)

        # Print results outside progress context (avoids render conflicts)
        for result in results:
            print_result(result, verbose=verbose)

    if output:
        _write_output(results, output, format)
        console.print(f"\n  [dim]Saved to [cyan]{output}[/][/]")

    return results


def _write_output(results: list[HarvestResult], path: Path, format: OutputFormat) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    if format == OutputFormat.JSON:
        data = [r.model_dump(mode="json", exclude_none=True) for r in results]
        path.write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")

    elif format == OutputFormat.NDJSON:
        lines = [r.model_dump_json(exclude_none=True) for r in results]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")

    elif format == OutputFormat.MARKDOWN:
        parts = [r.to_markdown() for r in results]
        path.write_text("\n\n---\n\n".join(parts), encoding="utf-8")

    else:  # text
        parts: list[str] = []
        for r in results:
            if r.transcript:
                parts.append(f"=== {r.media.title if r.media else r.url} ===\n")
                parts.append(r.transcript.full_text)
                parts.append("")
            elif r.analysis:
                parts.append(r.analysis.summary)
        path.write_text("\n".join(parts), encoding="utf-8")


# ─── Config command ───────────────────────────────────────────────────────────


@app.command()
def config(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Show resolved configuration."""
    from rich.pretty import pprint
    cfg = load_config(config_file)
    pprint(cfg.model_dump(), console=console)


# ─── Cache commands ───────────────────────────────────────────────────────────


@cache_app.command("stats")
def cache_stats(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Show cache size and entry count."""
    from harvest.core.cache import ResultCache
    cfg = load_config(config_file)
    with ResultCache(cfg.cache) as cache:
        stats = cache.stats()
        for k, v in stats.items():
            console.print(f"  [dim]{k}:[/] {v}")


@cache_app.command("clear")
def cache_clear(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y", help="Skip confirmation.")] = False,
) -> None:
    """Wipe the entire result cache."""
    if not yes:
        typer.confirm("Clear all cached results?", abort=True)
    from harvest.core.cache import ResultCache
    cfg = load_config(config_file)
    with ResultCache(cfg.cache) as cache:
        n = cache.clear()
        console.print(f"  [green]Cleared {n} cached entries.[/]")


@cache_app.command("invalidate")
def cache_invalidate(
    url: Annotated[str, typer.Argument(help="URL to remove from cache.")],
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Remove a specific URL from the cache."""
    from harvest.core.cache import ResultCache
    cfg = load_config(config_file)
    with ResultCache(cfg.cache) as cache:
        if cache.invalidate(url):
            console.print(f"  [green]Removed from cache.[/]")
        else:
            console.print(f"  [dim]Not in cache.[/]")


# ─── Models command ───────────────────────────────────────────────────────────


@app.command()
def models() -> None:
    """List available Whisper model sizes with speed/accuracy trade-offs."""
    from rich.table import Table
    from rich import box

    table = Table(box=box.SIMPLE, title="Whisper Model Sizes")
    table.add_column("Model", style="cyan bold")
    table.add_column("Parameters")
    table.add_column("~Speed (CPU)")
    table.add_column("Notes")

    table.add_row("tiny",     "39M",   "~32x", "English only, fastest")
    table.add_row("base",     "74M",   "~16x", "[bold green]Recommended[/] for most use cases")
    table.add_row("small",    "244M",  "~6x",  "Better multilingual")
    table.add_row("medium",   "769M",  "~2x",  "High accuracy")
    table.add_row("large-v3", "1.5B",  "~1x",  "Best accuracy, slow on CPU")
    table.add_row("turbo",    "809M",  "~8x",  "large-v3 quality at 8x speed (GPU)")

    console.print(table)
    console.print("\n  Set with [cyan]--model <size>[/] or [cyan]HARVEST_WHISPER__MODEL=<size>[/]\n")


# ─── Version ─────────────────────────────────────────────────────────────────


def _version_callback(value: bool) -> None:
    if value:
        from importlib.metadata import version
        ver = version("harvest-cli")
        console.print(f"harvest {ver}")
        raise typer.Exit()


@app.callback()
def main_callback(
    version: Annotated[
        Optional[bool],
        typer.Option("--version", callback=_version_callback, is_eager=True),
    ] = None,
) -> None:
    pass


# ─── Logging ─────────────────────────────────────────────────────────────────


def _configure_logging(level: str) -> None:
    import logging
    import structlog

    logging.basicConfig(level=getattr(logging, level, logging.INFO))
    structlog.configure(
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, level, logging.INFO)
        ),
    )


# ─── Entrypoint ───────────────────────────────────────────────────────────────


def main() -> None:
    app()


if __name__ == "__main__":
    main()
