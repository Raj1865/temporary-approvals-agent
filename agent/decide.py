"""Decision workflow (LangGraph), one per approval.

Flow: wait for people -> save decision / put on hold / undo -> change systems -> tell people
The state is stored in the database, so a workflow can be resumed after a restart.
"""
import threading
import uuid
from contextlib import contextmanager, suppress
from datetime import date, timedelta
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import START, StateGraph
from langgraph.types import Command, RetryPolicy, interrupt
from pydantic import BaseModel, Field

from . import company, connect, database, settings, trace
from .plan import DAYS_TO_OBJECT, names, prepare, told, update
from .systems import day
from .terms import DONE, END, EXTEND, IN_TIME, KEEP, NEEDS_DECISION, ON_HOLD, OVER

SOON = 90                       # days before the end date to show an approval as "ending soon"


_one_at_a_time = threading.RLock()       # guards against parallel clicks


class NotAllowed(Exception):
    """Raised when a person is not allowed to do this."""


class NotFinished(Exception):
    """Raised when a company system did not respond. The step is retried later."""


# --- Actions ---

class Act(BaseModel):
    id: str = Field(default_factory=lambda: uuid.uuid4().hex)
    approval: dict              # approval as shown to the person
    person: str


class Decision(Act):
    kind: Literal["decision"] = "decision"
    choice: Literal[END, EXTEND, KEEP, OVER]
    new_end: date | None = None
    ends_on: date | None = None     # last day shown before confirming
    note: str = ""
    reason: str = ""
    answer: str = ""            # answer to open concerns


class Concern(Act):
    kind: Literal["concern"] = "concern"
    text: str


class TakeBack(Act):
    kind: Literal["taken back"] = "taken back"


def why_not(act):
    """Return the reason why an action is not allowed, or an empty string."""
    if isinstance(act, Concern):
        return "" if can_object(act.approval, act.person) else "There is no planned change to your pay that you can object to."
    if act.person != act.approval["owner"]:
        return f"Only {act.approval['owner']} can decide this."
    if isinstance(act, TakeBack) and not can_take_back(act.approval):
        return "There is no decision to take back, or the last day has passed."
    if isinstance(act, Decision) and open_concerns(act.approval["id"]) and not act.answer.strip():
        return "Someone raised a concern. Write them an answer first."
    if isinstance(act, Decision) and prepare(act.approval, act.choice, act.new_end).ends_on != act.ends_on:
        return "The last day has changed since you opened this. Please look at the plan again."
    return ""


# --- Workflow ---

class Case(TypedDict, total=False):
    approval: dict
    act: dict                   # current action
    refused: str                # reason if the action is not allowed
    tell: list                  # recipients of the note
    note: str


def wait_for_people(case):
    """Pause until a person acts, then validate the action."""
    act = interrupt({"waiting_for": case["approval"]["owner"], "about": case["approval"]["title"]},
                    response_schema=Annotated[Decision | Concern | TakeBack, Field(discriminator="kind")])
    return {"approval": act.approval, "act": act.model_dump(mode="json", exclude={"approval"}), "refused": why_not(act)}


def what_happened(case):
    # Do not raise here, or LangGraph replays the refused action.
    return "refused" if case["refused"] else case["act"]["kind"]


def first_time(db, case, step):
    """Return True only the first time a step runs, so that retries have no side effects."""
    return db.execute("INSERT OR IGNORE INTO steps_done VALUES (?)", (f"{case['act']['id']} {step}",)).rowcount == 1


def save_decision(case):
    approval, act, today = case["approval"], case["act"], company.today()
    plan = prepare(approval, act["choice"], act["new_end"] and date.fromisoformat(act["new_end"]))
    did = {END: "Decided to end “{}”", EXTEND: "Extended “{}” until " + (day(plan.new_end) if plan.new_end else ""),
           KEEP: "Made “{}” permanent", OVER: "Said that “{}” has already ended"}[act["choice"]].format(approval["title"])
    object_until = today + timedelta(days=DAYS_TO_OBJECT) if act["choice"] == END and approval["people"] else None
    reason, answer = act["reason"].strip(), act["answer"].strip()
    with database.open_database() as db:
        if first_time(db, case, "save"):
            waiting = open_concerns(approval["id"])
            db.execute("INSERT OR REPLACE INTO decisions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (approval["id"], act["choice"], act["new_end"], approval["record_id"], plan.ends_on and plan.ends_on.isoformat(),
                        reason, act["person"], today.isoformat(), DONE, object_until and object_until.isoformat()))
            database.add_history(db, act["person"], did + (f". Reason: {reason}" if reason else "."), approval["id"])
            for concern in waiting:
                db.execute("UPDATE concerns SET answer = ? WHERE id = ?", (answer, concern["id"]))
                database.add_history(db, act["person"], f"Answered {concern['person']}: “{answer}”", approval["id"])
            if act["choice"] != END:        # no end date, so all concerns are settled
                db.execute("UPDATE concerns SET settled = 1 WHERE approval_id = ?", (approval["id"],))
    return {"tell": plan.tell, "note": act["note"]}


