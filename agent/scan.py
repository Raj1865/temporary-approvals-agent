"""Scan workflow (LangGraph).

Flow: collect -> read -> group -> investigate -> save -> ask people
"read" runs once per message, "investigate" once per approval. Readings are cached.

Run with "python -m agent.scan".
"""
import json
import operator
import sys
import time
from dataclasses import dataclass
from datetime import date, datetime
from typing import Annotated, Any, TypedDict

from langgraph.cache.sqlite import SqliteCache
from langgraph.graph import END, START, StateGraph
from langgraph.runtime import Runtime
from langgraph.types import CachePolicy, Send

from . import ai as ai_models
from . import company, costs, database, decide, guard, read, search, settings, systems, trace
from .investigate import EVENT, MORE_TIME, PERMANENT, STOPS, Investigator
from .terms import ENDED, EXTEND, FOR_GOOD, IN_TIME, KEEP, NO_END, PAST, UNKNOWN, many


@dataclass
class Helpers:
    """Shared objects for the steps."""
    ai: Any
    search: Any
    investigator: Investigator
    left_alone: int             # number of skipped private messages


class Scan(TypedDict, total=False):
    messages: list
    readings: Annotated[list, operator.add]         # one per message
    approvals: list
    findings: Annotated[list, operator.add]         # one per approval
    started: float
    result: dict


class Case(TypedDict, total=False):
    """State of the investigation of one approval."""
    first: read.Found
    record: systems.Record | None                   # matching system record
    others: list                                    # other messages about the same record
    suspicious: list                                # ids of messages with prompt injection
    evidence: Any
    end: date | None
    notes: dict                                     # effects of later messages
    rule: company.Rule | None
    notice_days: int
    findings: list


# --- Scan steps ---

def collect(state, runtime: Runtime[Helpers]):
    """Update the search index."""
    runtime.context.search.update(search.library(), [search.MESSAGE, search.RULE])
    return {"messages": list(runtime.context.investigator.messages.values())}


def read_each(state, runtime: Runtime[Helpers]):
    return [Send("read", {"message": message, "ai": runtime.context.ai.name}) for message in state["messages"]]


def read_one(job, runtime: Runtime[Helpers]):
    """Read one message. The result is cached."""
    message, ai = job["message"], runtime.context.ai
    return {"readings": [{"id": message.id, "says": read.read(message, ai).model_dump(),
                          "suspicious": guard.gives_orders_to_ai(message, ai)}]}


def same_reading(job):
    """Cache key for a reading."""
    if "message" not in job:        # also called when the graph is drawn
        return ""
    message = job["message"]
    return database.text_hash(job["ai"], read.INSTRUCTIONS, json.dumps(read.Reading.model_json_schema()), guard.QUESTION,
                              guard.ORDERS.pattern, str(message.sender in company.staff()), message.as_text())


def group(state, runtime: Runtime[Helpers]):
    """Validate the readings and merge approvals with the same system record."""
    helpers, groups = runtime.context, {}
    for reading in state["readings"]:
        message = helpers.investigator.messages[reading["id"]]
        for found in read.check(message, read.Reading.model_validate(reading["says"]), helpers.ai):
            record = helpers.investigator.find_record(found)
            groups.setdefault(record.id if record else found.id, (record, []))[1].append(found)
    approvals = []
    for record, items in groups.values():
        first = next((item for item in items if not item.passed_on), items[0])
        approvals.append({"first": first, "record": record, "others": [item for item in items if item is not first]})
    return {"approvals": approvals}


def investigate_each(state):
    suspicious = [reading["id"] for reading in state["readings"] if reading["suspicious"]]
    return [Send("investigate", approval | {"suspicious": suspicious}) for approval in state["approvals"]] or "save"


def save(state, runtime: Runtime[Helpers]):
    helpers, findings = runtime.context, state.get("findings", [])
    suspicious = [helpers.investigator.messages[r["id"]] for r in state["readings"] if r["suspicious"]]
    result = {"company": company.profile()["name"], "as_of": company.today().isoformat(),
              "finished": f"{datetime.now():%Y-%m-%d %H:%M}", "ai": helpers.ai.name,
              "seconds": round(time.time() - state["started"]), "messages_read": len(state["messages"]),
              "messages_left_alone": helpers.left_alone, "approvals": findings,
              "suspicious": [message.id for message in suspicious]}
    settings.here().last_scan.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    with database.open_database() as db:
        database.add_history(db, "Agent", f"Read {many(len(state['messages']), 'message')} and left "
                                          f"{many(helpers.left_alone, 'private one')} alone. "
                                          f"Found {many(len(findings), 'temporary approval')}.")
        for message in suspicious:
            database.add_history(db, "Agent", f"A message from {message.sender} seems to give orders to an AI. "
                                              "It cannot change anything.", database.MESSAGE + message.id)
    return {"result": result}


