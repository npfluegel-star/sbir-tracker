import logging
from datetime import date, timedelta

from db import insert_signal

logger = logging.getLogger(__name__)

HIGH_VALUE_THRESHOLD = 750_000
MULTI_AWARD_WINDOW_DAYS = 548  # ~18 months
RECENT_DAYS = 90


def _signal_exists(conn, company_id, signal_type):
    cur = conn.cursor()
    cur.execute(
        "SELECT 1 FROM signals WHERE company_id=? AND signal_type=?",
        (company_id, signal_type),
    )
    return cur.fetchone() is not None


def _detect_multi_award(conn):
    """Companies with 2+ awards in any 18-month window."""
    cur = conn.cursor()
    cur.execute(
        """SELECT company_id, date_awarded
           FROM awards
           WHERE date_awarded IS NOT NULL AND date_awarded != ''
           ORDER BY company_id, date_awarded"""
    )
    rows = cur.fetchall()

    # Group dates by company
    company_dates = {}
    for row in rows:
        cid = row["company_id"]
        company_dates.setdefault(cid, []).append(row["date_awarded"])

    count = 0
    for cid, dates in company_dates.items():
        # Sliding window check
        found = False
        for i in range(len(dates)):
            for j in range(i + 1, len(dates)):
                try:
                    d1 = date.fromisoformat(dates[i][:10])
                    d2 = date.fromisoformat(dates[j][:10])
                    if abs((d2 - d1).days) <= MULTI_AWARD_WINDOW_DAYS:
                        found = True
                        break
                except ValueError:
                    continue
            if found:
                break

        if found and not _signal_exists(conn, cid, "multi_award"):
            insert_signal(
                conn, cid, "multi_award",
                date.today().isoformat(),
                f"2+ awards within 18-month window",
                "signals.py",
            )
            count += 1

    return count


def _detect_phase_upgrade(conn):
    """Companies with both a Phase I and Phase II award."""
    cur = conn.cursor()
    cur.execute(
        """SELECT DISTINCT company_id FROM awards WHERE phase = 'I'
           INTERSECT
           SELECT DISTINCT company_id FROM awards WHERE phase = 'II'"""
    )
    rows = cur.fetchall()
    count = 0
    for row in rows:
        cid = row["company_id"]
        if not _signal_exists(conn, cid, "phase_upgrade"):
            insert_signal(
                conn, cid, "phase_upgrade",
                date.today().isoformat(),
                "Has both Phase I and Phase II awards",
                "signals.py",
            )
            count += 1
    return count


def _detect_high_value(conn):
    """Single award > $750,000."""
    cur = conn.cursor()
    cur.execute(
        "SELECT DISTINCT company_id FROM awards WHERE amount > ?",
        (HIGH_VALUE_THRESHOLD,),
    )
    rows = cur.fetchall()
    count = 0
    for row in rows:
        cid = row["company_id"]
        if not _signal_exists(conn, cid, "high_value"):
            insert_signal(
                conn, cid, "high_value",
                date.today().isoformat(),
                f"Single award > ${HIGH_VALUE_THRESHOLD:,}",
                "signals.py",
            )
            count += 1
    return count


def _detect_recent_active(conn):
    """Company received an award in the last 90 days."""
    cutoff = (date.today() - timedelta(days=RECENT_DAYS)).isoformat()
    cur = conn.cursor()
    cur.execute(
        "SELECT DISTINCT company_id FROM awards WHERE date_awarded >= ?",
        (cutoff,),
    )
    rows = cur.fetchall()
    count = 0
    for row in rows:
        cid = row["company_id"]
        if not _signal_exists(conn, cid, "recent_active"):
            insert_signal(
                conn, cid, "recent_active",
                date.today().isoformat(),
                f"Award within last {RECENT_DAYS} days",
                "signals.py",
            )
            count += 1
    return count


def detect_signals(conn):
    """Run all signal rules. Returns {rule_name: new_signal_count}."""
    summary = {
        "multi_award":    _detect_multi_award(conn),
        "phase_upgrade":  _detect_phase_upgrade(conn),
        "high_value":     _detect_high_value(conn),
        "recent_active":  _detect_recent_active(conn),
    }
    total = sum(summary.values())
    print(f"Signal detection complete: {total} new signals ({summary})")
    return summary


def get_top_companies(conn, limit=20, domain=None):
    """
    Return companies ranked by signal_count DESC, most_recent_award DESC.
    Optionally filter by tech_domain.
    """
    cur = conn.cursor()

    domain_filter = ""
    params = []
    if domain:
        domain_filter = "AND (a.tech_domain = ? OR c.domain_tag = ?)"
        params.extend([domain, domain])

    query = f"""
        SELECT
            c.company_id,
            c.name,
            c.state,
            c.domain_tag,
            c.first_seen,
            COUNT(DISTINCT a.award_id)            AS award_count,
            COALESCE(SUM(a.amount), 0)            AS total_amount,
            MAX(a.date_awarded)                   AS most_recent_award,
            COUNT(DISTINCT s.signal_id)           AS signal_count,
            MAX(a.summary)                        AS summary
        FROM companies c
        LEFT JOIN awards a ON a.company_id = c.company_id
        LEFT JOIN signals s ON s.company_id = c.company_id
        WHERE 1=1 {domain_filter}
        GROUP BY c.company_id
        ORDER BY signal_count DESC, most_recent_award DESC
        LIMIT ?
    """
    params.append(limit)
    cur.execute(query, params)
    return [dict(row) for row in cur.fetchall()]
