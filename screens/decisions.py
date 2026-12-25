"""Page with decisions and notes."""
from datetime import timedelta
from html import escape

import streamlit as st

from agent import company, database, decide, scan
from agent.company import money
from agent.plan import choices, names, prepare, told
from agent.systems import day
from agent.terms import END, EXTEND, KEEP, NO_END, OVER, many
from screens.common import STATES, card, empty, nothing_yet, on, page_head, plain, state

COLOURS = {"late": "red", "warn": "orange", "soon": "blue", "good": "green", "calm": "gray"}
viewer = st.session_state.viewer
first_name = viewer.split()[0]


def carry_out(do, *what, said):
    """Run an action and show the result."""
    try:
        do(*what)
    except decide.NotAllowed as problem:
        st.error(plain(problem))
        return
    except decide.NotFinished as problem:
        said = f"Saved. {problem}"
    st.session_state.said = said
    st.rerun()


def ask(approval):
    """Show the choices with a preview and a confirm button."""
    key = approval["id"]
    waiting = decide.open_concerns(key)
    for concern in waiting:
        st.html(f'<div class="says"><b>{escape(concern["person"])} raised a concern on {on(concern["raised_on"])}</b>'
                f'<p>{escape(concern["text"])}</p></div>')

    other_words = {EXTEND: "Set an end date"} if approval["status"] == NO_END else {}
    choice = st.segmented_control("What should happen?", choices(approval), key=f"choice-{key}",
                                  format_func=lambda c: other_words.get(c, c))
    if not choice:
        return
    with st.container(key=f"plan-{key}"):
        new_end = None
        if choice == EXTEND:
            new_end = st.date_input("New end date", None, min_value=company.today() + timedelta(days=1),
                                    format="DD/MM/YYYY", key=f"date-{key}", width=220)
            if not new_end:
                return
        plan = prepare(approval, choice, new_end)
        effects = "".join(f"<li>{escape(line)}</li>" for line in plan.lines)
        st.html(f'<b>If you confirm</b><ul class="effects">{effects}</ul>')

        if plan.tell:
            to = plan.tell[0] if len(plan.tell) == 1 else f"{len(plan.tell)} people"
            # The key includes the choice and date, so that the note matches the plan.
            plan.note = st.text_area(f"Your note to {plain(to)}", plan.note, height=230, key=f"note-{key}-{choice}-{new_end}")
            st.caption(plain((f"It goes to {names(plan.tell)}, each with their own name on top. " if len(plan.tell) > 1 else
                              f"It starts with “Hello {plan.tell[0]}”. ") + "You can change every word."
                             + " It says nothing about what was already paid or given away." * (choice == END)))
        answer = st.text_area(f"Your answer to {plain(names([c['person'] for c in waiting]))}", key=f"answer-{key}") if waiting else ""
        reason = st.text_input("Reason (optional, for the audit log)", key=f"reason-{key}")

        button = {END: f"Confirm: end it on {day(plan.ends_on)}" if plan.ends_on else "Confirm: send the note",
                  EXTEND: f"Confirm: extend it until {day(new_end)}" if new_end else "",
                  KEEP: "Confirm: make it permanent", OVER: "Confirm: it has ended"}[choice]
        if st.button(button, type="primary", key=f"confirm-{key}"):
            carry_out(decide.confirm, approval, plan, viewer, reason, answer, said="Your decision is saved.")


def decided(approval):
    """Show a decision, with an undo button."""
    made, people = database.decision(approval["id"]), told(approval["id"])
    words = {END: "You ended this", EXTEND: "You extended this", KEEP: "You made this permanent",
             OVER: "You said that this has already ended"}[made["choice"]] + f" on {on(made['decided_on'])}."
    if made["choice"] == END and made["ends_on"]:
        words += f" The last day is {on(made['ends_on'])}."
    if made["choice"] == EXTEND:
        words += f" It goes on until {on(made['new_end'])}."
    if people:
        words += f" Your note went to {names(people)}."
    if decide.not_in_system_yet(approval):
        words += " The company's system has not confirmed it yet. The agent tries again when you open this app."
    if made["concern_until"]:
        words += f" They can raise a concern until {on(made['concern_until'])}."
    with st.container(key=f"plan-done-{approval['id']}"):
        st.html(f'<b>Your decision</b><p class="line">{escape(words)}</p>')
        if decide.can_take_back(approval) and st.button("Take this back", key=f"back-{approval['id']}", icon=":material/undo:"):
            carry_out(decide.take_back, approval, viewer, said="Your decision is taken back. Nothing changes for now.")


