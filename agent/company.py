"""Company data: staff, messages and rules."""
import csv
import json
import re
from dataclasses import dataclass
from datetime import date
from email.utils import parseaddr
from functools import lru_cache

from langchain_text_splitters import MarkdownHeaderTextSplitter

from . import settings

EVERYONE = "Everyone"


@dataclass(frozen=True)
class Message:
    id: str
    date: date
    source: str
    sender: str
    sender_email: str
    to: str
    subject: str
    text: str

    def as_text(self):
        return (f"Date: {self.date}\nFrom: {self.sender} <{self.sender_email}>\nTo: {self.to}\n"
                f"Subject: {self.subject}\n\n{self.text}")


@dataclass(frozen=True)
class Rule:
    """A section of a rule or contract."""
    id: str
    title: str
    text: str


def _version(path):
    """Cache key that changes when the file changes."""
    return path, path.stat().st_mtime_ns


@lru_cache(maxsize=16)
def _profile(path, _):
    return json.loads(path.read_text(encoding="utf-8"))


def profile():
    return _profile(*_version(settings.here().data / "company.json"))


def currency():
    return profile().get("currency") or "$"


def money(amount):
    """Format an amount, e.g. $1,200 or CHF 12.50."""
    sign = currency()
    return f"{sign}{' ' * sign[-1].isalpha()}{amount:,.{2 if round(amount, 2) % 1 else 0}f}"


def today():
    """Return the current date, or the fixed date from company.json."""
    fixed = profile().get("today")
    return date.fromisoformat(fixed) if fixed else date.today()


def messages():
    """Return the messages from agreed sources, and the number of skipped messages."""
    everything = json.loads((settings.here().data / "messages.json").read_text(encoding="utf-8"))["messages"]
    allowed = [
        Message(m["id"], date.fromisoformat(m["date"]), m["source"], who(m["from"], m["from_email"]), m["from_email"],
                m["to"], m["subject"], m["text"])
        for m in everything if m["source"] in profile()["agreed_sources"]
    ]
    return sorted(allowed, key=lambda m: (m.date, m.id)), len(everything) - len(allowed)


def rules():
    """Return the rules and contracts, split by heading."""
    documents = {path.stem: path.read_text(encoding="utf-8") for path in sorted((settings.here().data / "documents").glob("*.md"))}
    # "D2-corvane-contract" becomes D2.1, D2.2, ... if the prefix is unique.
    short = [name.split("-")[0] for name in documents]
    return [rule for name, text in documents.items()
            for rule in sections(name, text, name.split("-")[0] if short.count(name.split("-")[0]) == 1 else name)]


def sections(name, text, number=""):
    """Split a document by heading."""
    parts = MarkdownHeaderTextSplitter([("#", "document"), ("##", "section")]).split_text(text)
    return [Rule(f"{number or name}.{count}",
                 ", ".join(filter(None, [part.metadata.get("document", name), part.metadata.get("section")])), part.page_content)
            for count, part in enumerate(parts, start=1)]


@lru_cache(maxsize=16)
def _staff(path, _):
    with open(path, encoding="utf-8", newline="") as file:
        return {row["name"]: row for row in csv.DictReader(file)}


def staff():
    return _staff(*_version(settings.here().data / "staff.csv"))


def who(name, address=""):
    """Return the staff member with this email address, or the given name."""
    if "@" in name:                 # "Maya <maya@firm.example>" or an address only
        name, written = parseaddr(name)
        name, address = name or written, address or written
    return next((full for full, row in staff().items() if address and row["email"].lower() == address.lower()), name)


def full_name(name):
    """Expand a first name to the full name. Returns None if there is no unique match."""
    name = name.strip()
    if name in staff():
        return name
    matches = [full for full in staff() if name and full.split()[0].lower() == name.lower()]
    return matches[0] if len(matches) == 1 else None


def managers_of(name):
    """Return the managers of a person, from the team lead upwards."""
    chain = []
    lead = staff()[name]["team_lead"] if name in staff() else ""
    while lead:
        chain.append(lead)
        lead = staff()[lead]["team_lead"]
    return chain


def may_see(viewer, person):
    """Check if the viewer is the person or one of their managers."""
    return viewer == person or viewer in managers_of(person)


def readers(message):
    """Return everyone who may read a message: sender, receivers and their managers."""
    groups = profile().get("groups", {})
    people = {message.sender}.union(*(groups.get(name, [who(name)]) for name in re.split(r"\s*[,;]\s*", message.to)))
    if EVERYONE in people:
        return [EVERYONE]
    leads = {lead for person in people for lead in managers_of(person)}
    return sorted(person for person in people | leads if person in staff())


def who_decides(approver):
    """Return the approver, or the closest manager who is still employed."""
    for person in [approver, *managers_of(approver)]:
        if person in staff() and not staff()[person]["left_on"]:
            return person
    return next(name for name, row in staff().items() if not row["team_lead"])
