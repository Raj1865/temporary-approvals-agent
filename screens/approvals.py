"""Page with all approvals and filters."""
import pandas as pd
import streamlit as st

from agent import company, decide, scan, upload
from screens.common import STATES, card, empty, how_many, nothing_yet, on_its_own, page_head, state

SHADES = {"late": "#f9cfcc", "warn": "#ffe2a8", "soon": "#cfe0fb", "good": "#c4ebd6", "calm": "#dfe4ed"}
viewer = st.session_state.viewer
sign = company.currency()


def close_details():
    """Reset the table selection."""
    st.session_state.table_number = st.session_state.get("table_number", 0) + 1


@st.dialog("Details", width="large", on_dismiss=close_details)
@on_its_own
def details(approval):
    card(approval, viewer)
    if approval["owner"] == viewer and (decide.is_waiting(approval) or decide.ends_soon(approval)):
        if st.button("Decide about this", type="primary", icon=":material/rule:"):
            close_details()
            st.session_state.open_approval = approval["id"]
            st.switch_page("screens/decisions.py")


def filtered(approvals):
    """Show the filters and return the matching approvals."""
    states = {a["id"]: state(a) for a in approvals}
    search, by_state, by_kind, by_owner = st.columns([1.5, 1, 1, 1], gap="small")
    words = search.text_input("Search", placeholder="Customer, person or system", icon=":material/search:").lower().split()
    wanted = (
        by_state.multiselect("State", [name for name in STATES if name in states.values()], placeholder="All"),
        by_kind.multiselect("Kind", sorted({a["kind"] for a in approvals}), format_func=str.capitalize, placeholder="All"),
        by_owner.multiselect("Who decides", sorted({a["owner"] for a in approvals}), placeholder="Everyone"))
    return [a for a in approvals
            if all(word in f"{a['title']} {a['given_to']} {a['what']} {a['owner']} {' '.join(a['people'])}".lower() for word in words)
            and all(not some or one in some for some, one in zip(wanted, (states[a["id"]], a["kind"], a["owner"])))]


def as_table(shown):
    return pd.DataFrame([{
        "Approval": a["title"], "State": [state(a)], "Kind": a["kind"].capitalize(), "Who decides": a["owner"],
        "Agreed end": pd.Timestamp(a["end"]) if a["end"] else None,
        f"Cost so far ({sign})": a["money"] or None, f"Each month ({sign})": (state(a) != "Ended" and a["per_month"]) or None} for a in shown])


def for_download(shown):
    rows = [{"approval": a["title"], "state": state(a), "kind": a["kind"], "who_decides": a["owner"], "approved_by": a["approver"],
             "approved_on": a["approved_on"], "agreed_end": a["end"], "cost_so_far": a["money"], "each_month": a["per_month"],
             "what_was_agreed": a["quote"]} for a in shown]
    return upload.for_excel(rows, list(rows[0]))


result = scan.last_scan()
if not result:
    page_head("Approvals")
    nothing_yet()
    st.stop()
approvals = [a for a in result["approvals"] if company.may_see(viewer, a["owner"])]
page_head("Approvals", "Tick a row to see the evidence. People only see their own approvals and those of the people they lead.")
if not approvals:
    empty("verified_user", "Nothing to show here", "You and your team have no temporary approvals.")
    st.stop()

with st.container(border=True, key="card-table"):
    order = list(STATES)
    shown = sorted(filtered(approvals), key=lambda a: (order.index(state(a)), -a["money"], a["title"]))
    if not shown:
        empty("filter_alt_off", "Nothing fits these filters", "Take one of them out to see more.")
        st.stop()
    number, date, text = st.column_config.NumberColumn, st.column_config.DateColumn, st.column_config.TextColumn
    picked = st.dataframe(
        as_table(shown), hide_index=True, width="stretch", height="content", row_height=38, placeholder="–", on_select="rerun",
        selection_mode="single-row", key=f"list-{st.session_state.get('table_number', 0)}", column_config={
            "Approval": text(width=320), "Kind": text(width=130), "Who decides": text(width=130),
            "State": st.column_config.MultiselectColumn(options=order, color=[SHADES[look] for look, _ in STATES.values()], width=125),
            "Agreed end": date(format="D MMM YYYY", width=100),
            f"Cost so far ({sign})": number(format="localized", width=100), f"Each month ({sign})": number(format="localized", width=105)})
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.html(f'<p class="quiet small">{how_many(len(shown), len(approvals), "approval")}</p>')
        st.download_button("Download as CSV", for_download(shown), "approvals.csv", "text/csv", icon=":material/download:", on_click="ignore")
for row in picked.selection.rows[:1]:
    if row < len(shown):
        details(shown[row])
