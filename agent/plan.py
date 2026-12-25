"""Preview of a decision: effects, dates and a draft note."""
from dataclasses import dataclass, field
from datetime import date, timedelta

from . import company, costs, database, systems
from .company import money
from .systems import day
from .terms import END, EXTEND, IN_TIME, KEEP, OVER, PAST

DAYS_TO_OBJECT = 14             # see the pay rules, "Raising a concern"


@dataclass
class Plan:
    """Effects of a decision."""
    choice: str
    lines: list                                     # effects as text
    ends_on: date | None = None                     # end date for the system
    new_end: date | None = None                     # end date of an extension
    tell: list = field(default_factory=list)        # recipients of the note
    note: str = ""                                  # note without the greeting


def names(people):
    """Join names, e.g. "Ravi Iyer, Chloe Martin and Femi Adeyemi"."""
    return people[0] if len(people) == 1 else ", ".join(people[:-1]) + " and " + people[-1]


def choices(approval):
    return [END, EXTEND, KEEP] if approval["record_id"] else [OVER, END, EXTEND, KEEP]


def told(approval_id):
    """Return everyone who already got a note about this approval."""
    return [row["sent_to"] for row in database.rows(
        "SELECT sent_to FROM notes WHERE approval_id = ? GROUP BY sent_to ORDER BY MIN(id)", approval_id)]


def prepare(approval, choice, new_end=None):
    """Calculate the effects of a choice. Does not change anything."""
    if choice == END:
        return _to_end(approval)
    if choice == EXTEND:
        if not new_end or new_end <= company.today():
            raise ValueError("Pick a new end date in the future.")
        return Plan(EXTEND, [f"It goes on until {day(new_end)}. Nothing changes in the company's systems.",
                             "The agent asks you again when that day has passed."],
                    new_end=new_end, tell=told(approval["id"]), note=update(approval, f"It goes on until {day(new_end)}."))
    if choice == KEEP:
        return Plan(KEEP, ["It stays, with no end date. Nothing changes in the company's systems.",
                           "The agent will not ask about it again."],
                    tell=told(approval["id"]), note=update(approval, "It stays, with no end date."))
    if choice == OVER and not approval["record_id"]:
        return Plan(OVER, ["The agent closes this and will not ask about it again."])
    raise ValueError(f"This choice is not possible here: {choice}")


def _to_end(approval):
    today = company.today()
    record = systems.all_records().get(approval["record_id"])
    if not record:
        to = approval["given_to"].split(" (")[0]
        return Plan(END, ["No connected system covers this, so the agent cannot end it for you.",
                          f"{to} gets your note, and the agent closes this."],
                    tell=[to], note=_note(approval, None, today))

    notice = approval["notice_days"]
    ends_on = costs.last_day(record, today, notice)
    if approval["status"] == IN_TIME:       # not before the agreed end date
        ends_on = max(ends_on, date.fromisoformat(approval["end"]))
    after = day(ends_on + timedelta(days=1))
    if not record.per_month:
        lines = ["The access is turned off today." if ends_on == today else f"The access is turned off on {day(ends_on)}."]
        if not record.tell:
            lines.append("It is a shared account, so there is no single person to tell.")
    else:
        more = len(_payments_left(record, ends_on))
        s = "s" * (more != 1)
        effect, meanwhile = {
            "billing": (f"The last day is {day(ends_on)}. From {after}, {record.given_to} pays the normal price again: "
                        f"{money(record.per_month)} a month more.", f"{more} more bill{s} at the lower price"),
            "payroll": (f"{_last_payment(record, ends_on)} After that, the extra {money(record.per_month)} a month stops.",
                        f"{more} more payment{s}"),
            "services": (f"The last free day is {day(ends_on)}. It is worth {money(record.per_month)} a month.",
                         f"{more} more free month{s}"),
        }[record.system]
        lines = [effect]
        if notice:
            lines.append(f"The rule asks for {notice} days' notice. That means {meanwhile}.")
    if record.people:
        who = f"{record.people[0]} is" if len(record.people) == 1 else f"{len(record.people)} people are"
        lines.append(f"{who} told first. If there is a concern by {day(today + timedelta(days=DAYS_TO_OBJECT))}, "
                     "the pay stays as it is until you have answered.")
    return Plan(END, lines, ends_on=ends_on, tell=record.tell, note=_note(approval, record, ends_on))


def _payments_left(record, ends_on):
    return costs.charge_dates(company.today() + timedelta(days=1), ends_on, record.charge_day)


def _last_payment(record, ends_on):
    left = _payments_left(record, ends_on)
    return f"The last payment is on {day(left[-1])}." if left else "There are no more payments."


def _note(approval, record, ends_on):
    """Draft the note."""
    thing = approval["what"]
    agreed = f"until {approval['end_event']}" if approval["end_event"] else (
        f"until {day(date.fromisoformat(approval['end']))}" if approval["end"] else "for a limited time")
    longer = " It has run longer than planned." if approval["status"] == PAST else ""
    if approval["status"] == IN_TIME:
        opening = f"A reminder about something that was agreed for a limited time: {thing}."
    elif record and record.system == "access":
        opening = f"This access was approved {agreed}: {thing}.{longer}"
    elif record and record.system == "payroll":
        opening = f"You get this on top of your normal pay: {thing}. It was agreed {agreed}.{longer}"
    else:
        opening = f"We agreed this {agreed}: {thing}.{longer}"

    questions = "Please reply if you have any questions."
    if not record:
        then, questions = "That date has passed.", "If you are still using it, please tell me, so that we can agree on a last day."
    elif record.system == "access":
        then, questions = f"It is turned off on {day(ends_on)}.", "If you still need it, please reply and we will look at it again."
    elif record.system == "payroll":
        then = f"We plan to stop it. {_last_payment(record, ends_on)}"
        questions = (f"If this is a problem for you, please say so by {day(company.today() + timedelta(days=DAYS_TO_OBJECT))}. "
                     "Your pay stays as it is until you have had an answer.")
    elif record.system == "services":
        then, questions = f"The last free day is {day(ends_on)}.", "Please reply if you want to keep it after that."
    else:
        then = f"The last day is {day(ends_on)}. From {day(ends_on + timedelta(days=1))}, your normal price applies again."
    return f"{opening} {then}\n\n{questions}\n\n{approval['owner']}\n{company.profile()['name']}"


def update(approval, news):
    """Draft a correction for people who got an earlier note."""
    return (f"An update about this: {approval['what']}. {news} Please ignore my earlier notes about it."
            f"\n\n{approval['owner']}\n{company.profile()['name']}")