def ask_people(state):
    """Start the decision workflows."""
    decide.start(state["result"]["approvals"])


# --- Investigation steps ---

def look_around(case, runtime: Runtime[Helpers]):
    """Collect evidence with the agent."""
    first, record, investigator = case["first"], case["record"], runtime.context.investigator
    evidence = investigator.collect(first)
    if not record:      # the model may have found it under another name
        system = systems.SYSTEM_FOR_KIND.get(first.kind)
        record = investigator.choose_record(first, [r for r in evidence.records.values() if r.system == system])
    return {"evidence": evidence, "record": record}


def may_change(sender, email, on, approver):
    """Check if a person may extend the approval: the approver or one of their managers."""
    person = company.staff().get(sender)
    if not person or person["email"] != email or (person["left_on"] and person["left_on"] < on.isoformat()):
        return False
    return sender == approver or sender in company.managers_of(approver)


def weigh(case, runtime: Runtime[Helpers]):
    """Evaluate later messages."""
    first, record, investigator = case["first"], case["record"], runtime.context.investigator
    # Related messages: same record, or search results that mention the receiver or the event.
    later = {item.message.id: item.message for item in case["others"]}
    read_as_longer = {item.message.id: item.end_date for item in case["others"] if item.end_date and not item.passed_on}
    receiver, event = systems.words(first.given_to), systems.words(first.end_event)
    for message in case["evidence"].messages.values():
        said = systems.words(f"{message.subject} {message.text} {message.sender}")
        fits = said & receiver or (said & event and message.id not in case["suspicious"])
        if message.date >= first.message.date and (fits or (record and message.sender in record.people)):
            later[message.id] = message
    later.pop(first.message.id, None)

    end, notes = first.end_date, {"changes": [], "claims": [], "related": [], "warnings": []}
    for message in sorted(later.values(), key=lambda m: (m.date, m.id)):
        if message.id in case["suspicious"]:        # prompt injection
            notes["warnings"].append(note_about(message))
            continue
        effect, new_end = investigator.compare(first, message)
        allowed = may_change(message.sender, message.sender_email, message.date, first.approver)
        # The message may already be recorded as an approval with a later end date.
        if allowed and effect not in (PERMANENT, STOPS) and not new_end and end and read_as_longer.get(message.id, end) > end:
            effect, new_end = MORE_TIME, read_as_longer[message.id]
        note = note_about(message, effect)
        if effect is None:
            continue
        elif effect == EVENT and message.sender in company.staff():
            end = end or message.date
            notes["changes"].append(note)
        elif effect in (MORE_TIME, PERMANENT) and not allowed:
            notes["claims"].append(note)
        elif effect == PERMANENT:
            notes["changes"].append(note)
        elif effect == MORE_TIME and new_end and (end is None or new_end > end):
            end = new_end
            notes["changes"].append(note | {"new_end": new_end.isoformat()})
        else:
            notes["related"].append(note)
    return {"end": end, "notes": notes}


def note_about(message, effect=None):
    return {"message_id": message.id, "effect": effect, "from": message.sender, "email": message.sender_email,
            "date": message.date.isoformat(), "subject": message.subject, "text": message.text}


def find_rule(case, runtime: Runtime[Helpers]):
    rule, notice_days = runtime.context.investigator.choose_rule(case["first"], case["evidence"])
    return {"rule": rule, "notice_days": notice_days}