def received(note, approval):
    """Show a note. Affected staff can raise a concern."""
    st.html(f'<div class="head"><div><h3>{escape(approval["title"])}</h3><p>From {escape(note["sent_by"])}, {on(note["sent_on"])}</p>'
            f'</div></div><p class="letter">{escape(note["text"])}</p>')
    own = [concern for concern in decide.concerns(note["approval_id"]) if concern["person"] == viewer]
    for concern in own:
        reply = (f"{escape(approval['owner'])} answered: {escape(concern['answer'])}" if concern["answer"] else
                 f"Your pay stays as it is until {escape(approval['owner'])} has answered.")
        st.html(f'<div class="says"><b>You raised a concern on {on(concern["raised_on"])}</b>'
                f'<p>{escape(concern["text"])}</p><p><b>{reply}</b></p></div>')
    if decide.is_on_hold(approval) and all(concern["answer"] for concern in own):
        st.html('<div class="says"><b>This is on hold</b><p>A colleague raised a concern. '
                f'Pay stays as it is until {escape(approval["owner"])} has answered.</p></div>')
    if decide.can_object(approval, viewer):
        with st.container(key=f"plan-object-{note['id']}"):
            text = st.text_area(f"Is this a problem for you? Tell {plain(approval['owner'].split()[0])} why.", key=f"concern-{note['id']}")
            if st.button("Raise a concern", key=f"object-{note['id']}", type="primary"):
                if text.strip():
                    carry_out(decide.raise_concern, approval, viewer, text,
                              said="Your concern is sent. Your pay stays as it is for now.")
                st.error("Write a few words first.")
            st.caption(plain(f"Your pay stays as it is until {approval['owner']} has answered."))


def pick_group(groups, wanted):
    """Show the groups as tabs."""
    options = list(groups)
    before = st.session_state.get("group")
    start = next((name for name in options if any(a["id"] == wanted for a in groups[name])), before if before in options else options[0])
    with st.container(key="tabs-groups"):
        # The counts are part of the key, because browsers cache the labels.
        st.session_state.group = st.radio(
            "Show", options, options.index(start), format_func=lambda name: f"{name} ({len(groups[name])})", horizontal=True,
            label_visibility="collapsed", key=f"group-{viewer}-{start if wanted else ''}-{[(name, len(groups[name])) for name in options]}")
    return st.session_state.group


def pick_one(group, items, wanted):
    """Show the list of approvals."""
    def line(approval):
        if group == "Messages":
            return f"From {plain(mail[approval['id']]['sent_by'])}, {on(mail[approval['id']]['sent_on'])}"
        words = state(approval)
        cost = f" · {plain(money(approval['money']))}" if approval["money"] else ""
        return f":{COLOURS[STATES[words][0]]}[{words}]{cost}"

    ids = [item["id"] for item in items]
    with st.container(key="list-approvals"):
        picked = st.radio("Choose one", ids, ids.index(wanted) if wanted in ids else 0, label_visibility="collapsed", width="stretch",
                          format_func=lambda id: plain(approvals[id]["title"]), captions=[line(item) for item in items],
                          key=f"pick-{viewer}-{group}-{wanted}-{hash(tuple(ids))}")
    return approvals[picked]


result = scan.last_scan()
if not result:
    page_head("My decisions")
    nothing_yet()
    st.stop()

approvals = {a["id"]: a for a in result["approvals"]}
mine = sorted((a for a in approvals.values() if a["owner"] == viewer), key=lambda a: -a["money"])
to_decide = [a for a in mine if decide.is_waiting(a)]
mail = {}
for one in decide.notes_for(viewer):            # latest note per approval
    mail.setdefault(one["approval_id"], one)
groups = {
    "To decide": to_decide, "Messages": [approvals[id] for id in mail if id in approvals],
    "Ending soon": [a for a in mine if decide.ends_soon(a)],
    "Decided": [a for a in mine if database.decision(a["id"]) and a not in to_decide]}
groups = {name: items for name, items in groups.items() if items}

if to_decide:
    count = len(to_decide)
    page_head(f"{first_name}, {many(count, 'temporary approval')} need{'s' * (count == 1)} your decision",
              f"{'It' if count == 1 else 'They'} went on after the agreed end, or never got one. Nothing changes until you decide.")
elif "Messages" in groups:
    page_head(f"{first_name}, you have {many(len(groups['Messages']), 'message')}", "Someone made a decision that affects you.")
else:
    page_head("My decisions")
    if not groups or list(groups) == ["Decided"]:
        others = len({a["owner"] for a in approvals.values() if decide.is_waiting(a)})
        empty("task_alt", f"Nothing needs your decision, {first_name}",
              "The agent asks you when something that you approved goes on after its end date."
              + f" Right now, {many(others, 'colleague')} {'has' if others == 1 else 'have'} something to decide. To see their pages, "
                "choose a name with a number under “Viewing as”." * bool(others))
if groups:
    wanted = st.session_state.pop("open_approval", None)        # set by links from other pages
    group = pick_group(groups, wanted)
    left, right = st.columns([1, 2.15], gap="small")
    with left:
        item = pick_one(group, groups[group], wanted)
    with right, st.container(border=True, key=f"card-{item['id']}"):
        if group == "Messages":
            received(mail[item["id"]], item)
        else:
            card(item, viewer)
            if group == "Decided":
                decided(item)
            else:
                ask(item)
