#!/usr/bin/env python3
"""Six weeks of a petroleum exporter's loading desk, made through the API by its staff.

Run by /opt/ops/bin/app-deploy after a fresh database and before the
snapshot the hourly reset restores:

    python3 demo/activity.py http://127.0.0.1:<port>

The schema seeds only the chart, the currencies and the cash boxes. The
owner sets up the rest - depots (some owed an opening balance), the price
list, customers (some with an opening balance), tanker owners, drivers,
tankers and their papers. Then, day by day: the accountant enters the
morning's rates, the depot clerk issues loading orders and puts tankers on
them, moves each trip from loaded to unloaded as the tankers report, and
closes the orders that are done; the accountant takes customers' money in
dollars, afghanis and rials, pays tanker owners, drivers and depots, books
the tankers' running costs and the office's, and gives and collects a few
loans. Every write goes through the API as the right person, so the
ledgers, the cash book and the journal move exactly as in real use.

Documents carry their own dates, so the ledgers and the cash book land on
the day they happened. The journal is stamped with the day of the post, so
the last step moves each journal entry to its document's date.

Deterministic: a fixed seed, so a rerun on a fresh database makes the same
business.
"""
import datetime as dt
import json
import os
import random
import subprocess
import sys
import urllib.error
import urllib.request

import yaml

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:4103").rstrip("/") + "/api"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
rng = random.Random(20260926)
today = dt.date.today()
DAYS = 45

sessions = {}
current = {"who": "admin"}
seeded = {r["username"]: r["password"] for r in yaml.safe_load(open(os.path.join(ROOT, "app.yaml")))["auth"]["seed"]}


def as_(who):
    """Act as `who` from here on, signing in the first time."""
    current["who"] = who
    if who not in sessions:
        sessions[who] = {}
        call("POST", "/auth/login", {"username": who, "password": seeded[who]})


