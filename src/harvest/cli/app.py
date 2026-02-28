"""Harvest CLI — extract intelligence from any social media link.

Commands:
  harvest <urls...>           Extract, transcribe, optionally analyse
  harvest settings            Interactive settings editor
  harvest status              System health check
  harvest config              Show resolved config
  harvest cache stats|clear   Cache management
  harvest models              List Whisper model sizes
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.panel import Panel

from harvest.cli.display import (
    console,
    print_banner,
    print_batch_summary,
    print_result,
    make_progress,
)
from harvest.core.config import load_config
from harvest.core.models import HarvestResult, OutputFormat

# ─── App ──────────────────────────────────────────────────────────────────────

app = typer.Typer(
    name="harvest",
    help="[bold cyan]harvest[/] — extract intelligence from any social media link.",
    add_completion=True,
    rich_markup_mode="rich",
    no_args_is_help=True,
)
cache_app = typer.Typer(help="Cache management.")
app.add_typer(cache_app, name="cache")


# ─── Main extract ─────────────────────────────────────────────────────────────

@app.command(name="run", help="Extract, transcribe and analyse one or more URLs.")
def run_cmd(
    urls: Annotated[list[str], typer.Argument(help="URLs to process.")],
    transcribe: Annotated[bool, typer.Option("--transcribe/--no-transcribe")] = True,
    analyse: Annotated[bool, typer.Option("--analyse/--no-analyse")] = False,
    format: Annotated[OutputFormat, typer.Option("--format", "-f")] = OutputFormat.TEXT,
    model: Annotated[Optional[str], typer.Option("--model", "-m")] = None,
    force: Annotated[bool, typer.Option("--force")] = False,
    output: Annotated[Optional[Path], typer.Option("--output", "-o")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v")] = False,
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    cfg = load_config(config_file)
    if model:
        cfg.whisper.model = model
    _configure_logging(cfg.log_level)

    print_banner()
    console.print(f"  Processing [bold cyan]{len(urls)}[/] URL(s)...\n")

    batch, results = asyncio.run(_run_pipeline(
        urls=urls, cfg=cfg, transcribe=transcribe, analyse=analyse,
        force=force, verbose=verbose, output=output, format=format,
    ))
    print_batch_summary(batch)


async def _run_pipeline(urls, cfg, transcribe, analyse, force, verbose, output, format):
    import time as _time
    from harvest.core.pipeline import Pipeline
    from harvest.core.models import HarvestBatch
    results: list[HarvestResult] = []
    t0 = _time.monotonic()
    with Pipeline(cfg) as pipeline:
        with make_progress() as progress:
            task_id = progress.add_task("Harvesting...", total=len(urls))
            async for result in pipeline.run_stream(
                urls, transcribe=transcribe, analyse=analyse, force=force,
            ):
                results.append(result)
                progress.advance(task_id)
        for result in results:
            print_result(result, verbose=verbose)
    elapsed = _time.monotonic() - t0
    if output:
        _write_output(results, output, format)
        console.print(f"\n  [dim]Saved → [cyan]{output}[/][/]")
    return HarvestBatch.from_results(results, elapsed=elapsed), results


def _write_output(results, path, format):
    path.parent.mkdir(parents=True, exist_ok=True)
    if format == OutputFormat.JSON:
        path.write_text(json.dumps([r.model_dump(mode="json", exclude_none=True) for r in results], indent=2, default=str))
    elif format == OutputFormat.NDJSON:
        path.write_text("\n".join(r.model_dump_json(exclude_none=True) for r in results) + "\n")
    elif format == OutputFormat.MARKDOWN:
        path.write_text("\n\n---\n\n".join(r.to_markdown() for r in results))
    else:
        parts = []
        for r in results:
            if r.transcript:
                parts.append(f"=== {r.media.title if r.media else r.url} ===\n{r.transcript.full_text}")
        path.write_text("\n\n".join(parts))


# ─── Settings ─────────────────────────────────────────────────────────────────

@app.command()
def settings(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Interactive settings editor."""
    import tomllib
    from rich.prompt import Prompt, Confirm, IntPrompt
    from rich.table import Table
    from rich import box
    from platformdirs import user_cache_dir, user_data_dir
    from harvest.core.config import config_path

    cfg_path = config_file or config_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)

    data: dict = {}
    if cfg_path.exists():
        with cfg_path.open("rb") as f:
            data = tomllib.load(f)

    console.print()
    console.print(Panel(
        "[bold cyan]harvest[/] [bold white]settings[/]\n"
        "[dim]Configure transcription, AI analysis, cache, and more.[/]",
        border_style="cyan", padding=(1, 3),
    ))

    SECTIONS = [
        ("1", "⚙  Transcription (Whisper)",  _cfg_transcription),
        ("2", "🤖 Analysis / AI provider",    _cfg_analysis),
        ("3", "💾 Cache",                      _cfg_cache),
        ("4", "🔗 Extractor chain",            _cfg_extractor),
        ("5", "📁 Output",                     _cfg_output),
        ("6", "✓  Save & exit",               None),
        ("7", "✗  Discard & exit",            "discard"),
    ]

    while True:
        console.print()
        table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2), min_width=55)
        table.add_column(style="bold cyan", width=4)
        table.add_column()
        table.add_column(style="dim")

        for key, label, _ in SECTIONS:
            preview = _preview(label, data)
            if key in ("6", "7"):
                color = "bold green" if key == "6" else "bold red"
                table.add_row(key, f"[{color}]{label}[/]", "")
            else:
                table.add_row(key, label, preview)

        console.print(table)
        choice = Prompt.ask("  [dim]Choose section[/]", choices=[s[0] for s in SECTIONS])

        for key, _, handler in SECTIONS:
            if choice == key:
                if handler is None:  # save
                    _save_toml(cfg_path, data)
                    console.print(f"\n  [bold green]✓[/] Saved to [cyan]{cfg_path}[/]\n")
                    return
                elif handler == "discard":
                    console.print("\n  [dim]Discarded.[/]\n")
                    return
                else:
                    console.print()
                    handler(data)