def settle(case):
    """Set the status, calculate the costs and build the result."""
    found, record, rule, end, notes = (case[name] for name in ("first", "record", "rule", "end", "notes"))
    today = company.today()
    # Include decisions that were made in the app.
    decided = database.decision(found.id) or {"choice": None}
    if decided["choice"] == EXTEND:
        end = max(filter(None, [end, date.fromisoformat(decided["new_end"])]))
    permanent = decided["choice"] == KEEP or (bool(notes["changes"]) and notes["changes"][-1]["effect"] == PERMANENT)
    if record and not record.is_running(today):
        status = ENDED
    elif permanent:
        status = FOR_GOOD
    elif end and end >= today:
        status = IN_TIME
    elif not record:
        status = UNKNOWN
    else:
        status = PAST if end else NO_END

    times, money = costs.spent_since(record, end, today) if status == PAST else (0, 0)
    used = {found.message.id, record and record.id, rule and rule.id,
            *(note["message_id"] for kind in notes.values() for note in kind)}
    finding = {
        "id": found.id, "message_id": found.message.id,
        "title": record.title if record else f"{found.given_to}: {found.what}",
        "status": status, "kind": found.kind, "given_to": record.given_to if record else found.given_to,
        "what": found.what, "approver": found.approver, "approved_on": found.message.date.isoformat(),
        "owner": company.who_decides(found.approver),
        "quote": found.quote, "message_text": found.message.text, "message_subject": found.message.subject,
        "message_source": found.message.source,
        "first_end": found.end_date.isoformat() if found.end_date else None, "end_event": found.end_event,
        "end": end.isoformat() if end else None,
        "record_id": record.id if record else None, "record_state": record.state(today) if record else None,
        "risks": record.risks if record else [], "people": record.people if record else [],
        "times": times, "per_month": record.per_month if record else 0, "money": money,
        "rule": {"title": rule.title, "text": rule.text} if rule else None, "notice_days": case["notice_days"],
        **notes, "steps": case["evidence"].steps_to_show(used),
    }
    return {"findings": [finding]}


# --- Workflows ---

one_approval = StateGraph(Case, context_schema=Helpers, output_schema=TypedDict("Out", {"findings": list}))
one_approval.add_sequence([("look around", look_around), ("weigh", weigh), ("find rule", find_rule), ("settle", settle)])
one_approval.add_edge(START, "look around")
one_approval.add_edge("settle", END)

whole_scan = StateGraph(Scan, context_schema=Helpers)
whole_scan.add_node("collect", collect)
whole_scan.add_node("read", read_one, cache_policy=CachePolicy(key_func=same_reading))
whole_scan.add_node("group", group)
whole_scan.add_node("investigate", one_approval.compile())
whole_scan.add_node("save", save)
whole_scan.add_node("ask people", ask_people)
whole_scan.add_edge(START, "collect")
whole_scan.add_conditional_edges("collect", read_each, ["read"])
whole_scan.add_edge("read", "group")
whole_scan.add_conditional_edges("group", investigate_each, ["investigate", "save"])
whole_scan.add_edge("investigate", "save")
whole_scan.add_edge("save", "ask people")
whole_scan.add_edge("ask people", END)


def run(ai, on_progress=lambda text, share: None):
    """Run a full scan and save the result."""
    settings.here().workspace.mkdir(parents=True, exist_ok=True)
    messages, left_alone = company.messages()
    graph = whole_scan.compile(cache=SqliteCache(path=str(settings.here().workspace / "cache.db")))
    on_progress("Preparing the search", 0.02)
    read_so_far = checked = approvals = 0
    with search.open_search() as index, trace.record("scan") as recorder:
        helpers = Helpers(ai, index, Investigator(ai, index, messages, company.rules()), left_alone)
        for update in graph.stream({"started": time.time()}, stream_mode="updates", context=helpers,
                                   config={"max_concurrency": ai.at_once, "callbacks": [recorder]}):
            if "read" in update:
                read_so_far += 1
                on_progress(f"Read {read_so_far} of {len(messages)} messages", 0.05 + 0.3 * read_so_far / len(messages))
            elif "group" in update:
                approvals = len(update["group"]["approvals"])
                on_progress(f"Found {many(approvals, 'temporary approval')}. Checking each one", 0.35)
            elif "investigate" in update:
                checked += 1
                on_progress(f"Checked {checked} of {approvals} approvals", 0.35 + 0.63 * checked / approvals)
            elif "save" in update:
                result = update["save"]["result"]
    on_progress("Done", 1.0)
    return result


def last_scan():
    path = settings.here().last_scan
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def main():
    choice = sys.argv[1] if len(sys.argv) > 1 else "local"
    if choice not in ai_models.CHOICES:
        sys.exit("Choose an AI: python -m agent.scan local   or   python -m agent.scan claude")
    try:
        result = run(ai_models.CHOICES[choice](), lambda text, share: print(f"{share:4.0%}  {text}"))
    except ai_models.AIProblem as problem:
        sys.exit(str(problem))
    print()
    for a in result["approvals"]:
        print(f"{a['status']:18} {a['title']}" + f"  {company.money(a['money'])}" * bool(a["money"]))


if __name__ == "__main__":
    main()
