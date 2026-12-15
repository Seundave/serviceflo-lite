"""
connector.py
Copies data from the fake API into your local warehouse (DuckDB).
It survives rate limits and random failures, remembers its progress,
writes an audit log, and has a pause switch.
Run it with:  python3 connector.py
"""
import json
import logging
import os
import random
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import duckdb
import pandas as pd
import requests
from dotenv import load_dotenv

load_dotenv()
API_URL = os.getenv("API_URL", "http://127.0.0.1:8000")
API_KEY = os.getenv("API_KEY", "demo-key")
REQUEST_DELAY = float(os.getenv("REQUEST_DELAY", "0.05"))   # seconds between calls
BACKOFF_BASE = float(os.getenv("BACKOFF_BASE", "0.5"))
MAX_ATTEMPTS = 6
PAGE_SIZE = 25
RESOURCES = ["fs-customers", "crm-customers", "calls", "leads", "jobs", "invoices"]

STATE_FILE = Path("state/connector_state.json")
PAUSE_FILE = Path("PAUSE")        # create this file to stop the connector
DB_FILE = "warehouse.duckdb"

Path("logs").mkdir(exist_ok=True)
Path("state").mkdir(exist_ok=True)
# Logs only contain counts and names. Never keys, never customer data.
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    handlers=[logging.FileHandler("logs/connector.log"), logging.StreamHandler()],
)
log = logging.getLogger("connector")


def backoff_seconds(attempt):
    """Wait longer after each failure: 1s, 2s, 4s... plus a little random jitter."""
    return min(30, BACKOFF_BASE * 2 ** attempt) + random.uniform(0, BACKOFF_BASE)


def get_page(session, resource, page, stats):
    """Get one page. Retry on problems that can fix themselves."""
    for attempt in range(1, MAX_ATTEMPTS + 1):
        try:
            r = session.get(f"{API_URL}/{resource}",
                            params={"page": page, "page_size": PAGE_SIZE},
                            headers={"X-API-Key": API_KEY}, timeout=10)
        except (requests.ConnectionError, requests.Timeout):
            stats["network_errors"] += 1
            wait = backoff_seconds(attempt)
        else:
            if r.status_code == 200:
                return r.json()
            if r.status_code == 429:                       # rate limited
                stats["rate_limited"] += 1
                wait = float(r.headers.get("Retry-After", 1))
            elif r.status_code >= 500:                     # their server problem
                stats["server_errors"] += 1
                wait = backoff_seconds(attempt)
            else:                                          # 401, 404: retrying won't help
                raise RuntimeError(f"{resource}: HTTP {r.status_code}, not retryable")
        stats["retries"] += 1
        if attempt == MAX_ATTEMPTS:
            raise RuntimeError(f"{resource} page {page}: gave up after {MAX_ATTEMPTS} tries")
        time.sleep(wait)


def fetch_all(session, resource, stats):
    rows, page = [], 1
    while True:
        body = get_page(session, resource, page, stats)
        rows.extend(body["data"])
        if page >= body["total_pages"]:
            break
        page += 1
        time.sleep(REQUEST_DELAY)
    # Tie-out check: did we get every row the API said it has?
    if len(rows) != body["total_rows"]:
        raise RuntimeError(f"{resource}: got {len(rows)} rows, API says {body['total_rows']}")
    stats["pages"] = page
    return rows


def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"completed": []}


def save_state(state):
    STATE_FILE.write_text(json.dumps(state))


def main():
    if PAUSE_FILE.exists():
        log.warning("PAUSE file found. Connector will not run.")
        return

    run_id = uuid.uuid4().hex[:8]
    state = load_state()
    con = duckdb.connect(DB_FILE)
    con.execute("CREATE SCHEMA IF NOT EXISTS raw")
    con.execute("""CREATE TABLE IF NOT EXISTS raw.load_audit (
        run_id VARCHAR, resource VARCHAR, status VARCHAR, rows_loaded INTEGER,
        pages INTEGER, retries INTEGER, rate_limited INTEGER, server_errors INTEGER,
        network_errors INTEGER, started_at TIMESTAMP, finished_at TIMESTAMP)""")

    log.info("Run %s started. Already done from earlier run: %s", run_id, state["completed"])
    failed = False
    with requests.Session() as session:
        for resource in RESOURCES:
            if resource in state["completed"]:
                log.info("%s: skipped (done in an earlier run)", resource)
                continue
            if PAUSE_FILE.exists():
                log.warning("PAUSE file found mid-run. Stopping.")
                failed = True
                break
            stats = {"pages": 0, "retries": 0, "rate_limited": 0,
                     "server_errors": 0, "network_errors": 0}
            started = datetime.now(timezone.utc).replace(tzinfo=None)
            try:
                rows = fetch_all(session, resource, stats)
                df = pd.DataFrame(rows)
                table = "raw." + resource.replace("-", "_")
                con.register("incoming", df)
                con.execute(f"CREATE OR REPLACE TABLE {table} AS SELECT * FROM incoming")
                con.unregister("incoming")
                status, count = "ok", len(df)
                state["completed"].append(resource)
                save_state(state)
            except RuntimeError as e:
                log.error("%s FAILED: %s", resource, e)
                status, count, failed = "failed", 0, True
            finished = datetime.now(timezone.utc).replace(tzinfo=None)
            con.execute("INSERT INTO raw.load_audit VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        [run_id, resource, status, count, stats["pages"], stats["retries"],
                         stats["rate_limited"], stats["server_errors"],
                         stats["network_errors"], started, finished])
            log.info("%s: %s, %d rows, %d retries (%d rate limited)",
                     resource, status, count, stats["retries"], stats["rate_limited"])
    con.close()

    if failed:
        log.error("Run %s ended with problems. Run again to continue where it stopped.", run_id)
    else:
        STATE_FILE.unlink(missing_ok=True)
        log.info("Run %s finished. All resources loaded.", run_id)


if __name__ == "__main__":
    main()