def _preview(label: str, data: dict) -> str:
    if "Transcription" in label:
        m = data.get("whisper", {}).get("model", "base")
        lang = data.get("whisper", {}).get("language", "auto")
        return f"model={m} · lang={lang}"
    if "Analysis" in label:
        enabled = data.get("analysis", {}).get("enabled", False)
        provider = data.get("analysis", {}).get("provider", "ollama")
        model = data.get("analysis", {}).get("model", "llama3.2")
        state = "[green]on[/]" if enabled else "[dim]off[/]"
        return f"{state} · {provider}/{model}"
    if "Cache" in label:
        days = data.get("cache", {}).get("ttl_seconds", 604800) // 86400
        mb = data.get("cache", {}).get("max_size_mb", 2048)
        return f"ttl={days}d · max={mb}MB"
    if "Extractor" in label:
        chain = data.get("extractor", {}).get("chain", ["ytdlp", "cobalt", "html"])
        return " → ".join(chain)
    if "Output" in label:
        return data.get("output_dir", "~/.local/share/harvest/output")[:40]
    return ""


def _cfg_transcription(data: dict) -> None:
    from rich.prompt import Prompt
    from rich.table import Table
    from rich import box

    console.print(Panel("[bold]⚙  Transcription[/]  [dim]Whisper runs locally — no API key needed[/]", border_style="dim"))

    t = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    t.add_column(style="cyan", width=2)
    t.add_column(style="bold")
    t.add_column(style="dim")
    rows = [
        ("1", "tiny",     "39M  · ~32x  · English focus"),
        ("2", "base",     "74M  · ~16x  · Recommended ✓"),
        ("3", "small",    "244M · ~6x   · Better multilingual"),
        ("4", "medium",   "769M · ~2x   · High accuracy"),
        ("5", "large-v3", "1.5B · ~1x   · Best accuracy"),
        ("6", "turbo",    "809M · ~8x   · Needs GPU"),
    ]
    for num, name, desc in rows:
        t.add_row(num, name, desc)
    console.print(t)

    current = data.get("whisper", {}).get("model", "base")
    model = Prompt.ask(f"  Model [dim](current: {current})[/]", default=current)
    data.setdefault("whisper", {})["model"] = model

    lang = Prompt.ask(
        "  Language [dim](BCP-47 code, or blank for auto-detect)[/]",
        default=data.get("whisper", {}).get("language", ""),
    )
    if lang:
        data["whisper"]["language"] = lang
    elif "language" in data.get("whisper", {}):
        del data["whisper"]["language"]

    console.print(f"  [dim]→ Whisper [cyan]{model}[/] · lang=[cyan]{'auto' if not lang else lang}[/][/]")


