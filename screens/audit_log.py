"""Page with the audit log."""
from datetime import datetime
from html import escape

import streamlit as st

from agent import database, scan, upload
from screens.common import empty, face, how_many, icon, page_head, table

FIRST = 50          # rows shown at first

lines = database.history_for(st.session_state.viewer, (scan.last_scan() or {"approvals": []})["approvals"])
page_head("Audit log", "Every step by the agent and by people. Nobody can change these lines. You see those about your own approvals "
                       "and your team's.")
if not lines:
    empty("history", "Nothing has happened yet", "Every scan and every decision leaves a line here.")
    st.stop()

with st.container(border=True, key="card-log"):
    by_word, by_person = st.columns([1.5, 1], gap="small")
    words = by_word.text_input("Search", placeholder="A name, a customer or a step", icon=":material/search:").lower().split()
    people = by_person.multiselect("Who", list(dict.fromkeys(line["who"] for line in lines)), placeholder="Everyone")
    shown = [line for line in lines if (not people or line["who"] in people)
             and all(word in f"{line['who']} {line['what']}".lower() for word in words)]
    if not shown:
        empty("filter_alt_off", "Nothing fits these filters", "Take one of them out to see more.")
        st.stop()
    some = shown if st.session_state.get("whole_log") else shown[:FIRST]
    robot = f'<span class="face">{icon("smart_toy")}</span>'
    table(["When", "Who", "What"], [
        (f"{datetime.fromisoformat(line['at']):%d %b %Y, %H:%M}",
         f'<span class="who">{robot if line["who"] == "Agent" else face(line["who"])}{escape(line["who"])}</span>', escape(line["what"]))
        for line in some], "history")
    with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center"):
        st.html(f'<p class="quiet small">{how_many(len(some), len(lines), "line")}</p>')
        if len(some) < len(shown):
            st.toggle("Show all", key="whole_log")
        st.download_button("Download as CSV", upload.for_excel(
            [{"when": line["at"], "who": line["who"], "what": line["what"]} for line in shown], ["when", "who", "what"]),
            "audit_log.csv", "text/csv", icon=":material/download:", on_click="ignore")
