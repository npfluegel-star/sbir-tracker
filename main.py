import argparse
import csv
import logging
import os
import sys
from datetime import date

from rich.console import Console
from rich.table import Table

import db as dbmod
from config import DB_PATH, LOG_PATH, DOMAINS
from fetcher import run_full_pull
from enricher import run_enrichment
from signals import detect_signals, get_top_companies
from db import get_awards_for_export, get_companies_for_export

# ---------------------------------------------------------------------------
# Logging setup
# ---------------------------------------------------------------------------
os.makedirs(os.path.dirname(LOG_PATH), exist_ok=True)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    handlers=[
        logging.FileHandler(LOG_PATH),
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("main")
console = Console()


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

def cmd_init(args):
    conn = dbmod.init_db(DB_PATH)
    conn.close()
    console.print("[green]Database initialised.[/green]")


def cmd_pull(args):
    conn = dbmod.init_db(DB_PATH)
    console.rule("[bold blue]Step 1 — Fetching SBIR awards")
    run_full_pull(conn)

    console.rule("[bold blue]Step 2 — Enriching awards")
    run_enrichment(conn)

    console.rule("[bold blue]Step 3 — Detecting signals")
    detect_signals(conn)

    conn.close()


def cmd_enrich(args):
    conn = dbmod.init_db(DB_PATH)
    console.rule("[bold blue]Enriching unenriched awards")
    run_enrichment(conn)
    conn.close()


def cmd_show(args):
    conn = dbmod.init_db(DB_PATH)
    domain = getattr(args, "domain", None)
    companies = get_top_companies(conn, limit=20, domain=domain)
    conn.close()

    table = Table(title="Top Companies by Signal Count", show_lines=True)
    table.add_column("Company",       style="cyan",  max_width=30)
    table.add_column("State",         style="white", width=6)
    table.add_column("Domain",        style="magenta", max_width=16)
    table.add_column("Awards",        justify="right")
    table.add_column("Total $",       justify="right", style="green")
    table.add_column("Signals",       justify="right", style="yellow")
    table.add_column("First Seen",    max_width=12)
    table.add_column("Summary",       max_width=50)

    for c in companies:
        table.add_row(
            c["name"] or "",
            c["state"] or "",
            c["domain_tag"] or c["domain"] if "domain" in c else (c.get("domain_tag") or ""),
            str(c["award_count"]),
            f"${c['total_amount']:,.0f}",
            str(c["signal_count"]),
            c["first_seen"] or "",
            (c["summary"] or "")[:120],
        )

    console.print(table)


def cmd_export(args):
    domain = getattr(args, "domain", None)
    conn = dbmod.init_db(DB_PATH)
    awards = get_awards_for_export(conn, domain=domain)
    companies = get_companies_for_export(conn, domain=domain)
    conn.close()

    os.makedirs("data", exist_ok=True)
    stamp = date.today().strftime("%Y%m%d")
    suffix = f"_{domain}" if domain else ""

    awards_file = f"data/awards{suffix}_{stamp}.csv"
    award_fields = [
        "company", "state", "domain_tag",
        "award_id", "agency", "program", "phase",
        "amount", "fiscal_year", "date_awarded",
        "tech_domain", "core_tech", "dev_stage",
        "summary", "key_terms", "abstract",
    ]
    with open(awards_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=award_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(awards)

    companies_file = f"data/companies{suffix}_{stamp}.csv"
    company_fields = [
        "name", "state", "domain_tag", "website",
        "award_count", "total_amount", "most_recent_award", "first_seen",
        "phase_upgrade", "high_value", "multi_award", "recent_active",
        "signal_count", "ai_summary",
    ]
    with open(companies_file, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=company_fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(companies)

    console.print(f"[green]awards   → {awards_file} ({len(awards)} rows)[/green]")
    console.print(f"[green]companies → {companies_file} ({len(companies)} rows)[/green]")


# ---------------------------------------------------------------------------
# CLI entry point
# ---------------------------------------------------------------------------

def main():
    parser = argparse.ArgumentParser(
        prog="sbir_tracker",
        description="SBIR/STTR grant monitoring pipeline",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("init",   help="Initialise the database")
    sub.add_parser("pull",   help="Fetch awards, enrich, and detect signals")
    sub.add_parser("enrich", help="Enrich unenriched awards only (backfill)")

    show_p = sub.add_parser("show",   help="Display top companies table")
    show_p.add_argument(
        "--domain",
        choices=list(DOMAINS.keys()),
        default=None,
        help="Filter by tech domain",
    )

    export_p = sub.add_parser("export", help="Export awards and companies to CSV")
    export_p.add_argument(
        "--domain",
        choices=list(DOMAINS.keys()),
        default=None,
        help="Filter export to one tech domain",
    )

    args = parser.parse_args()

    dispatch = {
        "init":   cmd_init,
        "pull":   cmd_pull,
        "enrich": cmd_enrich,
        "show":   cmd_show,
        "export": cmd_export,
    }
    dispatch[args.command](args)


if __name__ == "__main__":
    main()