def _cfg_analysis(data: dict) -> None:
    from rich.prompt import Prompt, Confirm

    console.print(Panel("[bold]🤖 Analysis / AI[/]  [dim]Summary, entities, key points, sentiment[/]", border_style="dim"))

    enabled = Confirm.ask(
        "  Enable by default with every harvest?",
        default=data.get("analysis", {}).get("enabled", False),
    )
    data.setdefault("analysis", {})["enabled"] = enabled

    provider = Prompt.ask(
        "  Provider",
        choices=["ollama", "anthropic", "openai"],
        default=data.get("analysis", {}).get("provider", "ollama"),
    )
    data["analysis"]["provider"] = provider

    if provider == "ollama":
        model = Prompt.ask("  Ollama model", default=data.get("analysis", {}).get("model", "llama3.2"))
        host = Prompt.ask("  Ollama host", default=data.get("analysis", {}).get("ollama_host", "http://localhost:11434"))
        data["analysis"]["model"] = model
        data["analysis"]["ollama_host"] = host
        console.print("  [dim]Tip: [cyan]ollama serve[/] & [cyan]ollama pull llama3.2[/][/]")
    elif provider == "anthropic":
        model = Prompt.ask("  Model", default=data.get("analysis", {}).get("model", "claude-haiku-4-5-20251001"))
        data["analysis"]["model"] = model
        console.print("  [dim]Set: [cyan]export ANTHROPIC_API_KEY=sk-ant-...[/][/]")
    elif provider == "openai":
        model = Prompt.ask("  Model", default=data.get("analysis", {}).get("model", "gpt-4o-mini"))
        data["analysis"]["model"] = model
        console.print("  [dim]Set: [cyan]export OPENAI_API_KEY=sk-...[/][/]")


