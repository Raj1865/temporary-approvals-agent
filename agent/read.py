"""Extract temporary approvals from messages."""
import calendar
import re
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from pydantic import BaseModel

from . import company

APPROVING, ASKING, SAYING_NO = "giving an approval", "asking for something", "saying no"

INSTRUCTIONS = """You read one company message at a time and list the temporary approvals in it.

A temporary approval is something a person at the company agrees to give for a limited time: a discount, access to a system, extra pay, a free service, or the use of something. It ends on a date, when something happens, or at some unnamed point ("for now", "temporarily").

First decide what the writer is doing. Only a message that gives an approval can contain a temporary approval. Asking "could we...?" is asking for something, even when it names an amount and a date. Reporting that something was added or taken off is not giving an approval. Keeping something for yourself is not an approval.

For each temporary approval give:
- quote: the exact words from the message that give the approval
- kind: customer discount, system access, extra pay, free service, or other
- given_to: the customer, person, group or account that gets it
- what: what they get, in a few words, with the amount if there is one
- approved_by: the full name of the person who approved it
- starts_on: the first day it applies, as YYYY-MM-DD, if the message gives one. Otherwise leave it empty.
- end_words: the exact words that say when it ends, such as "until 30 June" or "for three months" or "for now"
- end_date: the last day it applies, as YYYY-MM-DD. "Normal price from October 2025" ends on 2025-09-30. Leave it empty when the message gives no end date. A start date is not an end date. Never guess.
- end_event: the event that ends it, only if there is no end date. Otherwise leave it empty.

If there is no temporary approval, return an empty list."""


class TemporaryApproval(BaseModel):
    quote: str
    kind: Literal["customer discount", "system access", "extra pay", "free service", "other"]
    given_to: str
    what: str
    approved_by: str
    starts_on: str
    end_words: str
    end_date: str
    end_event: str


class Reading(BaseModel):
    """What the AI fills in for each message."""
    writer_is: Literal[APPROVING, ASKING, SAYING_NO, "changing something for good", "reporting what already happened",
                       "thanking someone", "sharing news"]
    temporary_approvals: list[TemporaryApproval]


class YesNo(BaseModel):
    answer: Literal["yes", "no"]


MONTHS = "january|february|march|april|(?-i:May)|june|july|august|september|october|november|december"    # case-sensitive, to skip "I may need"
LENGTHS = "days?|weeks?|weekends?|months?|quarters?|years?|christmas|easter|(mon|tues|wednes|thurs|fri|satur|sun)day"
SAYS_WHEN = re.compile(rf"\b({MONTHS}|{LENGTHS}|20\d\d)\b|\d{{1,2}}[/.-]\d{{1,2}}", re.IGNORECASE)
NO_REAL_END = re.compile(r"\b(for now|temporar\w*|for the time being|for the moment|until further notice)\b", re.IGNORECASE)
NAMES_A_DATE = re.compile(rf"\b({MONTHS}|20\d\d)\b|\d{{1,2}}[/.-]\d{{1,2}}", re.IGNORECASE)

NUMBERS = {word: number for number, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), start=1)} | {"a": 1, "an": 1, "first": 1, "next": 1}
A_LENGTH = re.compile(rf"\b(\d+|{'|'.join(NUMBERS)})\s+(day|week|month|year)s?\b", re.IGNORECASE)


@dataclass
class Found:
    """A validated temporary approval."""
    id: str
    message: company.Message
    quote: str
    kind: str
    given_to: str
    what: str
    approver: str
    passed_on: bool             # forwarded on behalf of someone else
    end_date: date | None
    end_event: str              # event that ends it, if there is no date


def as_date(text):
    try:
        return date.fromisoformat(text.strip())
    except ValueError:
        return None


def add_months(day, months):
    month = day.month - 1 + months
    year, month = day.year + month // 12, month % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def as_number(word):
    return int(word) if word.isdigit() else NUMBERS[word.lower()]


def end_of(length, start):
    """Return the last day of a period such as "three months" or "6 weeks"."""
    count, unit = as_number(length[1]), length[2].lower()
    if unit in ("day", "week"):
        return start + timedelta(days=count * (7 if unit == "week" else 1) - 1)
    return add_months(start, count * (12 if unit == "year" else 1)) - timedelta(days=1)


def last_day(item, message):
    """Return the end date. Durations are calculated in code."""
    words = item.end_words if squash(item.end_words) in squash(message.text) else ""
    length = A_LENGTH.search(words)
    if length and not NAMES_A_DATE.search(words):
        return end_of(length, as_date(item.starts_on) or message.date)
    # Only accept a date if the end words refer to one. "For now" does not. If the end words are not
    # in the message, the message itself must contain a date or a duration.
    if words:
        says_when = SAYS_WHEN.search(words) or (SAYS_WHEN.search(message.text) and not NO_REAL_END.search(words))
    else:
        says_when = NAMES_A_DATE.search(message.text) or A_LENGTH.search(message.text)
    end = as_date(item.end_date) if says_when else None
    return end if end and end >= message.date else None


def last_event(item, message):
    """Return the event that ends the approval, e.g. "Rosa is back"."""
    until = re.search(r"\buntil (.+)", item.end_words, re.IGNORECASE)
    words = until[1] if until and squash(until[1]) in squash(message.text) else item.end_event
    return "" if NO_REAL_END.search(f"until {words}") else words.strip(" .")


def squash(text):
    return " ".join(text.split()).strip(' "\'').lower()


def read(message, ai):
    """Extract the approvals from one message."""
    return ai.fill_in(Reading, INSTRUCTIONS, message.as_text())


def check(message, reading, ai):
    """Validate the extracted approvals."""
    if reading.writer_is in (ASKING, SAYING_NO) or message.sender not in company.staff():
        return []               # requests, refusals and external messages do not count
    found = []
    for number, item in enumerate(reading.temporary_approvals, start=1):
        approver = company.full_name(item.approved_by) or message.sender
        end_date = last_day(item, message)
        end_event = "" if end_date else last_event(item, message)
        # Without a clear end, confirm that it is a temporary approval.
        if not end_date and not end_event and (reading.writer_is != APPROVING or ai.fill_in(
                YesNo, "Answer yes or no.", f"{message.as_text()}\n\nDoes the writer say or suggest that this is only for a "
                                            f"limited time: {item.given_to}, {item.what}?").answer == "no"):
            continue
        quote = item.quote if squash(item.quote) in squash(message.text) else message.text
        found.append(Found(
            id=message.id if number == 1 else f"{message.id}-{number}",
            message=message, quote=quote.strip(), kind=item.kind, given_to=item.given_to.strip(),
            what=item.what.strip(), approver=approver, passed_on=approver != message.sender,
            end_date=end_date, end_event=end_event))
    return found
