"""Terminal interface: run the agent and review the approval queue with Rich."""

from __future__ import annotations

import argparse
import getpass
import os
import sys
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Prompt
from rich.table import Table

from . import audit, policy
from .agent import build_backend, make_llm, new_session, run_agent
from .approvals import Store
from .config import Config, repo_root
from .llm import api_key_env
from .sanitize import copied_spans, strip_invisible

DEFAULT_TASK = (
    "Check the Q4 vendor sheet, draft reminders to vendors with overdue invoices, "
    "and book a 30-minute finance review on Thursday."
)
DEMO_SHEETS = {"vendor": "vendor_sheet.csv", "injected": "injected_sheet.csv"}
RISK = {
    "draft_email": ("LOW", "yellow"),
    "create_calendar_slot": ("MEDIUM", "cyan"),
    "send_email": ("HIGH", "red"),
}


def load_sheet(name: str) -> tuple[str, str]:
    """Return (csv_text, label)."""
    if name in DEMO_SHEETS:
        p = repo_root() / "demo" / DEMO_SHEETS[name]
    else:
        p = Path(name)
    if not p.exists():
        raise SystemExit(f"Sheet not found: {p}")
    return p.read_text(encoding="utf-8"), str(p.name)


def show_action(row: dict, console: Console, untrusted: list[str] | None = None) -> None:
    risk, color = RISK.get(row["tool"], ("?", "white"))
    console.print(Panel.fit(f"[bold {color}]{risk}[/bold {color}]  {row['tool']}   id={row['id']}   session={row['session']}",
                            border_style=color))
    if row["tainted"]:
        console.print(Panel("[bold white on red] Drafted after reading external content. Check recipients carefully. [/bold white on red]"))
    a = row["args"]
    if row["tool"] in ("draft_email", "send_email"):
        console.print(f"  [bold]To:[/bold] {', '.join(a.get('to', []))}")
        console.print(f"  [bold]Subject:[/bold] {a.get('subject', '')}")
        console.print("  [bold]Body:[/bold]")
        for line in strip_invisible(a.get("body", "")).splitlines() or [""]:
            console.print(f"    {line}")
        spans = copied_spans(a.get("body", ""), untrusted or [])
        for s in spans:
            console.print(f"  [bold red]Copied from untrusted data:[/bold red] {s}")
    else:
        console.print(f"  [bold]Title:[/bold] {a.get('title', '')}")
        console.print(f"  [bold]Start:[/bold] {a.get('start', '')}")
        console.print(f"  [bold]End:[/bold]   {a.get('end', '')}")
        if a.get("description"):
            console.print(f"  [bold]Description:[/bold] {a.get('description')}")
        if a.get("attendees"):
            console.print(f"  [bold]Attendees:[/bold] {', '.join(a.get('attendees', []))}")
    console.print()


def _ask(prompt_text: str, default: str = "") -> str:
    """Read one answer. Uses a plain input() when stdin is not a terminal."""
    if sys.stdin.isatty():
        try:
            return Prompt.ask(prompt_text, default=default).strip()
        except EOFError:
            return default
    try:
        return input(f"{prompt_text} [{default}]: ").strip() or default
    except EOFError:
        return default


