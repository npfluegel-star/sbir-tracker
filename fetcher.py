import time
import logging
from datetime import date, timedelta

import requests
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from config import (
    USASPENDING_API_BASE, DOMAINS,
    REQUEST_DELAY, LOOKBACK_YEARS, BATCH_SIZE
)
from db import get_or_create_company, insert_award, get_last_run_date, log_run

logger = logging.getLogger(__name__)


def _date_from_lookback():
    """Return ISO date string LOOKBACK_YEARS ago from today."""
    d = date.today() - timedelta(days=365 * LOOKBACK_YEARS)
    return d.strftime("%Y-%m-%d")


_HEADERS = {"Content-Type": "application/json", "User-Agent": "SBIR-research-pipeline/1.0"}
_RETRY_STATUSES = {429, 503}
_RETRY_WAIT = 30
_MAX_RETRIES = 3
_PAGE_LIMIT = 100
_MAX_RECORDS_PER_RUN = 500
_WINDOW_DAYS = 90

_AWARD_FIELDS = [
    "Award ID",
    "Recipient Name",
    "Recipient Location State Code",
    "Award Amount",
    "Awarding Agency",
    "Start Date",
    "Description",
]

# USASpending requires type codes from one group per request
_SBIR_CONTRACT_CODES = ["A", "B", "C", "D"]   # DOD/NASA SBIR contracts
_SBIR_GRANT_CODES = ["04"]                      # NIH/NSF SBIR project grants


def _post_with_retry(url, payload):
    """POST with retry on 429/503; returns Response or None on failure."""
    for attempt in range(_MAX_RETRIES):
        resp = requests.post(url, json=payload, headers=_HEADERS, timeout=30)
        if resp.status_code == 200:
            return resp
        if resp.status_code in _RETRY_STATUSES:
            logger.warning(
                "USASpending API %s (attempt %d/%d) — waiting %ds",
                resp.status_code, attempt + 1, _MAX_RETRIES, _RETRY_WAIT,
            )
            time.sleep(_RETRY_WAIT)
        else:
            logger.warning("USASpending API non-200 status %s — skipping", resp.status_code)
            return None
    logger.warning("USASpending API still failing after %d retries — skipping", _MAX_RETRIES)
    return None


def _fetch_pages(type_codes, keyword, time_period):
    """Paginate one award-type group from USASpending; post-filter to SBIR/STTR."""
    filters = {"award_type_codes": type_codes, "keywords": [keyword]}
    if time_period:
        filters["time_period"] = time_period

    url = f"{USASPENDING_API_BASE}/search/spending_by_award/"
    results = []
    page = 1

    while True:
        payload = {
            "filters": filters,
            "fields": _AWARD_FIELDS,
            "page": page,
            "limit": _PAGE_LIMIT,
            "sort": "Award Amount",
            "order": "desc",
        }
        try:
            resp = _post_with_retry(url, payload)
            if resp is None:
                break
            data = resp.json()
        except Exception as exc:
            logger.warning("USASpending API error (codes=%s keyword=%s page=%d): %s", type_codes, keyword, page, exc)
            break

        batch = data.get("results", [])
        if not batch:
            break

        # Domain keywords alone return non-SBIR awards; keep only genuine SBIR/STTR
        results.extend(
            r for r in batch
            if "SBIR" in (r.get("Description") or "").upper()
            or "STTR" in (r.get("Description") or "").upper()
        )

        if not data.get("page_metadata", {}).get("hasNext", False):
            break

        page += 1
        time.sleep(REQUEST_DELAY)

    return results


def fetch_sbir_awards(keyword, date_from=None, date_to=None):
    """
    Fetch SBIR/STTR awards matching keyword from USASpending.
    Makes separate calls for contracts (A-D) and project grants (04) because
    the API rejects mixing type-code groups. Post-filters to SBIR/STTR records.
    Returns list of raw award dicts.
    """
    time_period = []
    if date_from or date_to:
        period = {}
        if date_from:
            period["start_date"] = date_from
        if date_to:
            period["end_date"] = date_to
        time_period = [period]

    results = _fetch_pages(_SBIR_CONTRACT_CODES, keyword, time_period)
    results += _fetch_pages(_SBIR_GRANT_CODES, keyword, time_period)
    return results


