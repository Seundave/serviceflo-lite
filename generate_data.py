"""
generate_data.py
Makes FAKE data for a pretend HVAC company called "CoolBreeze HVAC".
Nothing here is real. Run it with:  python3 generate_data.py
"""
import random
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from faker import Faker

# Seeds make the "random" data the same every time you run the script.
random.seed(42)
Faker.seed(42)
fake = Faker("en_US")

OUT = Path("data")
OUT.mkdir(exist_ok=True)

NOW = datetime(2026, 12, 14, 12, 0)
START = NOW - timedelta(days=90)

SERVICES = {            # service type: (min price, max price)
    "AC repair": (150, 900),
    "AC install": (3500, 9000),
    "Heating repair": (150, 800),
    "Furnace install": (3000, 8000),
    "Maintenance": (89, 249),
}
AGENTS = ["Amy", "Ben", "Carla", "Dan"]
SOURCES = ["Google Ads", "Website", "Referral", "Facebook", "Phone call"]


def random_time():
    """A random moment in the last 90 days, during work hours."""
    day = START + timedelta(days=random.randint(0, 89))
    return day.replace(hour=random.randint(8, 18), minute=random.randint(0, 59), second=0)


def phone_digits():
    return "555" + "".join(str(random.randint(0, 9)) for _ in range(7))


def format_phone(digits, style):
    """Same phone number, written in different ways (real systems are messy)."""
    if style == 0:
        return digits
    if style == 1:
        return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"
    if style == 2:
        return f"+1 {digits[:3]}-{digits[3:6]}-{digits[6:]}"
    return f"{digits[:3]}.{digits[3:6]}.{digits[6:]}"


# ---------- 1. People: the SAME customers appear in two systems ----------
people = []
for i in range(200):
    people.append({
        "name": fake.name(),
        "email": fake.email(),
        "phone": phone_digits(),
        "city": fake.city(),
    })

# CRM system: ids look like C-0001, phone style varies
crm = pd.DataFrame([{
    "crm_customer_id": f"C-{i+1:04d}",
    "full_name": p["name"],
    "email": p["email"].upper() if random.random() < 0.2 else p["email"],
    "phone": format_phone(p["phone"], random.randint(0, 3)),
    "city": p["city"],
} for i, p in enumerate(people)])

# Field-service system: ids are plain numbers, name is split, phone style differs
fs = pd.DataFrame([{
    "fs_customer_id": 1000 + i,
    "first_name": p["name"].split()[0],
    "last_name": " ".join(p["name"].split()[1:]),
    "email": p["email"].lower(),
    "phone": format_phone(p["phone"], random.randint(0, 3)),
} for i, p in enumerate(people)])

# ---------- 2. Calls with transcripts ----------
def make_transcript(agent, person, service, quality):
    """quality: 'good', 'ok' or 'poor'. Returns (text, traits)."""
    lines = []
    greeted = quality != "poor" or random.random() < 0.3
    asked_problem = quality in ("good", "ok")
    asked_booking = quality == "good" or (quality == "ok" and random.random() < 0.4)
    got_address = asked_booking and random.random() < 0.9

    if greeted:
        lines.append(f"Agent ({agent}): Thank you for calling CoolBreeze HVAC, this is {agent}. How can I help?")
    else:
        lines.append(f"Agent ({agent}): Yeah, hello?")
    lines.append(f"Customer: Hi, I need help with {service.lower()}.")
    if asked_problem:
        lines.append(f"Agent ({agent}): Sorry to hear that. Can you tell me what is happening and how long it has been going on?")
        lines.append("Customer: It started a few days ago and it is getting worse.")
    else:
        lines.append(f"Agent ({agent}): We are busy right now. Call back later.")
    if asked_booking:
        lines.append(f"Agent ({agent}): I can send a technician tomorrow morning. Should I book that for you?")
        lines.append("Customer: Yes please.")
        if got_address:
            lines.append(f"Agent ({agent}): Great. What is the service address?")
            lines.append(f"Customer: {fake.street_address()}.")
    traits = {
        "greeted": greeted,
        "asked_about_problem": asked_problem,
        "asked_for_booking": asked_booking,
        "confirmed_address": got_address,
    }
    return "\n".join(lines), traits


calls, truth, jobs, invoices = [], [], [], []
job_counter = 5000
for i in range(150):
    person_idx = random.randrange(len(people))
    p = people[person_idx]
    agent = random.choice(AGENTS)
    service = random.choice(list(SERVICES))
    quality = random.choices(["good", "ok", "poor"], weights=[40, 35, 25])[0]
    text, traits = make_transcript(agent, p, service, quality)
    started = random_time()
    call_id = f"CALL-{i+1:05d}"

    calls.append({
        "call_id": call_id,
        "started_at": started.isoformat(),
        "duration_sec": random.randint(60, 600),
        "caller_phone": format_phone(p["phone"], random.randint(0, 3)),
        "agent_name": agent,
        "transcript": text,
    })
    truth.append({"call_id": call_id, **traits})

    # A booked call becomes a job in the field-service system.
    if traits["asked_for_booking"] and random.random() < 0.9:
        job_counter += 1
        status = random.choices(["completed", "cancelled", "scheduled"], weights=[70, 15, 15])[0]
        low, high = SERVICES[service]
        price = round(random.uniform(low, high), 2)
        cost = round(price * random.uniform(0.4, 0.8), 2)   # parts + labor
        jobs.append({
            "job_id": f"J-{job_counter}",
            "fs_customer_id": 1000 + person_idx,
            "booked_from_call_id": call_id,
            "service_type": service,
            "status": status,
            "scheduled_for": (started + timedelta(days=random.randint(1, 5))).date().isoformat(),
            "quoted_price": price,
            "job_cost": cost if status == "completed" else None,
        })
        if status == "completed":
            paid = random.random() < 0.8
            invoices.append({
                "invoice_id": f"INV-{job_counter}",
                "job_id": f"J-{job_counter}",
                "amount": price,
                "status": "paid" if paid else "unpaid",
                "issued_on": (started + timedelta(days=6)).date().isoformat(),
            })

# ---------- 3. Leads (people who asked for service, with a source) ----------
leads = []
for i in range(120):
    p = random.choice(people)
    leads.append({
        "lead_id": f"L-{i+1:04d}",
        "created_at": random_time().isoformat(),
        "source": random.choice(SOURCES),
        "service_wanted": random.choice(list(SERVICES)),
        "contact_phone": format_phone(p["phone"], random.randint(0, 3)),
        "status": random.choices(["new", "contacted", "booked", "lost"], weights=[20, 30, 30, 20])[0],
    })

# ---------- 4. Save everything ----------
tables = {
    "crm_customers": crm, "fs_customers": fs, "calls": pd.DataFrame(calls),
    "leads": pd.DataFrame(leads), "jobs": pd.DataFrame(jobs),
    "invoices": pd.DataFrame(invoices),
    "call_truth": pd.DataFrame(truth),   # answer key. Do NOT open until Week 5.
}
for name, df in tables.items():
    df.to_csv(OUT / f"{name}.csv", index=False)
    print(f"{name:15s} {len(df):4d} rows")
print("Done. Files are in the data/ folder.")