def put_on_hold(case):
    approval, act = case["approval"], case["act"]
    with database.open_database() as db:
        if first_time(db, case, "save"):
            already_on_hold = is_on_hold(approval)
            db.execute("INSERT INTO concerns (approval_id, person, raised_on, text) VALUES (?, ?, ?, ?)",
                       (approval["id"], act["person"], company.today().isoformat(), act["text"].strip()))
            db.execute("UPDATE decisions SET state = ? WHERE approval_id = ?", (ON_HOLD, approval["id"]))
            database.add_history(db, act["person"], f"Raised a concern about “{approval['title']}”: “{act['text'].strip()}”",
                                 approval["id"])
            if not already_on_hold:
                database.add_history(db, "Agent", f"Put the change on hold and asked {approval['owner']} to answer.", approval["id"])
    return {"tell": [], "note": ""}


def undo(case):
    approval, act = case["approval"], case["act"]
    with database.open_database() as db:
        if first_time(db, case, "save"):
            db.execute("DELETE FROM decisions WHERE approval_id = ?", (approval["id"],))
            db.execute("UPDATE concerns SET settled = 1 WHERE approval_id = ?", (approval["id"],))
            database.add_history(db, act["person"], f"Took back the decision about “{approval['title']}”.", approval["id"])
    return {"tell": told(approval["id"]), "note": update(approval, "Nothing changes for now.")}


def change_systems(case):
    """Apply the decision to the company systems."""
    approval, made = case["approval"], database.decision(case["approval"]["id"])
    if made and made["choice"] == END and made["state"] == DONE and made["ends_on"]:
        connect.use("set_last_day", approval_id=approval["id"])
        with database.open_database() as db:
            if first_time(db, case, "change"):
                database.add_history(db, "Agent", f"Set the last day of “{approval['title']}” to {day(date.fromisoformat(made['ends_on']))}, "
                                                  f"as {made['decided_by']} decided.", approval["id"])
    elif approval["record_id"]:
        connect.use("remove_last_day", approval_id=approval["id"])


def tell_people(case):
    """Store a note for each recipient."""
    approval, act, people = case["approval"], case["act"], case["tell"]
    with database.open_database() as db:
        if people and first_time(db, case, "tell"):
            for name in people:
                hello = name.split()[0] if name in company.staff() else name
                db.execute("INSERT INTO notes (approval_id, sent_to, sent_by, sent_on, text) VALUES (?, ?, ?, ?, ?)",
                           (approval["id"], name, act["person"], company.today().isoformat(), f"Hello {hello},\n\n{case['note'].strip()}"))
            database.add_history(db, "Agent", f"Sent {act['person']}'s note to {names(people)}.", approval["id"])


workflow = StateGraph(Case)
workflow.add_node("wait for people", wait_for_people)
workflow.add_node("save decision", save_decision)
workflow.add_node("put on hold", put_on_hold)
workflow.add_node("undo", undo)
workflow.add_node("change systems", change_systems, retry_policy=RetryPolicy(retry_on=Exception, max_attempts=3))
workflow.add_node("tell people", tell_people)
workflow.add_edge(START, "wait for people")
workflow.add_conditional_edges("wait for people", what_happened, {
    "decision": "save decision", "concern": "put on hold", "taken back": "undo", "refused": "wait for people"})
for step in ("save decision", "put on hold", "undo"):
    workflow.add_edge(step, "change systems")
workflow.add_edge("change systems", "tell people")
workflow.add_edge("tell people", "wait for people")


@contextmanager
def _open_workflows():
    settings.here().workspace.mkdir(parents=True, exist_ok=True)
    with SqliteSaver.from_conn_string(str(settings.here().database)) as saver:
        yield workflow.compile(checkpointer=saver), saver


