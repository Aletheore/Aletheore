"""The savings meter in Aletheore's monochrome terminal style."""

import math
from pathlib import Path

from rich.console import Console, Group
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from aletheore import ui
from aletheore.token_meter import MCP_CHARS_PER_TOKEN

_MAX_BAR_WIDTH = 24
_MIN_BAR_WIDTH = 6


def _bar_width(terminal_width: int) -> int:
    """Leave room for labels, numbers and the panel border."""
    return max(_MIN_BAR_WIDTH, min(_MAX_BAR_WIDTH, terminal_width - 36))


def _bar(value: int, scale: int, size: int = _MAX_BAR_WIDTH) -> str:
    """Block bar; any non-zero value shows at least one block."""
    if scale <= 0 or value <= 0:
        return "·" * size
    filled = max(1, round(size * value / scale))
    return "█" * filled + "·" * (size - filled)


def _comparison_rows(totals) -> list[tuple[str, int, int]]:
    """(label, naive tokens, actual tokens) for each source with measured savings."""
    rows = []
    if totals.read_denials:
        rows.append(("Rereads", totals.read_tokens_estimated, 0))
    if totals.mcp_trims:
        # Delivered tokens are measured; the naive figure is delivered plus the saving
        # shown above, so "without" minus "with" is exactly the saved figure.
        actual = math.ceil(totals.mcp_delivered_chars / MCP_CHARS_PER_TOKEN)
        rows.append(("MCP output", actual + totals.mcp_tokens_estimated, actual))
    return rows


def _breakdown_lines(totals, width: int) -> list[Text]:
    """Where the saving came from, and naive vs actual per source (estimated tokens)."""
    size = _bar_width(width)
    rows = _comparison_rows(totals)
    saved = totals.read_tokens_estimated + totals.mcp_tokens_estimated
    if not rows or not saved:
        return []
    lines = [Text("\nWhere savings came from · all time", style="bold")]
    for label, saved_tokens in (
        ("Denied rereads", totals.read_tokens_estimated),
        ("Trimmed MCP", totals.mcp_tokens_estimated),
    ):
        if saved_tokens:
            lines.append(Text(f"{label:<15}{_bar(saved_tokens, saved, size)} ~{saved_tokens:,} ({round(100 * saved_tokens / saved)}%)"))
    scale = max(naive for _, naive, _ in rows)
    lines.append(Text("\nWithout vs with Aletheore · all time", style="bold"))
    for label, naive, actual in rows:
        lines.append(Text(f"{label:<12}without  {_bar(naive, scale, size)} ~{naive:,}"))
        lines.append(Text(f"{'':<12}with     {_bar(actual, scale, size)} ~{actual:,}"))
    return lines


def render_meter(summary, project: Path, *, guard_configured: bool, profile_status: str, width: int, height: int,
                 include_heading: bool = True):
    """Keep observed facts and estimated tokens distinct, including an honest empty state."""
    heading = ui.command_header("Token savings meter", width=width, height=height, subtitle=str(project.resolve()))

    periods = (("Today", summary.today), ("This week", summary.this_week), ("All time", summary.all_time))
    totals = summary.all_time
    empty = not (totals.read_denials or totals.mcp_trims)
    content = []
    if empty:
        content.append(Text("No savings recorded yet", style="bold"))
        content.append(Text("Savings appear as Aletheore observes denied rereads or shortened MCP responses."))
        content.append(Text(""))

    table = Table(box=None, padding=(0, 1), expand=True, show_edge=False)
    table.add_column("Estimated tokens", style="bold")
    table.add_column("Read guard", justify="right")
    table.add_column("MCP budget", justify="right")
    for label, period in periods:
        read = f"~{period.read_tokens_estimated:,}" if period.read_denials else "—"
        mcp = f"~{period.mcp_tokens_estimated:,}" if period.mcp_trims else "—"
        table.add_row(label, read, mcp)
    content.append(table)

    if not empty:
        content.append(Text("\nObserved · all time", style="bold"))
        content.append(Text(f"{totals.read_denials:,} rereads denied · {totals.read_bytes:,} file bytes"))
        content.append(Text(f"{totals.mcp_trims:,} MCP trims · {totals.mcp_omitted_chars_measured:,} characters omitted"))

    content.extend(_breakdown_lines(totals, width))

    content.append(Text("\nRead guard  " + ("On · registered for Claude Code" if guard_configured else "Off · read savings unmeasured")))
    content.append(Text(f"Lean profile  {profile_status} · savings unmeasured"))
    if not (project / ".aletheore").is_dir():
        content.append(Text("\nScan this project first to create the local evidence used by the meter."))
    if summary.corrupt_events:
        content.append(Text(f"\nSkipped {summary.corrupt_events} unreadable, unsafe, or corrupt meter files/state paths; totals may be incomplete.", style="bold"))

    notes = Text("— no observations · ~ estimates: file bytes ÷ 4 or omitted characters ÷ 4.\n", style="dim")
    notes.append("Local observations are measured; tokens are not model-reported usage.", style="dim")
    settings = Text("\nRead-guard settings\n", style="bold")
    settings.append(str(project.resolve() / ".claude" / "settings.local.json"), style="dim")
    if not guard_configured:
        settings.append("\nEnable from the meter menu, or run the meter with --enable-read-guard.")
    lead = [heading, Text("")] if include_heading else [Text(str(project.resolve()), style="dim"), Text("")]
    return Group(*lead, Panel(Group(*content), title="Local savings", title_align="left"), notes, settings)


def print_meter(summary, project: Path, *, guard_configured: bool, profile_status: str,
                header_shown: bool = False) -> None:
    console = Console(color_system=None, highlight=False)
    console.print(render_meter(summary, project, guard_configured=guard_configured,
                               profile_status=profile_status, width=console.width, height=console.height,
                               include_heading=not header_shown))
