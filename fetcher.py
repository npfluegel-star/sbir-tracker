import time
import logging
from datetime import date, timedelta
from dateutil.relativedelta import relativedelta

import requests
from rich.progress import Progress, SpinnerColumn, TextColumn, BarColumn, TaskProgressColumn

from config import (
    SBIR_API_BASE, AGENCIES, DOMAINS,
    REQUEST_DELAY, LOOKBACK_YEARS, BATCH_SIZE
)
from db import get_or_create_company, insert_award, get_last_run_date, log_run

logger = logging.getLogger(__name__)


def _date_from_lookback():
    """Return ISO date string LOOKBACK_YEARS ago from today."""
    d = date.today() - timedelta(days=365 * LOOKBACK_YEARS)
    return d.strftime("%m/%d/%Y")


def _iso_to_api(iso_date):
    """Convert YYYY-MM-DD → MM/DD/YYYY for the SBIR API."""
    y, m, d = iso_date.split("-")
    return f"{m}/{d}/{y}"


_HEADERS = {"User-Agent": "SBIR-research-pipeline/1.0"}
_RETRY_STATUSES = {429, 503}
_RETRY_WAIT = 30
_MAX_RETRIES = 3


def _get_with_retry(url, params):
    """GET with retry on 429/503; returns Response or None on failure."""
    for attempt in range(_MAX_RETRIES):
        resp = requests.get(url, params=params, headers=_HEADERS, timeout=15)
        if resp.status_code == 200:
            return resp
        if resp.status_code in _RETRY_STATUSES:
            logger.warning("SBIR API %s (attempt %d/%d) — waiting %ds", resp.status_code, attempt + 1, _MAX_RETRIES, _RETRY_WAIT)
            time.sleep(_RETRY_WAIT)
        else:
            logger.warning("SBIR API non-200 status %s for %s — skipping", resp.status_code, url)
            return None
    logger.warning("SBIR API still failing after %d retries — skipping", _MAX_RETRIES)
    return None


def fetch_sbir_awards(keyword, agency=None, date_from=None, date_to=None, rows=25):
    """
    Fetch all pages of SBIR awards matching keyword.
    Returns list of raw award dicts.
    """
    params = {
        "keyword": keyword,
        "rows": rows,
        "start": 0,
    }
    if agency:
        params["agency"] = agency
    if date_from:
        params["dateFrom"] = date_from
    if date_to:
        params["dateTo"] = date_to

    results = []
    url = f"{SBIR_API_BASE}/awards"

    while True:
        try:
            resp = _get_with_retry(url, params)
            if resp is None:
                break
            data = resp.json()
        except Exception as exc:
            logger.warning("SBIR API error (keyword=%s offset=%s): %s", keyword, params["start"], exc)
            break

        if not data:
            break

        results.extend(data)

        if len(data) < rows:
            break  # last page

        params["start"] += rows
        time.sleep(REQUEST_DELAY)

    return results


def _normalize_award(raw, company_id):
    """Map SBIR API fields → our awards schema."""
    agency = raw.get("agency", "") or ""
    contract = raw.get("contract", "") or ""
    award_id = f"{agency.upper()}-{contract}".strip("-")
    if not award_id or award_id == "-":
        award_id = f"{agency.upper()}-{raw.get('firm','')[:20]}-{raw.get('award_year','')}"

    # Phase parsing — field varies across records
    phase_raw = str(raw.get("phase", "") or "")
    if "II" in phase_raw.upper():
        phase = "II"
    elif "I" in phase_raw.upper():
        phase = "I"
    else:
        phase = phase_raw or None

    return {
        "award_id":    award_id,
        "company_id":  company_id,
        "agency":      agency,
        "program":     raw.get("program", "SBIR"),
        "phase":       phase,
        "amount":      raw.get("award_amount"),
        "fiscal_year": raw.get("award_year"),
        "abstract":    raw.get("abstract", ""),
        "date_awarded": raw.get("proposal_award_date", ""),
        "topic":       raw.get("research_area_keywords", ""),
    }


def run_full_pull(conn):
    """
    Pull all SBIR awards for configured domains × agencies.
    Uses last run date if available, else LOOKBACK_YEARS.
    """
    last_run = get_last_run_date(conn, "sbir")
    today = date.today()
    if last_run:
        last_dt = date.fromisoformat(last_run)
        if last_dt >= today:
            # Already ran today with actual data — nothing new to fetch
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
        date_from = (last_dt + timedelta(days=1)).strftime("%m/%d/%Y")
    else:
        date_from = _date_from_lookback()

    date_to = today.strftime("%m/%d/%Y")

    # Build keyword list — all unique keywords across all domains
    keywords = list({kw for kws in DOMAINS.values() for kw in kws})

    total_fetched = 0
    total_new = 0
    seen_this_run = set()

    combos = [(kw, ag) for kw in keywords for ag in AGENCIES]

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(),
        TaskProgressColumn(),
    ) as progress:
        task = progress.add_task("Fetching SBIR awards…", total=len(combos))

        for keyword, agency in combos:
            progress.update(task, description=f"[cyan]{keyword}[/] / {agency}")
            raw_awards = fetch_sbir_awards(
                keyword=keyword,
                agency=agency,
                date_from=date_from,
                date_to=date_to,
            )
            total_fetched += len(raw_awards)

            for raw in raw_awards:
                firm_name = raw.get("firm", "Unknown")
                state = raw.get("state", "")
                company_id = get_or_create_company(conn, firm_name, state)

                award_dict = _normalize_award(raw, company_id)
                aid = award_dict["award_id"]

                if aid in seen_this_run:
                    continue
                seen_this_run.add(aid)

                _, is_new = insert_award(conn, award_dict)
                if is_new:
                    total_new += 1

            progress.advance(task)

    log_run(conn, "sbir", total_fetched, total_new, "ok")
    print(f"\nPull complete: {total_fetched} fetched, {total_new} new awards inserted.")
    return total_fetched, total_new
