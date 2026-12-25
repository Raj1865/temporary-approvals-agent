"""Shared helpers for the pages."""
import re
from datetime import date, timedelta
from functools import wraps
from html import escape

import streamlit as st

from agent import ai, company, costs, database, decide, jobs, scan, settings
from agent.company import money
from agent.investigate import EVENT, MORE_TIME, PERMANENT
from agent.systems import day
from agent.terms import END, ENDED, EXTEND, FOR_GOOD, IN_TIME, KEEP, NO_END, PAST, UNKNOWN, many

# Status labels with color and icon, most urgent first.
PAST_END, NO_DATE, NOT_CHECKED, WAITS, SOON = "Past its end", "No end date", "Could not check", "On hold", "Ends soon"
STATES = {
    PAST_END: ("late", "event_busy"), NO_DATE: ("warn", "calendar_clock"), NOT_CHECKED: ("warn", "search_off"),
    WAITS: ("warn", "pause_circle"), SOON: ("soon", "schedule"), "In time": ("good", "event_available"),
    "Will end": ("soon", "event_upcoming"), "Extended": ("calm", "update"), "Permanent": ("calm", "all_inclusive"),
    "Ended": ("calm", "check_circle"),
}


# --- Company ---

def open_company():
    """Set the company for this run."""
    name = st.session_state.get("company", settings.DEMO.name)
    settings.use(settings.MINE if name == settings.MINE.name else settings.DEMO)


def on_its_own(part):
    """Decorator for dialogs and fragments, which Streamlit runs without app.py."""
    @wraps(part)
    def run(*args, **more):
        open_company()
        return part(*args, **more)
    return run


# --- Text ---

def plain(text):
    """Escape Markdown in labels."""
    return re.sub(r"([\\`*_{}\[\]()<>#+!|~$:])", r"\\\1", str(text))


def quoted(text, longest=320):
    """Return a message as a quoted line."""
    text = " ".join(text.split())
    if len(text) > longest:
        text = text[:longest].rsplit(" ", 1)[0] + " …"
    return f"“{text}”"


def as_html(answer):
    """Convert an answer to HTML. Links and images are not rendered."""
    html = ""
    for line in filter(None, (line.strip() for line in answer.splitlines())):
        line, is_item = re.subn(r"^[-*•]\s+", "", line)
        text = re.sub(r"\[(\d+)\]", r'<span class="ref">\1</span>', escape(line.replace("**", "")))
        html += f"<li>{text}</li>" if is_item else f"<p>{text}</p>"
    return '<div class="answer">' + re.sub(r"((?:<li>.*?</li>)+)", r"<ul>\1</ul>", html) + "</div>"


def on(iso):
    """Format an ISO date, e.g. 30 June 2024."""
    return day(date.fromisoformat(iso))


def how_many(shown, of, thing):
    """Format a count, e.g. "15 approvals" or "3 of 15 approvals"."""
    return (f"{shown} of " if shown < of else "") + many(of, thing)


# --- Components ---

def icon(name):
    return f'<span class="icon" aria-hidden="true">{name}</span>'


def face(name):
    """Return an avatar with initials."""
    letters = "".join(part[0] for part in name.split()[:1] + name.split()[1:][-1:]).upper()
    return f'<span class="face" aria-hidden="true">{escape(letters)}</span>'


def chip(words, look="calm", sign=None):
    return f'<span class="chip {look}">{icon(sign) if sign else ""}{escape(words)}</span>'


def page_head(title, text=""):
    st.html(f'<div class="page-head"><h1>{escape(title)}</h1>' + f"<p>{escape(text)}</p>" * bool(text) + "</div>")


def card_head(title, text=""):
    st.html(f'<div class="card-head"><h2>{escape(title)}</h2>' + f"<p>{escape(text)}</p>" * bool(text) + "</div>")


def empty(sign, title, text):
    """Show a placeholder."""
    st.html(f'<div class="empty">{icon(sign)}<h2>{escape(title)}</h2><p>{escape(text)}</p></div>')