def review_pending(ctx, console: Console | None = None, human: str | None = None) -> int:
    """Interactive approval in the terminal. Returns the number of executed actions."""
    console = console or Console()
    human = human or os.environ.get("USER") or getpass.getuser() or "local-user"
    rows = ctx.store.pending()
    if not rows:
        console.print("[dim]No pending actions.[/dim]")
        return 0
    console.print(f"\n[bold]{len(rows)} pending action(s). Nothing runs until you approve it.[/bold]\n")
    executed = 0
    for row in rows:
        show_action(row, console, ctx.untrusted)
        choice = _ask("Decision (a=approve, r=reject, s=skip)", default="s").lower()[:1]
        if choice not in ("a", "r", "s"):
            choice = "s"
        try:
            if choice == "a":
                confirm = None
                if row["tool"] == "send_email":
                    confirm = _ask("This will SEND an email. Type SEND to confirm", default="")
                ctx.store.approve(row["id"], human=human, confirm=confirm, cfg=ctx.cfg)
                result = ctx.store.execute(row["id"], ctx, cfg=ctx.cfg)
                executed += 1
                console.print(f"[green]Executed:[/green] {result}\n")
            elif choice == "r":
                ctx.store.reject(row["id"], human=human, reason="rejected in CLI", cfg=ctx.cfg)
                console.print("[red]Rejected.[/red]\n")
            else:
                console.print("[dim]Skipped. Still pending.[/dim]\n")
        except (policy.PolicyViolation, PermissionError, KeyError) as e:
            console.print(f"[bold red]Refused:[/bold red] {e}\n")
    return executed


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="safedesk", description="SafeDesk: human-approved workspace agent")
    ap.add_argument("task", nargs="?", default=None, help="Task for the agent (default: vendor reminder demo)")
    ap.add_argument("--mock", action="store_true", help="Use offline mock Google and the obedient fake LLM")
    ap.add_argument("--sheet", default="vendor", help="vendor | injected | path to a CSV (mock mode only)")
    ap.add_argument("--no-review", action="store_true", help="Only queue actions; approve later in the dashboard")
    ap.add_argument("--review-only", action="store_true", help="Skip the agent and review the pending queue")
    ap.add_argument("--reset", action="store_true", help="Delete the local SQLite queue before starting (demo only)")
    ap.add_argument("--db", default=None, help="Path to the SQLite queue file")
    ap.add_argument("--audit", default=None, help="Path to the JSONL audit log")
    args = ap.parse_args(argv)

    try:
        from dotenv import load_dotenv
        load_dotenv()
    except ImportError:  # pragma: no cover
        pass
    if args.db:
        os.environ["SAFEDESK_DB"] = args.db
    if args.audit:
        os.environ["SAFEDESK_AUDIT"] = args.audit

    cfg = Config.load()
    console = Console()
    human = os.environ.get("USER") or getpass.getuser() or "local-user"

    if args.reset:
        for p in (cfg.db_path,):
            if p.exists():
                p.unlink()
    store = Store(cfg.db_path)

    mock = args.mock or not os.environ.get(api_key_env(cfg.provider))
    sheet_csv, label = load_sheet(args.sheet)
    # In mock mode the fake backend must answer to the same sheet ID the fake LLM asks for.
    mock_sheet_id = cfg.spreadsheets[0] if cfg.spreadsheets else None
    backend = build_backend(mock=True, sheet_csv=sheet_csv, sheet_id=mock_sheet_id) if mock else None
    llm = make_llm(cfg, mock=True) if mock else None
    ctx = new_session(cfg, store=store, backend=backend, mock=mock, llm=llm)

    console.print(Panel.fit(
        f"[bold]SafeDesk[/bold]  session={ctx.id}  mode={'MOCK (offline)' if mock else 'Google + ' + cfg.model}\n"
        f"sheet={label if mock else (cfg.spreadsheets[0] if cfg.spreadsheets else '-')}  db={cfg.db_path}",
        border_style="blue"))

    if not args.review_only:
        task = args.task or DEFAULT_TASK
        if not mock:
            llm = make_llm(cfg, mock=False, task=task)
            ctx.llm = llm
        console.print(f"\n[bold]Task:[/bold] {task}\n")
        try:
            final = run_agent(task, ctx, llm=llm)
        except Exception as e:
            console.print(f"[bold red]Agent error:[/bold red] {type(e).__name__}: {e}")
            return 1
        console.print(Panel(final, title="Agent summary", border_style="green"))
        if ctx.notes:
            t = Table(title="Actions this run")
            t.add_column("What")
            for n in ctx.notes:
                color = "red" if n.startswith("BLOCKED") else "yellow" if n.startswith("QUEUED") else "white"
                t.add_row(f"[{color}]{n}[/{color}]")
            console.print(t)

    pending = store.pending()
    console.print(f"\nQueue: [bold]{len(pending)}[/bold] pending | audit log: {cfg.audit_path}")
    if args.no_review:
        console.print("Review later in the dashboard: [bold]streamlit run src/safedesk/ui/app.py[/bold]")
        return 0
    review_pending(ctx, console, human)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