def _fiscal_year_from_date(date_str):
    """Derive US federal fiscal year (Oct–Sep) from a YYYY-MM-DD string."""
    if not date_str:
        return None
    try:
        d = date.fromisoformat(str(date_str)[:10])
        return d.year + 1 if d.month >= 10 else d.year
    except ValueError:
        return None


def _normalize_award(raw, company_id):
    """Map USASpending API fields → our awards schema."""
    award_id = raw.get("Award ID", "") or ""
    agency = raw.get("Awarding Agency", "") or ""
    start_date = raw.get("Start Date", "") or ""
    desc = (raw.get("Description") or "").upper()

    if "PHASE II" in desc:
        phase = "II"
    elif "PHASE I" in desc:
        phase = "I"
    else:
        phase = None

    return {
        "award_id":    award_id,
        "company_id":  company_id,
        "agency":      agency,
        "program":     "SBIR",
        "phase":       phase,
        "amount":      raw.get("Award Amount"),
        "fiscal_year": _fiscal_year_from_date(start_date),
        "abstract":    raw.get("Description", "") or "",
        "date_awarded": start_date,
        "topic":       None,
    }


def run_full_pull(conn):
    """
    Pull all SBIR awards for configured domain keywords (no agency filter).
    Uses last run date if available, else LOOKBACK_YEARS.
    """
    today = date.today()
    date_from = (today - timedelta(days=_WINDOW_DAYS)).strftime("%Y-%m-%d")
    date_to = today.strftime("%Y-%m-%d")

    last_run = get_last_run_date(conn, "sbir")
    if last_run:
        last_dt = date.fromisoformat(last_run)
        if last_dt >= today:
            cur = conn.cursor()
            cur.execute(
                "SELECT records_fetched FROM runs WHERE source='sbir' AND run_date=? ORDER BY run_id DESC LIMIT 1",
                (today.isoformat(),)
            )
            row = cur.fetchone()
            if row and row["records_fetched"] > 0:
                print("Already ran today with data. Skipping fetch.")
                return 0, 0
            # Last run today had 0 records (e.g. network failure) — allow retry

    print(f"Fetching awards from {date_from} to {date_to}")

    # Build keyword list — all unique keywords across all domains
    keywords = list({kw for kws in DOMAINS.values() for kw in kws})

    total_fetched = 0
    total_new = 0
    seen_this_run = set()
    cap_hit = False

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
    ) as progress:
        task = progress.add_task("Fetching SBIR awards…", total=len(keywords))

        for keyword in keywords:
            if cap_hit:
                break
            progress.update(task, description=f"[cyan]{keyword}[/]")
            raw_awards = fetch_sbir_awards(
                keyword=keyword,
                date_from=date_from,
                date_to=date_to,
            )
            if total_fetched + len(raw_awards) >= _MAX_RECORDS_PER_RUN:
                budget = _MAX_RECORDS_PER_RUN - total_fetched
                raw_awards = raw_awards[:budget]
                cap_hit = True
                logger.warning(
                    "Record cap of %d hit after keyword '%s' — stopping fetch early",
                    _MAX_RECORDS_PER_RUN, keyword,
                )
            total_fetched += len(raw_awards)

            for raw in raw_awards:
                firm_name = raw.get("Recipient Name", "Unknown") or "Unknown"
                state = raw.get("Recipient Location State Code", "") or ""
                company_id = get_or_create_company(conn, firm_name, state)

                award_dict = _normalize_award(raw, company_id)
                aid = award_dict["award_id"]

                if not aid or aid in seen_this_run:
                    continue
                seen_this_run.add(aid)

                _, is_new = insert_award(conn, award_dict)
                if is_new:
                    total_new += 1

            progress.advance(task)

    log_run(conn, "sbir", total_fetched, total_new, "ok")
    print(f"\nPull complete: {total_fetched} fetched, {total_new} new awards inserted.")
    return total_fetched, total_new
