import sqlite3
import os
from datetime import date
from rapidfuzz import fuzz, process

from config import DB_PATH


def _conn(path=DB_PATH):
    """Return a connection with row_factory set."""
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def init_db(path=DB_PATH):
    """Create tables and ensure /data directory exists."""
    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    conn = _conn(path)
    cur = conn.cursor()
    cur.executescript("""
        CREATE TABLE IF NOT EXISTS companies (
            company_id      INTEGER PRIMARY KEY AUTOINCREMENT,
            name            TEXT NOT NULL,
            name_normalized TEXT NOT NULL,
            state           TEXT,
            website         TEXT,
            employee_est    INTEGER,
            first_seen      TEXT,
            last_updated    TEXT,
            domain_tag      TEXT
        );

        CREATE TABLE IF NOT EXISTS awards (
            award_id      TEXT PRIMARY KEY,
            company_id    INTEGER,
            agency        TEXT,
            program       TEXT,
            phase         TEXT,
            amount        REAL,
            fiscal_year   INTEGER,
            abstract      TEXT,
            date_awarded  TEXT,
            topic         TEXT,
            tech_domain   TEXT,
            core_tech     TEXT,
            dev_stage     TEXT,
            summary       TEXT,
            key_terms     TEXT,
            enriched      INTEGER DEFAULT 0,
            FOREIGN KEY (company_id) REFERENCES companies(company_id)
        );

        CREATE TABLE IF NOT EXISTS signals (
            signal_id   INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id  INTEGER,
            signal_type TEXT,
            signal_date TEXT,
            detail      TEXT,
            source      TEXT,
            FOREIGN KEY (company_id) REFERENCES companies(company_id)
        );

        CREATE TABLE IF NOT EXISTS runs (
            run_id          INTEGER PRIMARY KEY AUTOINCREMENT,
            run_date        TEXT,
            source          TEXT,
            records_fetched INTEGER,
            records_new     INTEGER,
            status          TEXT
        );
    """)
    conn.commit()
    return conn


def get_or_create_company(conn, name, state=None):
    """
    Fuzzy-match against existing companies (threshold 90).
    Returns company_id of matched or newly inserted company.
    """
    normalized = name.lower().strip()
    cur = conn.cursor()
    cur.execute("SELECT company_id, name_normalized FROM companies")
    rows = cur.fetchall()

    for row in rows:
        score = fuzz.token_set_ratio(normalized, row["name_normalized"])
        if score >= 90:
            return row["company_id"]

    today = date.today().isoformat()
    cur.execute(
        """INSERT INTO companies (name, name_normalized, state, first_seen, last_updated)
           VALUES (?, ?, ?, ?, ?)""",
        (name, normalized, state, today, today),
    )
    conn.commit()
    return cur.lastrowid


def insert_award(conn, award_dict):
    """
    Insert award if not already present.
    Returns (award_id, is_new: bool).
    """
    award_id = award_dict["award_id"]
    cur = conn.cursor()
    cur.execute("SELECT award_id FROM awards WHERE award_id = ?", (award_id,))
    if cur.fetchone():
        return award_id, False

    cur.execute(
        """INSERT INTO awards
               (award_id, company_id, agency, program, phase, amount,
                fiscal_year, abstract, date_awarded, topic)
           VALUES (:award_id, :company_id, :agency, :program, :phase, :amount,
                   :fiscal_year, :abstract, :date_awarded, :topic)""",
        {
            "award_id":    award_dict["award_id"],
            "company_id":  award_dict.get("company_id"),
            "agency":      award_dict.get("agency"),
            "program":     award_dict.get("program"),
            "phase":       award_dict.get("phase"),
            "amount":      award_dict.get("amount"),
            "fiscal_year": award_dict.get("fiscal_year"),
            "abstract":    award_dict.get("abstract"),
            "date_awarded": award_dict.get("date_awarded"),
            "topic":       award_dict.get("topic"),
        },
    )
    conn.commit()
    return award_id, True


def insert_signal(conn, company_id, signal_type, signal_date, detail, source):
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO signals (company_id, signal_type, signal_date, detail, source)
           VALUES (?, ?, ?, ?, ?)""",
        (company_id, signal_type, signal_date, detail, source),
    )
    conn.commit()
    return cur.lastrowid


def get_unenriched_awards(conn, limit=50):
    cur = conn.cursor()
    cur.execute(
        "SELECT * FROM awards WHERE enriched = 0 LIMIT ?", (limit,)
    )
    return [dict(row) for row in cur.fetchall()]


def update_award_enrichment(conn, award_id, enrichment_dict):
    cur = conn.cursor()
    cur.execute(
        """UPDATE awards SET
               tech_domain = :tech_domain,
               core_tech   = :core_tech,
               dev_stage   = :dev_stage,
               summary     = :summary,
               key_terms   = :key_terms,
               enriched    = 1
           WHERE award_id = :award_id""",
        {
            "tech_domain": enrichment_dict.get("tech_domain"),
            "core_tech":   enrichment_dict.get("core_tech"),
            "dev_stage":   enrichment_dict.get("dev_stage"),
            "summary":     enrichment_dict.get("summary"),
            "key_terms":   enrichment_dict.get("key_terms"),
            "award_id":    award_id,
        },
    )
    conn.commit()


def log_run(conn, source, fetched, new, status):
    today = date.today().isoformat()
    cur = conn.cursor()
    cur.execute(
        """INSERT INTO runs (run_date, source, records_fetched, records_new, status)
           VALUES (?, ?, ?, ?, ?)""",
        (today, source, fetched, new, status),
    )
    conn.commit()


def get_last_run_date(conn, source):
    """Returns ISO date string of last successful run for source, or None."""
    cur = conn.cursor()
    cur.execute(
        """SELECT run_date FROM runs
           WHERE source = ? AND status = 'ok'
           ORDER BY run_id DESC LIMIT 1""",
        (source,),
    )
    row = cur.fetchone()
    return row["run_date"] if row else None