def _cfg_cache(data: dict) -> None:
    from rich.prompt import Prompt, Confirm, IntPrompt
    from platformdirs import user_cache_dir

    console.print(Panel("[bold]💾 Cache[/]  [dim]Content-addressable — same URL never reprocessed[/]", border_style="dim"))

    enabled = Confirm.ask("  Enable?", default=data.get("cache", {}).get("enabled", True))
    data.setdefault("cache", {})["enabled"] = enabled

    if enabled:
        days = IntPrompt.ask("  TTL (days)", default=data.get("cache", {}).get("ttl_seconds", 604800) // 86400)
        data["cache"]["ttl_seconds"] = days * 86400

        mb = IntPrompt.ask("  Max size (MB)", default=data.get("cache", {}).get("max_size_mb", 2048))
        data["cache"]["max_size_mb"] = mb


def _cfg_extractor(data: dict) -> None:
    from rich.prompt import Prompt, IntPrompt

    console.print(Panel(
        "[bold]🔗 Extractor Chain[/]  [dim]Tried in order · circuit breaker per extractor[/]\n"
        "[dim]  ytdlp  — 1000+ platforms via yt-dlp[/]\n"
        "[dim]  cobalt — cobalt.tools public API (Instagram, TikTok, Twitter)[/]\n"
        "[dim]  html   — generic Open Graph scraper (metadata only)[/]",
        border_style="dim",
    ))

    current = data.get("extractor", {}).get("chain", ["ytdlp", "cobalt", "html"])
    chain_str = Prompt.ask("  Chain (comma-separated)", default=", ".join(current))
    data.setdefault("extractor", {})["chain"] = [x.strip() for x in chain_str.split(",") if x.strip()]

    cb = IntPrompt.ask(
        "  Circuit breaker — consecutive failures before skip",
        default=data.get("extractor", {}).get("cb_failure_threshold", 3),
    )
    data["extractor"]["cb_failure_threshold"] = cb

    cookies = Prompt.ask(
        "  yt-dlp cookies file [dim](blank to skip)[/]",
        default=data.get("extractor", {}).get("ytdlp_cookies_file", ""),
    )
    if cookies:
        data["extractor"]["ytdlp_cookies_file"] = cookies
    elif "ytdlp_cookies_file" in data.get("extractor", {}):
        del data["extractor"]["ytdlp_cookies_file"]


def _cfg_output(data: dict) -> None:
    from rich.prompt import Prompt, Confirm, IntPrompt
    from platformdirs import user_data_dir

    console.print(Panel("[bold]📁 Output[/]", border_style="dim"))

    keep = Confirm.ask("  Keep downloaded media after processing?", default=data.get("keep_media", False))
    data["keep_media"] = keep

    default_dir = str(Path(user_data_dir("harvest")) / "output")
    out_dir = Prompt.ask("  Output directory", default=data.get("output_dir", default_dir))
    data["output_dir"] = out_dir

    concurrency = IntPrompt.ask("  Max concurrent URLs", default=data.get("concurrency", 4))
    data["concurrency"] = concurrency


def _save_toml(path: Path, data: dict) -> None:
    try:
        import tomli_w
        with path.open("wb") as f:
            tomli_w.dump(data, f)
    except ImportError:
        # Manual TOML write fallback
        lines: list[str] = []
        for section, value in data.items():
            if isinstance(value, dict):
                lines.append(f"\n[{section}]")
                for k, v in value.items():
                    if isinstance(v, str):
                        lines.append(f'{k} = "{v}"')
                    elif isinstance(v, bool):
                        lines.append(f'{k} = {"true" if v else "false"}')
                    elif isinstance(v, list):
                        items = ", ".join(f'"{x}"' for x in v)
                        lines.append(f"{k} = [{items}]")
                    else:
                        lines.append(f"{k} = {v}")
            elif isinstance(value, str):
                lines.append(f'{section} = "{value}"')
            elif isinstance(value, bool):
                lines.append(f'{section} = {"true" if value else "false"}')
            else:
                lines.append(f"{section} = {value}")
        path.write_text("\n".join(lines) + "\n")


# ─── Status ───────────────────────────────────────────────────────────────────

@app.command()
def status(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Check dependencies and provider availability."""
    import shutil
    from rich.table import Table
    from rich import box

    cfg = load_config(config_file)
    console.print()
    console.print(Panel("[bold cyan]System Status[/]", border_style="cyan", padding=(0, 2)))
    console.print()

    t = Table(box=box.SIMPLE, show_header=True, padding=(0, 2))
    t.add_column("Component", style="bold", min_width=20)
    t.add_column("Status", min_width=6)
    t.add_column("Details", style="dim")

    # Python
    t.add_row("Python", "[green]✓[/]", f"{sys.version.split()[0]}")

    # yt-dlp
    try:
        import yt_dlp
        t.add_row("yt-dlp", "[green]✓[/]", yt_dlp.version.__version__)
    except ImportError:
        t.add_row("yt-dlp", "[red]✗[/]", "uv pip install yt-dlp")

    # faster-whisper
    try:
        import faster_whisper  # noqa: F401
        t.add_row("faster-whisper", "[green]✓[/]", "local transcription ready")
    except ImportError:
        t.add_row("faster-whisper", "[yellow]–[/]", "uv pip install faster-whisper  (optional)")

    # ffmpeg
    ff = shutil.which("ffmpeg")
    if ff:
        t.add_row("ffmpeg", "[green]✓[/]", ff)
    else:
        t.add_row("ffmpeg", "[red]✗[/]", "brew install ffmpeg")

    # Ollama
    try:
        import httpx
        async def _ollama():
            async with httpx.AsyncClient(timeout=2) as c:
                r = await c.get(f"{cfg.analysis.ollama_host}/api/version")
                return r.json().get("version", "?")
        ver = asyncio.run(_ollama())
        t.add_row("Ollama", "[green]✓[/]", f"v{ver} at {cfg.analysis.ollama_host}")
    except Exception:
        t.add_row("Ollama", "[dim]–[/]", "not running (ollama serve)")

    # API keys
    t.add_row(
        "Anthropic API",
        "[green]✓[/]" if cfg.analysis.anthropic_api_key else "[dim]–[/]",
        "key set" if cfg.analysis.anthropic_api_key else "ANTHROPIC_API_KEY not set",
    )
    t.add_row(
        "OpenAI API",
        "[green]✓[/]" if cfg.analysis.openai_api_key else "[dim]–[/]",
        "key set" if cfg.analysis.openai_api_key else "OPENAI_API_KEY not set",
    )

    # Cache
    from harvest.core.cache import ResultCache
    with ResultCache(cfg.cache) as cache:
        cs = cache.stats()
    t.add_row("Cache", "[green]✓[/]", f"{cs.get('entries', 0)} entries · {cs.get('size_mb', 0)} MB · {cs.get('directory', '')}")

    console.print(t)
    console.print()


# ─── Config ───────────────────────────────────────────────────────────────────

@app.command()
def config(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Show resolved configuration."""
    from rich.pretty import pprint
    cfg = load_config(config_file)
    pprint(cfg.model_dump(), console=console)


# ─── Cache ────────────────────────────────────────────────────────────────────

@cache_app.command("stats")
def cache_stats(config_file: Annotated[Optional[Path], typer.Option("--config")] = None) -> None:
    """Show cache stats."""
    from harvest.core.cache import ResultCache
    from rich.table import Table
    from rich import box
    cfg = load_config(config_file)
    with ResultCache(cfg.cache) as cache:
        s = cache.stats()
    t = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    t.add_column(style="dim"); t.add_column()
    for k, v in s.items():
        t.add_row(k, str(v))
    console.print(t)


@cache_app.command("clear")
def cache_clear(
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
    yes: Annotated[bool, typer.Option("--yes", "-y")] = False,
) -> None:
    """Wipe all cached results."""
    if not yes:
        typer.confirm("Clear all cached results?", abort=True)
    from harvest.core.cache import ResultCache
    cfg = load_config(config_file)
    with ResultCache(cfg.cache) as cache:
        n = cache.clear()
    console.print(f"  [green]Cleared {n} entries.[/]")


@cache_app.command("invalidate")
def cache_invalidate(
    url: Annotated[str, typer.Argument()],
    config_file: Annotated[Optional[Path], typer.Option("--config")] = None,
) -> None:
    """Remove a URL from cache."""
    from harvest.core.cache import ResultCache
    cfg = load_config(config_file)
    with ResultCache(cfg.cache) as cache:
        removed = cache.invalidate(url)
    console.print("  [green]Removed.[/]" if removed else "  [dim]Not in cache.[/]")


# ─── Models ───────────────────────────────────────────────────────────────────

@app.command()
def models() -> None:
    """List Whisper model sizes and trade-offs."""
    from rich.table import Table
    from rich import box
    t = Table(box=box.SIMPLE, title="Whisper Models", padding=(0, 2))
    t.add_column("Model", style="cyan bold")
    t.add_column("Params")
    t.add_column("Speed (CPU)")
    t.add_column("Notes")
    t.add_row("tiny",     "39M",  "~32x", "Fastest, English focus")
    t.add_row("base",     "74M",  "~16x", "[bold green]Recommended[/]")
    t.add_row("small",    "244M", "~6x",  "Better multilingual")
    t.add_row("medium",   "769M", "~2x",  "High accuracy")
    t.add_row("large-v3", "1.5B", "~1x",  "Best, slow on CPU")
    t.add_row("turbo",    "809M", "~8x",  "large-v3 quality, needs GPU")
    console.print(t)
    console.print("  [dim]Set with [cyan]--model <size>[/] or [cyan]HARVEST_WHISPER__MODEL=small[/][/]\n")


# ─── Version ──────────────────────────────────────────────────────────────────

def _version_cb(v: bool) -> None:
    if v:
        from importlib.metadata import version, PackageNotFoundError
        try:
            ver = version("harvest-cli")
        except PackageNotFoundError:
            ver = "0.1.0-dev"
        console.print(f"[cyan]harvest[/] {ver}")
        raise typer.Exit()


@app.callback()
def _root(
    version: Annotated[Optional[bool], typer.Option("--version", callback=_version_cb, is_eager=True)] = None,
) -> None:
    pass


# ─── Logging ──────────────────────────────────────────────────────────────────

def _configure_logging(level: str) -> None:
    import logging
    import structlog
    logging.basicConfig(level=getattr(logging, level, logging.WARNING))
    structlog.configure(wrapper_class=structlog.make_filtering_bound_logger(
        getattr(logging, level, logging.WARNING)
    ))


# ─── Entrypoint ───────────────────────────────────────────────────────────────

_KNOWN_COMMANDS = {"settings", "status", "config", "models", "cache", "run", "--help", "-h", "--version"}


def main() -> None:
    """Smart entrypoint: `harvest <url>` auto-routes to `harvest run <url>`."""
    import sys as _sys
    args = _sys.argv[1:]
    # If first arg looks like a URL and not a known subcommand, prepend 'run'
    if args and not args[0].startswith("-") and args[0] not in _KNOWN_COMMANDS:
        _sys.argv.insert(1, "run")
    app()


if __name__ == "__main__":
    main()