def table(head, rows, look=""):
    """Show an HTML table. The cells must already be escaped."""
    cells = "".join(f"<tr>{''.join(f'<td>{cell}</td>' for cell in row)}</tr>" for row in rows)
    st.html(f'<div class="wide"><table class="log {look}"><tr>{"".join(f"<th>{escape(name)}</th>" for name in head)}</tr>'
            f"{cells}</table></div>")


# --- AI and scan ---

def chosen_ai():
    return ai.CHOICES[st.session_state.get("ai", "local")]()


def ai_note(does):
    """Show which model is used."""
    if st.session_state.get("ai") == "claude":
        words = f"{does} Claude Opus 5.6. Messages are sent to Anthropic, and it costs money."
    else:
        words = f"{does} {settings.LOCAL_MODEL} on this computer. Nothing leaves it."
    st.html(f'<p class="quiet small">{icon("memory")} {escape(words)} You can change this under “AI model”.</p>')


def start_a_scan():
    """Show the scan info and the start button."""
    messages, left_alone = company.messages()
    st.write(f"The agent reads {many(len(messages), 'message')} from {plain(company.profile()['name'])} and checks what it finds. "
             + f"It leaves {many(left_alone, 'private message')} alone. " * bool(left_alone)
             + f"The first time, this takes {jobs.how_long()}. After that, it only reads new messages, and checks all approvals again.")
    ai_note("Read by")
    if st.button("Start the scan", type="primary", icon=":material/play_arrow:", disabled=bool(jobs.running())):
        try:
            jobs.start(chosen_ai())
        except ai.AIProblem as problem:
            st.error(plain(problem))
            return
        st.rerun()


scan_dialog = st.dialog("Read the messages", icon=":material/document_scanner:")(on_its_own(start_a_scan))


def nothing_yet():
    """Show the next step if there is no scan yet."""
    if jobs.running():
        empty("hourglass_top", "The agent is reading", "The menu shows how far it is. The results appear here by themselves.")
        return
    empty("document_scanner", "Nothing has been read yet", "The agent first has to read the company's messages.")
    if (job := jobs.last()) and job.problem:
        st.error(plain(job.problem))
    with st.container(border=True, key="card-first-scan"):
        start_a_scan()


# --- Approval ---

def state(approval):
    """Return the status label of an approval."""
    made, today = database.decision(approval["id"]), company.today().isoformat()
    if decide.is_on_hold(approval):
        return WAITS
    if made and not decide.is_waiting(approval):
        if made["choice"] == END:
            return "Will end" if (made["ends_on"] or today) > today else "Ended"
        return {EXTEND: "Extended", KEEP: "Permanent"}.get(made["choice"], "Ended")
    if decide.ends_soon(approval):
        return SOON
    return {PAST: PAST_END, NO_END: NO_DATE, UNKNOWN: NOT_CHECKED, IN_TIME: "In time", ENDED: "Ended", FOR_GOOD: "Permanent"}[
        approval["status"]]


def state_chip(approval):
    words = state(approval)
    return chip(words, *STATES[words])


def goes_on(approval, made):
    """Return how long the costs continue."""
    if not made:
        return "agreed until then" if approval["status"] == IN_TIME else "until somebody decides"
    last = made["ends_on"] if made["choice"] == END else made["new_end"]
    return f"until {on(last)}" if last else "with no end date"


