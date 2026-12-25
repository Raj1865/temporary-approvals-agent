"""Company systems: billing, access, payroll and services.

The demo uses CSV files. Changes and look-ups go through the MCP server.
"""
import csv
import re
from datetime import date

from pydantic import BaseModel

from . import database, settings
from .company import money

SYSTEM_FOR_KIND = {
    "customer discount": "billing",
    "system access": "access",
    "extra pay": "payroll",
    "free service": "services",
}


class Record(BaseModel):
    id: str
    system: str
    title: str                  # e.g. "Corvane Retail: 10% discount"
    given_to: str               # receiver
    running: str                # current effect as text
    started_on: date
    ends_on: date | None        # None if no end date is set
    per_month: float = 0        # cost per month
    charge_day: int = 1         # billing or pay day
    people: list[str] = []      # affected staff
    tell: list[str] = []        # people to inform
    risks: list[str] = []       # risks of an open login

    def is_running(self, on):
        return self.ends_on is None or self.ends_on >= on

    def state(self, on):
        """Return the status on a given day as text."""
        if not self.is_running(on):
            return f"It ended on {day(self.ends_on)}."
        return self.running + (f" It is set to end on {day(self.ends_on)}." if self.ends_on else "")


def _date(text):
    return date.fromisoformat(text) if text else None


def day(value):
    """Format a date, e.g. 12 March 2026."""
    return f"{value.day} {value:%B %Y}"


def _read(system):
    path = settings.here().data / "systems" / f"{system}.csv"
    if not path.exists():           # optional table
        return []
    with open(path, encoding="utf-8", newline="") as file:
        return list(csv.DictReader(file))


def _billing(row):
    saving = float(row["price_per_month"]) * float(row["discount_percent"]) / 100
    return {"title": f"{row['customer']}: {row['discount_percent']}% discount", "given_to": row["customer"],
            "tell": [row["customer"]],
            "running": f"Billing still takes {row['discount_percent']}% off the monthly bill of {money(float(row['price_per_month']))}.",
            "per_month": saving, "charge_day": int(row["charge_day"])}


def _access(row):
    risks = []
    if row["level"] in ("admin", "full"):
        risks.append(f"It gives full control of the {row['system']}.")
    if row["outside_firm"]:
        risks.append(f"It belongs to someone outside the company ({row['outside_firm']}).")
    if "shared" in row["person"]:
        risks.append("It is shared, so nobody can tell who used it.")
    # Shared accounts have no single owner.
    tell = [] if "shared account" in row["person"] else [row["person"].split(" (")[0]]
    used = f" It was last used on {day(_date(row['last_used_on']))}." if row["last_used_on"] else ""
    return {"title": f"{row['person']}: {row['level']} access to the {row['system']}", "given_to": row["person"],
            "tell": tell, "running": f"The login still works.{used}", "risks": risks}


def _payroll(row):
    people = [name.strip() for name in row["people"].split(";")]
    each = float(row["amount_each_per_month"])
    alone = len(people) == 1
    return {"title": f"{row['payment']}: {money(each)} a month for {people[0] if alone else f'{len(people)} people'}",
            "given_to": row["payment"],
            "running": f"Payroll still pays {money(each)} a month to {people[0] if alone else f'each of {len(people)} people'}.",
            "per_month": each * len(people), "charge_day": int(row["charge_day"]), "people": people, "tell": people}


def _services(row):
    worth = float(row["worth_per_month"])
    return {"title": f"{row['customer']}: {row['service']}", "given_to": row["customer"], "tell": [row["customer"]],
            "running": f"{row['customer']} still gets it. It is worth {money(worth)} a month.",
            "per_month": worth, "charge_day": int(row["charge_day"])}


DESCRIBE = {"billing": _billing, "access": _access, "payroll": _payroll, "services": _services}


def all_records():
    """Return all records, including end dates set in the app."""
    changes = {row["record_id"]: row["ends_on"] for row in database.rows("SELECT * FROM system_changes")}
    return {
        row["record_id"]: Record(id=row["record_id"], system=system, started_on=_date(row["started_on"]),
                                 ends_on=_date(changes.get(row["record_id"], row["ends_on"])), **describe(row))
        for system, describe in DESCRIBE.items() for row in _read(system)
    }


def words(text):
    """Split a name into lower-case words, e.g. {sam, doyle, bridgewick}."""
    ignore = {"the", "and", "for", "from", "team", "our", "all", "everyone", "with", "their"}
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) > 2 and w not in ignore}


def look_up(system, name):
    """Return the records that best match a name."""
    records = [r for r in all_records().values() if r.system == system]
    scored = [(len(words(name) & words(f"{r.title} {' '.join(r.people)}")), r) for r in records]
    best = max((score for score, _ in scored), default=0)
    return [r for score, r in scored if score == best] if best else []


def set_last_day(record_id, day, approval_id):
    """Set the end date of a record. Stored separately from the tables."""
    with database.open_database() as db:
        db.execute("INSERT OR REPLACE INTO system_changes VALUES (?, ?, ?)", (record_id, day, approval_id))


def remove_last_day(approval_id):
    with database.open_database() as db:
        db.execute("DELETE FROM system_changes WHERE approval_id = ?", (approval_id,))
