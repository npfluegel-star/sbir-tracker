DOMAINS = {
    "healthcare_it": [
        "telehealth", "EHR", "clinical decision", "health IT",
        "digital health", "remote monitoring", "medical informatics"
    ],
    "meddevice": [
        "medical device", "surgical robot", "implant", "diagnostic",
        "wearable", "biosensor", "imaging"
    ],
    "industrial_auto": [
        "robotics", "automation", "manufacturing", "industrial IoT",
        "process control", "autonomous systems", "machine vision"
    ],
    "energy": [
        "battery", "energy storage", "grid", "solar", "fuel cell",
        "power electronics", "renewable"
    ],
    "defense_tech": [
        "autonomous vehicle", "unmanned", "sensor fusion",
        "communications", "cybersecurity", "surveillance"
    ],
}

AGENCIES = ["HHS", "NSF", "DOD", "DOE", "NASA"]

USASPENDING_API_BASE = "https://api.usaspending.gov/api/v2"
NIH_API_BASE = "https://api.reporter.nih.gov/v2"

DB_PATH = "data/tracker.db"
LOG_PATH = "logs/runs.log"

BATCH_SIZE = 10
REQUEST_DELAY = 0.5   # seconds between API calls
LOOKBACK_YEARS = 2    # for first run
