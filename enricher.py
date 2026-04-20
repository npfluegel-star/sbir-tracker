import json
import logging
import os

from dotenv import load_dotenv
import anthropic

from config import BATCH_SIZE, DOMAINS
from db import get_unenriched_awards, update_award_enrichment

load_dotenv()

logger = logging.getLogger(__name__)

VALID_DOMAINS = set(DOMAINS.keys()) | {"other"}
VALID_STAGES = {"basic_research", "prototype", "clinical_stage", "commercial_ready"}

MODEL = "claude-haiku-4-5-20251001"


def build_enrichment_prompt(awards_batch):
    """
    Build (system_prompt, user_prompt) for a batch of awards.
    awards_batch: list of dicts with at least 'award_id' and 'abstract'.
    """
    system_prompt = (
        "You are a technology analyst. "
        "Respond ONLY with a valid JSON array — no markdown, no explanation, no preamble. "
        "Each element must be a JSON object with exactly these keys: "
        "award_id, tech_domain, core_tech, dev_stage, summary, key_terms."
    )

    domain_list = ", ".join(DOMAINS.keys())
    items = []
    for a in awards_batch:
        items.append(f'- award_id: {a["award_id"]}\n  abstract: {a.get("abstract","")[:800]}')

    awards_text = "\n".join(items)

    user_prompt = (
        f"Analyze the following SBIR/STTR award abstracts and return a JSON array.\n\n"
        f"Awards:\n{awards_text}\n\n"
        f"For each award return:\n"
        f"  award_id    : (string) the exact award_id provided\n"
        f"  tech_domain : (string) one of: {domain_list}, other\n"
        f"  core_tech   : (string) 10-15 word description of the core technology\n"
        f"  dev_stage   : (string) one of: basic_research, prototype, clinical_stage, commercial_ready\n"
        f"  summary     : (string) exactly 2 sentences summarizing the work\n"
        f"  key_terms   : (array) 3-5 short keyword strings\n\n"
        f"Output ONLY the JSON array."
    )

    return system_prompt, user_prompt


def enrich_batch(awards_batch):
    """
    Call Claude synchronously on a batch of awards.
    Returns list of enrichment dicts, each keyed by award_id.
    Missing or malformed entries are skipped with a log warning.
    """
    if not awards_batch:
        return []

    client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
    system_prompt, user_prompt = build_enrichment_prompt(awards_batch)

    try:
        message = client.messages.create(
            model=MODEL,
            max_tokens=2048,
            system=system_prompt,
            messages=[{"role": "user", "content": user_prompt}],
        )
        raw_text = message.content[0].text.strip()
    except Exception as exc:
        logger.error("Claude API call failed: %s", exc)
        return []

    # Strip accidental markdown fences
    if raw_text.startswith("```"):
        lines = raw_text.splitlines()
        raw_text = "\n".join(
            line for line in lines if not line.startswith("```")
        ).strip()

    try:
        parsed = json.loads(raw_text)
    except json.JSONDecodeError as exc:
        logger.warning("JSON parse error: %s\nRaw response: %.300s", exc, raw_text)
        return []

    results = []
    for item in parsed:
        award_id = item.get("award_id")
        if not award_id:
            logger.warning("Enrichment item missing award_id, skipping")
            continue

        # Coerce key_terms to JSON string for storage
        key_terms = item.get("key_terms", [])
        if isinstance(key_terms, list):
            key_terms = json.dumps(key_terms)

        results.append({
            "award_id":   award_id,
            "tech_domain": item.get("tech_domain", "other"),
            "core_tech":  item.get("core_tech", ""),
            "dev_stage":  item.get("dev_stage", ""),
            "summary":    item.get("summary", ""),
            "key_terms":  key_terms,
        })

    return results


def run_enrichment(conn):
    """
    Fetch unenriched awards in BATCH_SIZE chunks, enrich, and persist.
    """
    total_enriched = 0

    while True:
        batch = get_unenriched_awards(conn, limit=BATCH_SIZE)
        if not batch:
            break

        awards_input = [
            {"award_id": a["award_id"], "abstract": a.get("abstract", "")}
            for a in batch
        ]

        results = enrich_batch(awards_input)
        for enrichment in results:
            update_award_enrichment(conn, enrichment["award_id"], enrichment)
            total_enriched += 1

        print(f"  Enriched {total_enriched} awards so far…")

        if len(batch) < BATCH_SIZE:
            break

    print(f"Enrichment complete: {total_enriched} awards processed.")
    return total_enriched
