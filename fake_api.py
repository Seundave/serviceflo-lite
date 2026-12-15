"""
fake_api.py
A pretend "field service software" API. It serves your fake CSV data,
but it behaves like a real, annoying API:
  - needs an API key
  - gives data in pages
  - blocks you if you ask too fast (429 + Retry-After)
  - fails randomly (500 / 503)
Run it with:  uvicorn fake_api:app --port 8000
"""
import os
import random
import time
from collections import deque
from pathlib import Path

import pandas as pd
from dotenv import load_dotenv
from fastapi import FastAPI, Header
from fastapi.responses import JSONResponse

load_dotenv()
API_KEY = os.getenv("API_KEY", "demo-key")
FAIL_RATE = float(os.getenv("FAIL_RATE", "0.15"))          # 15% random failures
MAX_PER_SECOND = int(os.getenv("MAX_PER_SECOND", "8"))     # rate limit

# The call_truth file (the answer key) is NOT served on purpose.
FILES = ["fs_customers", "crm_customers", "calls", "leads", "jobs", "invoices"]
TABLES = {}
for name in FILES:
    df = pd.read_csv(Path("data") / f"{name}.csv")
    df = df.astype(object).where(df.notna(), None)   # empty cells -> null
    TABLES[name.replace("_", "-")] = df.to_dict(orient="records")

app = FastAPI()
recent_requests = deque()


@app.get("/{resource}")
def list_resource(resource: str, page: int = 1, page_size: int = 25,
                  x_api_key: str = Header(default=None)):
    # 1. Who are you?
    if x_api_key != API_KEY:
        return JSONResponse(status_code=401, content={"error": "bad api key"})
    if resource not in TABLES:
        return JSONResponse(status_code=404, content={"error": "unknown resource"})

    # 2. Are you asking too fast?
    now = time.time()
    while recent_requests and now - recent_requests[0] > 1:
        recent_requests.popleft()
    if len(recent_requests) >= MAX_PER_SECOND:
        return JSONResponse(status_code=429, content={"error": "slow down"},
                            headers={"Retry-After": "1"})
    recent_requests.append(now)

    # 3. Random bad luck
    if random.random() < FAIL_RATE:
        code = random.choice([500, 503])
        return JSONResponse(status_code=code, content={"error": "server had a problem"})

    # 4. The real answer, one page at a time
    page_size = max(1, min(page_size, 100))
    rows = TABLES[resource]
    start = (page - 1) * page_size
    return {
        "data": rows[start:start + page_size],
        "page": page,
        "total_rows": len(rows),
        "total_pages": (len(rows) + page_size - 1) // page_size,
    }