def figures(approval, viewer):
    """Yield the key figures as (label, value, description)."""
    today, status = company.today(), approval["status"]
    made = None if decide.is_waiting(approval) else database.decision(approval["id"])
    end = date.fromisoformat(approval["end"]) if approval["end"] else None
    if status in (ENDED, FOR_GOOD):
        yield "Agreed end", day(end) if end and status == ENDED else "None", "It has ended" if status == ENDED else "It was made permanent"
        return
    if end:
        yield "Agreed end", day(end), (f"{costs.how_long(today, end)} to go" if end >= today else f"{costs.how_long(end, today)} ago")
    else:
        yield "Agreed end", "None", f"Approved for a while, {costs.how_long(date.fromisoformat(approval['approved_on']), today)} ago"
    if status == UNKNOWN:
        yield "In a system", "No", f"Only {'you' if viewer == approval['owner'] else approval['owner']} can tell whether it goes on"
        return
    if approval["money"]:
        unit = {"customer discount": "monthly bill", "extra pay": "monthly payment", "free service": "month"}[approval["kind"]]
        yield "Cost since then", money(approval["money"]), f"{many(approval['times'], unit)} × {money(approval['per_month'])}"
    if approval["per_month"]:
        yield "Each month", money(approval["per_month"]), goes_on(approval, made)
    elif status != IN_TIME and not made:
        yield "Cost", "None", "but an open login is a risk"


def facts(approval, viewer):
    """Yield the evidence as (label, HTML)."""
    approver, owner = approval["approver"], approval["owner"]
    who = f"{approver}, {on(approval['approved_on'])}."
    if approver != owner:
        who += f" {approver} no longer works here, so {'you decide' if viewer == owner else owner + ' decides'}."
    yield "What was agreed", f"{escape(quoted(approval['quote']))}<small>{escape(who)}</small>"

    for change in approval["changes"]:
        words = {MORE_TIME: f"{change['from']} extended it until {on(change.get('new_end') or approval['end'] or change['date'])}.",
                 PERMANENT: f"{change['from']} made it permanent.", EVENT: quoted(change["text"])}[change["effect"]]
        yield "What changed later", f"{escape(words)}<small>{escape(change['from'])}, {on(change['date'])}.</small>"
    if approval["record_state"]:
        yield "Right now", escape(" ".join([approval["record_state"], *approval["risks"]]))
    for claim in approval["claims"]:
        words = "is permanent" if claim["effect"] == PERMANENT else "goes on for longer"
        yield "Not confirmed", (f"{escape(quoted(claim['text']))}<small>{escape(claim['from'])}, {on(claim['date'])}, says that it "
                                f"{words}. That does not count: only {escape(approver)} or a manager can agree to it.</small>")
    for warning in approval["warnings"]:
        yield "Careful", (f"A message from {escape(warning['from'])} seems to give orders to an AI. It cannot change anything."
                          f"<small>{on(warning['date'])}: {escape(quoted(warning['text'], 600))}</small>")
    if approval["rule"]:
        yield "The rule", f"{escape(approval['rule']['text'])}<small>{escape(approval['rule']['title'])}</small>"
    if approval["status"] == IN_TIME and approval["notice_days"]:
        tell_by = date.fromisoformat(approval["end"]) - timedelta(days=approval["notice_days"])
        yield "Tell them by", f"{day(tell_by)}"


def card(approval, viewer):
    """Show all details of an approval."""
    numbers = "".join(f"<div><dt>{label}</dt><dd>{escape(number)}</dd><small>{escape(meaning)}</small></div>"
                      for label, number, meaning in figures(approval, viewer))
    rows = "".join(f'<dt class="{label.split()[0].lower()}">{label}</dt><dd><div>{html}</div></dd>' for label, html in facts(approval, viewer))
    st.html(f'<div class="head"><div><h3>{escape(approval["title"])}</h3>'
            f'<p>{escape(approval["kind"].capitalize())} · {escape(approval["owner"])} decides</p></div>{state_chip(approval)}</div>'
            f'<dl class="numbers">{numbers}</dl><dl class="facts">{rows}</dl>')
    with st.expander("How the agent found this", icon=":material/manage_search:"):
        steps = "".join(f"<li>{escape(step['did'])}<span>{escape(' · '.join(step['found']))}</span></li>"
                        for step in approval["steps"])
        st.html(f'<p><b>{escape(approval["message_subject"])}</b><br><span class="quiet">{escape(approval["message_source"])}, '
                f'{on(approval["approved_on"])}</span></p><p class="letter">{escape(approval["message_text"])}</p>'
                f'<p class="next"><b>What the agent did next</b></p><ol class="steps">{steps}</ol>')