def _thread(approval_id):
    return {"configurable": {"thread_id": approval_id}}


def _go_on(graph, thread):
    """Resume an interrupted workflow."""
    state = graph.get_state(thread)
    if state.next and not state.interrupts:
        graph.invoke(None, thread)


def _do(act):
    """Resume the workflow of an approval with an action."""
    thread = _thread(act.approval["id"])
    with _one_at_a_time, trace.record("decision") as recorder, _open_workflows() as (graph, _):
        if not graph.get_state(thread).next:
            graph.invoke({"approval": act.approval}, thread)
        try:
            _go_on(graph, thread)
            case = graph.invoke(Command(resume=act.model_dump(mode="json")), thread | {"callbacks": [recorder]})
        except connect.SystemProblem as problem:
            raise NotFinished(f"A company system did not answer: {problem} The agent tries again when you open this app.") from None
    if case["refused"]:
        raise NotAllowed(case["refused"])


def start(approvals):
    """Start a workflow for each open approval."""
    with _one_at_a_time, _open_workflows() as (graph, _):
        for approval in filter(lambda a: is_waiting(a) or ends_soon(a), approvals):
            if not graph.get_state(_thread(approval["id"])).next:
                graph.invoke({"approval": approval}, _thread(approval["id"]))


def finish_open_steps():
    """Resume interrupted workflows. Returns the number of workflows that wait for a person."""
    waiting = 0
    with _one_at_a_time, _open_workflows() as (graph, saver):
        for thread in ({"configurable": {"thread_id": id}} for id in {s.config["configurable"]["thread_id"] for s in saver.list(None)}):
            with suppress(connect.SystemProblem):       # retry next time
                _go_on(graph, thread)
            waiting += bool(graph.get_state(thread).interrupts)
    return waiting


# --- Used by the screens ---

def confirm(approval, plan, person, reason="", answer=""):
    _do(Decision(approval=approval, person=person, choice=plan.choice, new_end=plan.new_end, ends_on=plan.ends_on, note=plan.note,
                 reason=reason, answer=answer))


def raise_concern(approval, person, text):
    if not text.strip():
        raise ValueError("Write a few words about your concern.")
    _do(Concern(approval=approval, person=person, text=text))


def take_back(approval, person):
    _do(TakeBack(approval=approval, person=person))


def is_waiting(approval):
    """Check if the approval still needs a decision."""
    made = database.decision(approval["id"])
    if not made:
        return approval["status"] in NEEDS_DECISION
    return made["state"] == ON_HOLD or (made["choice"] == EXTEND and made["new_end"] < company.today().isoformat())


def ends_soon(approval):
    """Check if the end date is near and no decision has been made."""
    return (approval["status"] == IN_TIME and not database.decision(approval["id"])
            and date.fromisoformat(approval["end"]) <= company.today() + timedelta(days=SOON))


def can_take_back(approval):
    """Check if the decision can still be undone."""
    made = database.decision(approval["id"])
    return bool(made) and made["state"] == DONE and not (made["ends_on"] and made["ends_on"] < company.today().isoformat())


def not_in_system_yet(approval):
    """Check if the decision has not been applied to the company system yet."""
    made = database.decision(approval["id"])
    return bool(made and made["choice"] == END and made["state"] == DONE and made["ends_on"]) and not database.rows(
        "SELECT 1 FROM system_changes WHERE approval_id = ?", approval["id"])


def concerns(approval_id):
    return database.rows("SELECT * FROM concerns WHERE approval_id = ? ORDER BY id", approval_id)


def open_concerns(approval_id):
    return [concern for concern in concerns(approval_id) if concern["answer"] is None]


def notes_for(person):
    """Return the notes for a person, newest first."""
    return database.rows("SELECT * FROM notes WHERE sent_to = ? ORDER BY id DESC", person)


def is_on_hold(approval):
    made = database.decision(approval["id"])
    return bool(made) and made["state"] == ON_HOLD


def can_object(approval, person):
    """Check if a person can still object to a planned change."""
    made = database.decision(approval["id"])
    return (bool(made) and made["choice"] == END and person in approval["people"]
            and company.today().isoformat() <= made["concern_until"]
            and not any(concern["person"] == person and not concern["settled"] for concern in concerns(approval["id"])))