def call(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    session = sessions.setdefault(current["who"], {})
    if session:
        headers["Cookie"] = "; ".join(f"{k}={v}" for k, v in session.items())
    req = urllib.request.Request(BASE + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            for c in r.headers.get_all("Set-Cookie") or []:
                k, v = c.split(";", 1)[0].split("=", 1)
                session[k.strip()] = v
            raw = r.read()
            return json.loads(raw) if raw else None
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{current['who']}: {method} {path} -> {e.code}: {e.read().decode()[:400]}\n{json.dumps(body)[:600]}")


def rows(path):
    return call("GET", f"{path}{'&' if '?' in path else '?'}per_page=500")["data"]


def get(path, rid):
    return call("GET", f"{path}/{rid}")


def create(path, body):
    return call("POST", path, body)


def move(path, rid, to, **values):
    return call("POST", f"{path}/{rid}/transition", {"to": to, "values": values})


def day(offset):
    return (today - dt.timedelta(days=offset)).isoformat()


def workday(offset):
    """Friday is the weekend: the desk is closed."""
    return (today - dt.timedelta(days=offset)).weekday() != 4


# ---- setup: the owner --------------------------------------------------------------
as_("admin")
cur = {c["code"]: c["id"] for c in rows("/currency_rates")}
USD, AFN, IRR = cur["USD"], cur["AFN"], cur["IRR"]
box = {b["name"]: b["id"] for b in rows("/cash_accounts")}
BOX_USD, BOX_AFN, BOX_IRR = box["Cash box (USD)"], box["Cash box (AFN)"], box["Cash box (IRR)"]
BANK, HAWALA = box["Bank account"], box["Hawala - Sarafi Herat"]

# (name, location, contact, phone, opening payable USD)
DEPOTS = [
    ("Hairatan Depot", "Hairatan, Balkh", "Eng. Rustam", "0799 110 201", 42000),
    ("Torghundi Depot", "Torghundi, Herat", "Mir Ahmad", "0799 110 202", 0),
    ("Islam Qala Depot", "Islam Qala, Herat", "Haji Sultan", "0799 110 203", 18500),
    ("Aqina Depot", "Aqina, Faryab", "Qais Rahimi", "0799 110 204", 0),
]
depots = {n: create("/depots", {"name": n, "location": loc, "contact_person": cp, "phone": ph, "opening_balance": ob})["id"]
          for n, loc, cp, ph, ob in DEPOTS}

# (name, unit, density, [(days ago, sale, cost)])
PRODUCTS = [
    ("Diesel D2", "ton", 0.84, [(DAYS, 705, 652), (24, 718, 664), (9, 712, 657)]),
    ("Petrol A-92", "ton", 0.74, [(DAYS, 752, 699), (24, 766, 711)]),
    ("LPG", "ton", 0.54, [(DAYS, 535, 486), (16, 548, 497)]),
    ("Jet fuel A-1", "liter", 0.80, [(DAYS, 0.83, 0.77)]),
    ("Fuel oil (mazut)", "ton", 0.95, [(DAYS, 428, 392), (12, 419, 384)]),
]
products = {}
for name, unit, dens, prices in PRODUCTS:
    p = create("/products", {"name": name, "unit": unit, "density": dens})
    products[name] = {"id": p["id"], "unit": unit, "density": dens, "prices": prices}
price_changes = sorted((ago, name, sale, cost) for name, v in products.items() for ago, sale, cost in v["prices"])
price_changes.sort(key=lambda x: -x[0])

# (name, company, type, phone, credit limit, opening balance USD)
CUSTOMERS = [
    ("Haji Abdul Karim", "Karim Fuel Trading", "buyer", "0700 220 301", 250000, 38000),
    ("Mohammad Nabi Sultani", "Sultani Petroleum", "company", "0700 220 302", 400000, 0),
    ("Ahmad Shah Rahimi", None, "broker", "0700 220 303", 120000, 12500),
    ("Kabul Energy Co.", "Kabul Energy Co.", "company", "0700 220 304", 600000, 0),
    ("Haji Faizullah", "Faizullah & Sons", "buyer", "0700 220 305", 200000, -8000),
    ("Mazar Oil Distribution", "Mazar Oil Distribution", "company", "0700 220 306", 350000, 21000),
    ("Sayed Jawad Hashimi", None, "broker", "0700 220 307", 100000, 0),
    ("Kandahar Fuel Stations", "Kandahar Fuel Stations", "company", "0700 220 308", 300000, 0),
    ("Zabihullah Noori", "Noori Gas", "buyer", "0700 220 309", 50000, 9400),
    ("Herat Aviation Services", "Herat Aviation Services", "company", "0700 220 310", 250000, 0),
]
customers = []
for i, (name, company, kind, phone, limit, ob) in enumerate(CUSTOMERS):
    c = create("/customers", {"name": name, "company": company, "customer_type": kind, "phone": phone,
                              "address": ["Herat", "Kabul", "Mazar-i-Sharif", "Kandahar"][i % 4],
                              "tax_id": f"10{rng.randint(10000000, 99999999)}" if kind == "company" else None,
                              "credit_limit": limit, "opening_balance": ob})
    customers.append({"id": c["id"], "name": name})

OWNERS = [("Gul Agha Transport", "0788 330 401", 6400), ("Pamir Tanker Services", "0788 330 402", 0),
          ("Haji Mirwais Logistics", "0788 330 403", 2100), ("Bamyan Road Carriers", "0788 330 404", 0),
          ("Sharifi Brothers", "0788 330 405", 0)]
owners = [create("/tanker_owners", {"name": n, "phone": ph, "id_no": f"1400-0{rng.randint(100, 999)}-{rng.randint(10000, 99999)}",
                                    "opening_balance": ob})["id"] for n, ph, ob in OWNERS]

DRIVER_NAMES = ["Nabi Ahmadzai", "Rahmatullah", "Gul Mohammad", "Abdul Wahid", "Shir Agha", "Jawid Karimi",
                "Farid Noorzai", "Qadir Khan", "Hamidullah", "Mirza Hussain", "Zalmai", "Najib Rasuli",
                "Habib Rahman", "Sadiq Amiri"]
drivers = []
for i, n in enumerate(DRIVER_NAMES):
    expiry = day(-rng.randint(60, 700)) if i not in (3, 9) else day(-[18, 26][i == 9])
    d = create("/drivers", {"name": n, "phone": f"0797 44{i:02d} {rng.randint(100, 999)}",
                            "id_no": f"1399-0{rng.randint(100, 999)}-{rng.randint(10000, 99999)}",
                            "license_no": f"HRT-{rng.randint(10000, 99999)}", "license_expiry": expiry})
    drivers.append(d["id"])

# (plate, capacity L, own/hired, owner index, make, year)
TANKERS = [
    ("HRT-4412", 36000, "own", None, "Kamaz", 2016), ("HRT-5530", 38000, "own", None, "Mercedes Actros", 2018),
    ("BLK-2217", 36000, "own", None, "Kamaz", 2014),
    ("KBL-7781", 40000, "hired", 0, "Volvo FH", 2017), ("KBL-7790", 36000, "hired", 0, "Kamaz", 2015),
    ("HRT-3308", 38000, "hired", 1, "MAN TGS", 2019), ("HRT-3319", 36000, "hired", 1, "Kamaz", 2013),
    ("BLK-6604", 40000, "hired", 2, "Scania R", 2016), ("BLK-6625", 36000, "hired", 2, "Kamaz", 2012),
    ("KDR-1450", 38000, "hired", 3, "Mercedes Actros", 2015), ("FRB-0927", 36000, "hired", 3, "Kamaz", 2014),
    ("HRT-8801", 40000, "hired", 4, "Volvo FH", 2020), ("KBL-9912", 36000, "hired", 4, "Howo", 2018),
    ("MZR-2276", 38000, "hired", 1, "Howo", 2019),
]
tankers = []
for i, (plate, cap, own, oi, make, year) in enumerate(TANKERS):
    t = create("/tankers", {"plate_no": plate, "capacity": cap, "ownership": own,
                            "tanker_owner_id": owners[oi] if oi is not None else None, "driver_id": drivers[i],
                            "freight_rate": 0 if own == "own" else 28, "make": make, "model_year": year})
    tankers.append({"id": t["id"], "plate": plate, "cap": cap, "own": own == "own", "driver": drivers[i], "free": DAYS + 1})

as_("depot")
for i, t in enumerate(tankers):
    for kind, lo, hi in (("registration", 90, 700), ("insurance", 40, 360), ("route_permit", 30, 200), ("fitness", 60, 400)):
        days_left = rng.randint(lo, hi)
        if (i, kind) in ((2, "insurance"), (7, "route_permit"), (11, "fitness")):
            days_left = rng.randint(6, 25)
        if (i, kind) == (9, "route_permit"):
            days_left = -4
        create("/tanker_documents", {"tanker_id": t["id"], "doc_type": kind,
                                     "doc_no": f"{kind[:3].upper()}-{rng.randint(100000, 999999)}",
                                     "issued_on": day(-days_left + 365), "expiry_date": day(-days_left)})

# ---- day by day ---------------------------------------------------------------------
# destination -> (days on the road, freight USD per ton), and where it is loaded from
ROUTES = {
    "Kabul": (3, 42, ["Hairatan Depot", "Aqina Depot", "Islam Qala Depot"]),
    "Mazar-i-Sharif": (1, 16, ["Hairatan Depot", "Aqina Depot"]),
    "Kunduz": (2, 24, ["Hairatan Depot"]),
    "Herat": (1, 14, ["Islam Qala Depot", "Torghundi Depot"]),
    "Kandahar": (4, 46, ["Islam Qala Depot", "Torghundi Depot"]),
    "Jalalabad": (4, 52, ["Hairatan Depot"]),
    "Ghazni": (3, 40, ["Hairatan Depot", "Islam Qala Depot"]),
}
# the customer's usual product and destinations
HABITS = [
    ("Diesel D2", ["Herat", "Kandahar"]), ("Diesel D2", ["Kabul", "Ghazni"]), ("Petrol A-92", ["Kabul", "Mazar-i-Sharif"]),
    ("Diesel D2", ["Kabul", "Jalalabad"]), ("LPG", ["Herat"]), ("Petrol A-92", ["Mazar-i-Sharif", "Kunduz"]),
    ("Fuel oil (mazut)", ["Kabul"]), ("Diesel D2", ["Kandahar"]), ("LPG", ["Mazar-i-Sharif", "Kabul"]),
    ("Jet fuel A-1", ["Herat"]),
]

afn_rate, irr_rate = 70.5, 1050000
orders = []          # open orders: {id, qty, planned, product, dest, trips:[...]}
trips = []           # {id, tanker, order, stage, next, dest, qty, loaded}
billed = {c["id"]: 0.0 for c in customers}
stats = {"orders": 0, "trips": 0, "payments": 0, "expenses": 0}
cancelled_trip_done = cancelled_order_done = cancelled_payment_done = False
AFN_CUSTOMERS = {customers[0]["id"], customers[4]["id"], customers[8]["id"]}


def unit_qty(product, tanker):
    p = products[product]
    if p["unit"] == "liter":
        return round(tanker["cap"] * 0.98 / 100) * 100
    return round(tanker["cap"] * p["density"] / 1000 * rng.uniform(0.96, 0.99), 1)


def free_tankers(ago):
    return [t for t in tankers if t["free"] >= ago]


def put_tankers(order, ago, want):
    """Put free tankers on the order as new lines, through the document's PUT."""
    free = free_tankers(ago)
    rng.shuffle(free)
    new_lines = []
    for t in free[:want]:
        if order["planned"] >= order["qty"] - 0.5:
            break
        qty = min(unit_qty(order["product"], t), round(order["qty"] - order["planned"], 1))
        if qty < unit_qty(order["product"], t) * 0.25:
            break   # a few tons short is closed short, not a tanker sent for it
        per_ton = ROUTES[order["dest"]][1]
        rate = 0 if t["own"] else (round(per_ton * 0.00084, 3) if products[order["product"]]["unit"] == "liter" else per_ton)
        new_lines.append({"tanker_id": t["id"], "planned_qty": qty, "freight_rate": rate,
                          "driver_allowance": 60 + 20 * ROUTES[order["dest"]][0], "_t": t})
        order["planned"] += qty
        t["free"] = -999  # busy until unloaded
    if not new_lines:
        return
    doc = get("/loading_orders", order["id"])
    body = {k: doc[k] for k in ("customer_id", "product_id", "quantity", "unit", "depot_id", "destination", "order_date",
                                "currency_id", "unit_price", "exchange_rate", "unit_cost", "valid_until", "customer_ref", "note")}
    body["trips"] = [{k: v for k, v in tr.items() if not k.endswith("_label")} for tr in doc["trips"]] + \
                    [{k: v for k, v in l.items() if k != "_t"} for l in new_lines]
    call("PUT", f"/loading_orders/{order['id']}", body)
    saved = get("/loading_orders", order["id"])["trips"]
    known = {tr["id"] for tr in trips}
    fresh = [tr for tr in saved if tr["id"] not in known]
    for tr, l in zip(fresh, new_lines):
        trips.append({"id": tr["id"], "tanker": l["_t"], "order": order, "stage": "issued", "next": ago,
                      "dest": order["dest"], "qty": l["planned_qty"]})
        order["trips"].append(tr["id"])
        stats["trips"] += 1


for ago in range(DAYS, -1, -1):
    d = day(ago)
    if not workday(ago):
        continue

    # -- morning: the accountant's rates and the owner's price changes
    as_("accounts")
    afn_rate = round(min(71.6, max(69.4, afn_rate + rng.uniform(-0.35, 0.35))), 2)
    irr_rate = round(min(1085000, max(1015000, irr_rate + rng.uniform(-6000, 6000))), -2)
    create("/rate_history", {"rate_date": d, "currency_id": AFN, "per_usd": afn_rate})
    create("/rate_history", {"rate_date": d, "currency_id": IRR, "per_usd": irr_rate})
    for ago_p, name, sale, cost in price_changes:
        if ago_p == ago or (ago_p == DAYS and ago == DAYS):
            create("/prices", {"product_id": products[name]["id"], "effective_date": d, "sale_price": sale, "cost_price": cost,
                               "note": "Depot price changed" if ago_p != DAYS else "Opening price list"})

    # -- the depot clerk: trips move along the road
    as_("depot")
    for tr in trips:
        # `next` is the day (as days ago) from which the next step may happen.
        if ago > tr["next"] or tr["stage"] in ("closed", "cancelled"):
            continue
        tid = tr["id"]
        if tr["stage"] == "issued":
            if ago == 0 and rng.random() < 0.5:
                continue    # still at the depot gate this morning
            if not cancelled_trip_done and ago < 30 and rng.random() < 0.08:
                move("/trips", tid, "cancelled")
                tr["stage"] = "cancelled"
                tr["order"]["planned"] -= tr["qty"]
                tr["tanker"]["free"] = ago
                cancelled_trip_done = True
                continue
            loaded = round(tr["qty"] * rng.uniform(0.995, 1.004), 1 if products[tr["order"]["product"]]["unit"] != "liter" else -1)
            move("/trips", tid, "loaded", load_date=d, loaded_qty=loaded, seal_no=f"S-{rng.randint(100000, 999999)}")
            tr.update(stage="loaded", loaded=loaded, next=ago - rng.choice([1, 1, 2]))
            tr["order"]["loaded"] = tr["order"].get("loaded", 0) + loaded
            if tr["tanker"]["own"] and rng.random() < 0.8:
                as_("accounts")
                create("/expenses", {"expense_date": d, "category": "fuel", "tanker_id": tr["tanker"]["id"],
                                     "driver_id": tr["tanker"]["driver"], "currency_id": AFN, "cash_account_id": BOX_AFN,
                                     "amount": rng.choice([9000, 11500, 14000, 17500]), "description": f"Diesel for the road to {tr['dest']}"})
                stats["expenses"] += 1
                as_("depot")
            if rng.random() < 0.35:
                as_("accounts")
                create("/expenses", {"expense_date": d, "category": "driver_advance", "tanker_id": tr["tanker"]["id"],
                                     "driver_id": tr["tanker"]["driver"], "currency_id": USD, "cash_account_id": BOX_USD,
                                     "amount": rng.choice([30, 40, 50, 60]), "description": "Road money"})
                stats["expenses"] += 1
                as_("depot")
        elif tr["stage"] == "loaded":
            move("/trips", tid, "in_transit", departed_on=d)
            tr.update(stage="in_transit", next=ago - ROUTES[tr["dest"]][0])
            if rng.random() < 0.4:
                as_("accounts")
                create("/expenses", {"expense_date": d, "category": "tolls", "tanker_id": tr["tanker"]["id"],
                                     "currency_id": AFN, "cash_account_id": BOX_AFN,
                                     "amount": rng.choice([2500, 3500, 4200]), "description": f"Road toll and checkpost fees, {tr['dest']}"})
                stats["expenses"] += 1
                as_("depot")
        elif tr["stage"] == "in_transit":
            loss = rng.choice([0.0005, 0.001, 0.002, 0.003, 0.004, 0.0045, 0.006]) if rng.random() < 0.9 else rng.choice([0.011, 0.014, -0.001])
            unit = products[tr["order"]["product"]]["unit"]
            delivered = round(tr["loaded"] * (1 - loss), 1 if unit != "liter" else -1)
            move("/trips", tid, "unloaded", unload_date=d, delivered_qty=delivered)
            tr.update(stage="unloaded", next=ago - rng.choice([1, 2, 3]))
            tr["tanker"]["free"] = ago - 1
        elif tr["stage"] == "unloaded":
            move("/trips", tid, "closed")
            tr["stage"] = "closed"

    # -- orders that are fully loaded and whose trips are all unloaded are closed
    for o in list(orders):
        mine = [t for t in trips if t["order"] is o]
        done = all(t["stage"] in ("unloaded", "closed", "cancelled") for t in mine)
        if mine and done and o["planned"] >= o["qty"] - unit_qty(o["product"], tankers[0]) * 0.25 and ago > 1:
            move("/loading_orders", o["id"], "closed")
            orders.remove(o)

    # -- new orders
    for _ in range(rng.choice([0, 0, 1, 1, 2]) if ago > 0 else 1):
        ci = rng.randrange(len(customers))
        product, dests = HABITS[ci]
        dest = rng.choice(dests)
        depot = rng.choice([dp for dp in ROUTES[dest][2]])
        unit = products[product]["unit"]
        if unit == "liter":
            qty = rng.choice([70000, 105000, 140000])
        else:
            qty = rng.choice([30, 60, 60, 90, 120, 150])
        afn = customers[ci]["id"] in AFN_CUSTOMERS and rng.random() < 0.5
        body = {"customer_id": customers[ci]["id"], "product_id": products[product]["id"], "quantity": qty, "unit": unit,
                "depot_id": depots[depot], "destination": dest, "order_date": d, "currency_id": AFN if afn else USD,
                "valid_until": day(ago - 20), "customer_ref": f"PO-{rng.randint(1000, 9999)}" if rng.random() < 0.5 else None,
                "trips": []}
        o = create("/loading_orders", body)
        order = {"id": o["id"], "qty": qty, "planned": 0, "product": product, "dest": dest, "trips": [], "customer": customers[ci]["id"]}
        orders.append(order)
        stats["orders"] += 1
        if not cancelled_order_done and ago < 20 and ago > 5:
            move("/loading_orders", o["id"], "cancelled")
            orders.remove(order)
            cancelled_order_done = True
            continue
    # -- free tankers go to the open orders, oldest first
    for o in orders:
        if o["planned"] < o["qty"] - 0.5 and free_tankers(ago):
            put_tankers(o, ago, rng.choice([1, 2, 2, 3]))

    # -- the accountant's money
    as_("accounts")
    if ago < DAYS - 3:
        for c in rng.sample(customers, rng.choice([1, 2, 2, 3])):
            bal = get("/customers", c["id"])["balance"]
            if bal < 3000:
                continue
            usd = round(bal * rng.uniform(0.25, 0.6), -2)
            how = rng.random()
            if c["id"] in AFN_CUSTOMERS and how < 0.5:
                pay = {"currency_id": AFN, "cash_account_id": BOX_AFN, "amount": round(usd * afn_rate, -3), "method": "cash"}
            elif how < 0.12:
                pay = {"currency_id": IRR, "cash_account_id": BOX_IRR, "amount": round(min(usd, 4000) * irr_rate, -5), "method": "cash"}
            elif how < 0.55:
                pay = {"currency_id": USD, "cash_account_id": BANK, "amount": usd, "method": "bank",
                       "reference": f"TT{rng.randint(100000, 999999)}"}
            elif how < 0.75:
                pay = {"currency_id": USD, "cash_account_id": HAWALA, "amount": usd, "method": "hawala",
                       "reference": f"HW-{rng.randint(1000, 9999)}"}
            else:
                pay = {"currency_id": USD, "cash_account_id": BOX_USD, "amount": usd, "method": "cash"}
            p = create("/payments", {"payment_date": d, "direction": "received", "party_kind": "customer",
                                     "customer_id": c["id"], **pay})
            stats["payments"] += 1
            if not cancelled_payment_done and ago < 25:
                # typed into the wrong box: cancelled and entered again
                move("/payments", p["id"], "cancelled")
                create("/payments", {"payment_date": d, "direction": "received", "party_kind": "customer",
                                     "customer_id": c["id"], **pay, "description": "Re-entered (first one in the wrong box)"})
                cancelled_payment_done = True
    weekday = (today - dt.timedelta(days=ago)).weekday()
    if weekday == 3 and ago < DAYS - 5:      # Thursday: carriers and depots are paid
        for oid in owners:
            bal = get("/tanker_owners", oid)["balance"]
            if bal > 500:
                create("/payments", {"payment_date": d, "direction": "paid", "party_kind": "tanker_owner", "tanker_owner_id": oid,
                                     "currency_id": USD, "cash_account_id": BOX_USD, "method": "cash",
                                     "amount": round(bal * rng.uniform(0.6, 0.9), -1), "description": "Weekly freight"})
                stats["payments"] += 1
        for name, did in depots.items():
            bal = get("/depots", did)["balance"]
            # paid from whichever dollar account holds the most, never below a float
            src, have = max(((b, get("/cash_accounts", b)["balance"]) for b in (BANK, HAWALA, BOX_USD)), key=lambda x: x[1])
            amount = round(min(bal * rng.uniform(0.7, 0.95), have - 25000), -2)
            if bal > 5000 and amount > 2000:
                method = {BANK: "bank", HAWALA: "hawala", BOX_USD: "cash"}[src]
                create("/payments", {"payment_date": d, "direction": "paid", "party_kind": "depot", "depot_id": did,
                                     "currency_id": USD, "cash_account_id": src, "method": method, "amount": amount,
                                     "reference": f"TT{rng.randint(100000, 999999)}" if method != "cash" else None})
                stats["payments"] += 1
    if weekday == 0 and ago < DAYS - 8:      # Monday: drivers' allowances
        for did in drivers:
            bal = get("/drivers", did)["balance"]
            if bal > 100:
                create("/payments", {"payment_date": d, "direction": "paid", "party_kind": "driver", "driver_id": did,
                                     "currency_id": AFN, "cash_account_id": BOX_AFN, "method": "cash",
                                     "amount": round(bal * afn_rate, -2), "description": "Trip allowances"})
                stats["payments"] += 1
    if (today - dt.timedelta(days=ago)).day in (1, 2):
        month = (today - dt.timedelta(days=ago)).strftime("%B")
        if (today - dt.timedelta(days=ago)).day == 1 or not workday(ago + 1):
            create("/expenses", {"expense_date": d, "category": "rent", "currency_id": AFN, "cash_account_id": BOX_AFN,
                                 "amount": 85000, "description": f"Office rent, {month}"})
            create("/expenses", {"expense_date": d, "category": "salaries", "currency_id": AFN, "cash_account_id": BOX_AFN,
                                 "amount": 310000, "description": f"Office salaries, {month}"})
            stats["expenses"] += 2
    if ago in (38, 17):
        t = rng.choice([t for t in tankers if t["own"]])
        create("/expenses", {"expense_date": d, "category": "repair", "tanker_id": t["id"], "currency_id": USD,
                             "cash_account_id": BOX_USD, "amount": rng.choice([640, 1150, 2300]),
                             "description": "Two tyres and brake work" if ago == 38 else "Pump seal and valve repair"})
        stats["expenses"] += 1

    # -- loans
    if ago == 40:
        ln = create("/loans", {"issue_date": d, "due_date": day(10), "party_kind": "driver", "driver_id": drivers[4],
                               "currency_id": AFN, "cash_account_id": BOX_AFN, "amount": 50000, "notes": "Family wedding"})
        loan_driver = ln["id"]
    if ago == 35:
        ln = create("/loans", {"issue_date": d, "due_date": day(-30), "party_kind": "tanker_owner", "tanker_owner_id": owners[2],
                               "currency_id": USD, "cash_account_id": BOX_USD, "amount": 5000, "notes": "Engine overhaul for BLK-6625"})
        loan_owner = ln["id"]
    if ago == 26:
        ln = create("/loans", {"issue_date": d, "due_date": day(4), "party_kind": "driver", "driver_id": drivers[10],
                               "currency_id": USD, "cash_account_id": BOX_USD, "amount": 800})
        loan_driver2 = ln["id"]
    if ago == 20:
        create("/loans", {"issue_date": d, "due_date": day(-25), "party_kind": "customer", "customer_id": customers[6]["id"],
                          "currency_id": USD, "cash_account_id": BANK, "amount": 10000, "notes": "Short-term, against next orders"})
    if ago == 28:
        create("/loan_repayments", {"loan_id": loan_driver, "repayment_date": d, "cash_account_id": BOX_AFN, "amount": 15000})
    if ago == 14:
        create("/loan_repayments", {"loan_id": loan_driver, "repayment_date": d, "cash_account_id": BOX_AFN, "amount": 10000})
        create("/loan_repayments", {"loan_id": loan_owner, "repayment_date": d, "cash_account_id": BOX_USD, "amount": 2000})
    if ago == 6:
        create("/loan_repayments", {"loan_id": loan_driver2, "repayment_date": d, "cash_account_id": BOX_USD, "amount": 300})

# ---- the journal onto the documents' own dates --------------------------------------
sql = ["BEGIN;"]
for src, col in (("payments", "payment_date"), ("expenses", "expense_date"), ("loans", "issue_date"),
                 ("loan_repayments", "repayment_date"), ("prices", "effective_date")):
    sql.append(f"UPDATE journal_entries e SET entry_date = d.{col} FROM {src} d "
               f"WHERE e.source_table = '{src}' AND e.source_id = d.id AND e.memo NOT LIKE 'Cancelled%';")
sql.append("UPDATE journal_entries e SET entry_date = t.load_date FROM trips t WHERE e.source_table = 'trips' "
           "AND e.source_id = t.id AND (e.memo LIKE '% loaded - %' OR e.memo LIKE '%cost of fuel loaded');")
sql.append("UPDATE journal_entries e SET entry_date = t.unload_date FROM trips t WHERE e.source_table = 'trips' "
           "AND e.source_id = t.id AND NOT (e.memo LIKE '% loaded - %' OR e.memo LIKE '%cost of fuel loaded');")
for src in ("customers", "depots", "tanker_owners"):
    sql.append(f"UPDATE journal_entries SET entry_date = '{day(DAYS)}' WHERE source_table = '{src}';")
for led in ("customer_ledger", "depot_ledger", "owner_ledger", "driver_ledger"):
    sql.append(f"UPDATE {led} SET entry_date = '{day(DAYS)}' WHERE doc_type = 'opening';")
sql.append(f"UPDATE journal_entries SET entry_date = '{day(DAYS)}' WHERE source_table IS NULL AND memo = 'Books opened';")
sql.append("COMMIT;")
env_file = os.path.join(ROOT, ".env")
url = next(l.split("=", 1)[1].strip() for l in open(env_file) if l.startswith("DATABASE_URL="))
subprocess.run(["psql", "-X", "-q", "-v", "ON_ERROR_STOP=1", "--dbname", url], input="\n".join(sql), text=True,
               check=True, stdout=subprocess.DEVNULL)

open_trips = sum(1 for t in trips if t["stage"] not in ("closed", "cancelled"))
print(f"demo activity: {stats['orders']} loading orders, {stats['trips']} trips ({open_trips} still open), "
      f"{stats['payments']} payments, {stats['expenses']} expenses over {DAYS} days")
