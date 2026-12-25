"""Page for questions, with cited sources."""
import uuid
from html import escape

import streamlit as st

from agent import ai, ask, company, decide, scan
from screens.common import ai_note, as_html, chosen_ai, nothing_yet, page_head, plain

viewer = st.session_state.viewer
talk_id = st.session_state.setdefault("talk_id", uuid.uuid4().hex)
YOU, AGENT = ":material/person:", ":material/smart_toy:"


def show(turn):
    with st.chat_message("user", avatar=YOU):
        st.html(f"<p>{escape(turn['said'])}</p>")
    with st.chat_message("assistant", avatar=AGENT):
        st.html(as_html(turn["answer"]))
        if not turn["sure"]:
            st.html('<div class="says"><b>The agent could not prove all of this.</b>'
                    '<p>Please read the sources before you use it.</p></div>')
        if turn["sources"]:
            titles = " · ".join(f"{number} {source['title']}" for number, source in enumerate(turn["sources"], start=1))
            with st.expander(f"Sources: {plain(titles)}", icon=":material/library_books:"):
                st.html("".join(f'<div class="source"><b><span class="ref">{number}</span> {escape(source["title"])}</b>'
                                f'<span class="quiet">{escape(source["where"])}</span><p class="letter">{escape(source["text"])}</p></div>'
                                for number, source in enumerate(turn["sources"], start=1)))
        elif len(turn["searched"]) > 1:
            st.html(f'<p class="quiet">It searched twice, also for “{escape(turn["searched"][-1])}”</p>')


def examples():
    """Return example questions for the user."""
    mine = sorted((a for a in scan.last_scan()["approvals"] if company.may_see(viewer, a["owner"])), key=lambda a: -a["money"])
    if any(decide.is_waiting(a) and a["owner"] == viewer for a in mine):
        yield "What do I have to decide?"
    if mine and mine[0]["money"]:
        yield f"How much did we lose with {mine[0]['given_to']}?"
    if mine:
        yield f"What was agreed for {mine[-1]['given_to'].split(' (')[0]}?"
    yield "How long before a regular payment stops do staff have to be told?"
    if not mine:
        yield "How long do I have to raise a concern?"


earlier = ask.turns(viewer, talk_id) if scan.last_scan() else []
with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", key="title-row"):
    page_head("Ask", "Ask about approvals, messages and rules. The answers only use texts that you may read, and they name their sources.")
    if earlier and st.button("New conversation", icon=":material/add_comment:"):
        st.session_state.talk_id = uuid.uuid4().hex
        st.rerun()
if not scan.last_scan():
    nothing_yet()
    st.stop()

for one in earlier:
    show(one)
question = st.chat_input("Your question")
if not earlier and not question:
    with st.container(border=True, key="card-examples"):
        st.html('<div class="card-head"><h2>Try one of these</h2></div>')
        for number, example in enumerate(examples()):
            if st.button(plain(example), key=f"example-{number}", type="tertiary", icon=":material/chat_bubble:"):
                question = example
        ai_note("Answered by")

if question:
    with st.chat_message("user", avatar=YOU):
        st.html(f"<p>{escape(question)}</p>")
    with st.chat_message("assistant", avatar=AGENT):
        doing, words = st.empty(), st.empty()
        try:
            for kind, text in ask.ask(question, viewer, chosen_ai(), talk_id):
                if kind == "doing":
                    doing.caption(f"{text} …")
                else:
                    words.html(as_html(text) if text else "<p></p>")
        except ai.AIProblem as problem:
            st.error(plain(problem))
            st.stop()
    st.rerun()
