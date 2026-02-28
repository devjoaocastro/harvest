"""Rich display helpers — everything the terminal shows."""

from __future__ import annotations

from datetime import timedelta
from typing import TYPE_CHECKING

from rich.columns import Columns
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    MofNCompleteColumn,
    Progress,
    SpinnerColumn,
    TaskProgressColumn,
    TextColumn,
    TimeElapsedColumn,
)
from rich.rule import Rule
from rich.table import Table
from rich.text import Text
from rich import box

if TYPE_CHECKING:
    from harvest.core.models import HarvestBatch, HarvestResult

console = Console(highlight=False)
err_console = Console(stderr=True, highlight=False)

BRAND = "[bold cyan]harvest[/]"


def print_banner() -> None:
    console.print(
        Panel(
            "[bold cyan]harvest[/] [dim]— intelligence from any link[/]",
            border_style="cyan",
            padding=(0, 2),
        )
    )


def make_progress() -> Progress:
    return Progress(
        SpinnerColumn(spinner_name="dots"),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=30, style="cyan", complete_style="bold cyan"),
        MofNCompleteColumn(),
        TimeElapsedColumn(),
        console=console,
        transient=True,
    )


def print_result(result: "HarvestResult", verbose: bool = False) -> None:
    """Render a single HarvestResult to the console."""
    status_icon = {
        "done": "[bold green]✓[/]",
        "failed": "[bold red]✗[/]",
        "cached": "[dim]◈[/]",
    }.get(result.status.value if result.status.value != "done" else "done", "?")

    if result.status.value == "failed":
        console.print(f"  {status_icon} [red]{escape(result.url)}[/]")
        if result.error:
            console.print(f"     [dim red]{escape(result.error[:120])}[/]")
        return

    cached_tag = " [dim](cached)[/]" if result.cached else ""
    title = (result.media.title or result.url) if result.media else result.url
    console.print(f"  {status_icon} [bold]{escape(title[:80])}[/]{cached_tag}")

    if result.media:
        m = result.media
        parts: list[str] = []
        if m.author:
            parts.append(f"[cyan]{escape(m.author.name)}[/]")
        if m.platform:
            parts.append(f"[dim]{m.platform.value}[/]")
        if m.duration_seconds:
            mins, secs = divmod(int(m.duration_seconds), 60)
            parts.append(f"[dim]{mins}:{secs:02d}[/]")
        if m.engagement and m.engagement.views:
            parts.append(f"[dim]{_fmt_num(m.engagement.views)} views[/]")
        if parts:
            console.print(f"     {' · '.join(parts)}")

    if result.transcript:
        t = result.transcript
        wc = t.word_count
        console.print(
            f"     [dim]Transcript: {t.language.upper()} · "
            f"{wc:,} words · {t.processing_seconds:.1f}s[/]"
        )
        if verbose:
            preview = t.full_text[:300]
            console.print(f"     [italic dim]{escape(preview)}…[/]")

    if result.analysis:
        a = result.analysis
        console.print(f"     [dim]Analysis via {a.model_used}[/]")
        console.print(f"     [bold white]{escape(a.summary[:200])}[/]")
        if a.key_points and verbose:
            for kp in a.key_points[:3]:
                console.print(f"       [dim]•[/] {escape(kp)}")
        if a.topics:
            topic_str = " ".join(f"[cyan]#{t}[/]" for t in a.topics[:5])
            console.print(f"     {topic_str}")


def print_batch_summary(batch: "HarvestBatch") -> None:
    console.print()
    console.print(Rule(style="dim"))

    table = Table(box=box.SIMPLE, show_header=False, padding=(0, 2))
    table.add_column(style="dim")
    table.add_column(justify="right")

    table.add_row("Total", str(batch.total))
    table.add_row("[green]Succeeded[/]", f"[green]{batch.succeeded}[/]")
    if batch.failed:
        table.add_row("[red]Failed[/]", f"[red]{batch.failed}[/]")
    if batch.cached:
        table.add_row("[dim]From cache[/]", str(batch.cached))
    table.add_row("[dim]Elapsed[/]", f"{batch.total_seconds:.1f}s")

    console.print(table)


def print_error(msg: str) -> None:
    err_console.print(f"[bold red]Error:[/] {escape(msg)}")


def print_warning(msg: str) -> None:
    console.print(f"[yellow]Warning:[/] {escape(msg)}")


# ── helpers ───────────────────────────────────────────────────────────────────

def _fmt_num(n: int) -> str:
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f}M"
    if n >= 1_000:
        return f"{n / 1_000:.1f}K"
    return str(n)
