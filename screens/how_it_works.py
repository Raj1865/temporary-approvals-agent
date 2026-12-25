"""Page with the workflows, quality results and traces."""
import json
from datetime import date, datetime
from html import escape

import streamlit as st

from agent import ask, decide, scan, settings, trace
from agent.picture import draw
from agent.systems import day
from screens.common import card_head, empty, page_head, table

BUILT_WITH = [
    ("LangGraph", "The three workflows. It saves every step, so a decision can wait for months and nothing gets lost."),
    ("LangChain", "The AI agent with its tools, filled-in forms instead of free text, and the switch between a local AI and Claude."),
    ("Gen AI", "Reads messages, plans its own look-ups, writes answers, and checks each sentence of an answer against its source."),
    ("RAG with Qdrant", "The vector database finds messages, rules and contracts by meaning and by words. It leaves out what a person may not read."),
    ("MCP", "The open standard that connects the agent to billing, access and payroll. Without a confirmed decision, they refuse a change."),
    ("Safety", "Finds orders for an AI that are hidden in messages, gives the AI tools that only read, and hides personal data from an AI outside."),
    ("Tests", "Fixed questions with known answers show whether a change makes the agent better or worse."),
    ("Monitoring", "Records the steps, times, tokens and errors of the last runs, and never what a message says."),
]


def escaped(rows):
    return [[escape(str(cell)) for cell in row] for row in rows]


def last(what):
    """Summarize the last run of a workflow."""
    run = next((run for run in runs if run["run"].startswith(what)), None)
    if not run:
        return {}
    return {step: (f"{times} times, " if times > 1 else "") + (f"{seconds:.0f} s" if seconds >= 1 else "< 1 s")
            for step, (times, seconds) in trace.steps(run["run"]).items() if step}


runs = trace.runs()
page_head("How it works", "The agent works in small steps, and people decide.")
workflows, quality, last_runs, parts = st.tabs(["Workflows", "Quality", "Last runs", "Built with"])

with workflows:
    st.html('<p class="quiet">The pictures come from the running program, and the times from its last run.</p>')
    with st.container(border=True, key="card-scan"):
        card_head("1. A scan: from messages to a short list",
                  "The AI reads every message. For each approval that it finds, it looks things up in the company's systems and searches "
                  "later messages, rules and contracts. It remembers what it has read, so the next scan only reads what is new.")
        times = last("scan")
        st.graphviz_chart(draw(scan.whole_scan.compile(), times), width="content")
        st.html('<p class="quiet">This is inside “investigate”, once for each approval:</p>')
        st.graphviz_chart(draw(scan.one_approval.compile(), times), width="content")
    with st.container(border=True, key="card-decision"):
        waiting = sum(decide.is_waiting(a) or decide.ends_soon(a) for a in (scan.last_scan() or {"approvals": []})["approvals"])
        card_head("2. A decision: people are in charge",
                  "Every open approval has its own workflow. It stops at the red step and waits, for months if it has to. "
                  + (f"Right now, {waiting} are waiting, including some that end soon. " if waiting else "")
                  + "Only people move it on: the responsible person with a decision, or someone whose pay is affected with a concern.")
        st.graphviz_chart(draw(decide.workflow.compile(), last("decision"), people=["wait for people"]), width="content")
    with st.container(border=True, key="card-question"):
        card_head("3. A question: every sentence needs proof",
                  "The agent only searches texts that the person may read. Then it writes an answer and checks each sentence against its "
                  "source. If it finds nothing, it searches once more with other words, and then says so.")
        st.graphviz_chart(draw(ask.conversation, last("question")), width="content")

with quality:
    if settings.QUALITY.exists():
        measured = json.loads(settings.QUALITY.read_text(encoding="utf-8"))
        with st.container(border=True, key="card-quality"):
            card_head(f"Measured on {day(date.fromisoformat(measured['measured_on']))} with {measured['ai']}",
                      "Four made-up companies, and answers that were written by hand before the test. " + measured.get("first_try", ""))
            table(["What was tested", "Right", ""], [
                (escape(row["what"]), f"{row['right']} of {row['of']}",
                 f'<span class="bar"><span style="width:{100 * row["right"] / row["of"]:.0f}%"></span></span>')
                for part in measured["parts"].values() for row in part], "quality")

with last_runs:
    if runs:
        with st.container(border=True, key="card-runs"):
            card_head("The last runs", "Names, times and sizes. The agent never records what a message says.")
            table(["When", "What", "Questions to the AI", "Tools used", "Tokens", "Errors", "Time"], escaped(
                (f"{datetime.fromtimestamp(run['started']):%d %b, %H:%M}", run["run"].split()[0].capitalize(), run["questions"],
                 run["tools"], f"{(run['tokens_in'] or 0) + (run['tokens_out'] or 0):,}", run["problems"], f"{run['seconds']:.1f} s")
                for run in runs[:12]))
    else:
        empty("monitoring", "Nothing has run yet", "Every scan, decision and question leaves a line here.")

with parts, st.container(border=True, key="card-parts"):
    card_head("What it is built with")
    table(["Part", "What it does here"], [(f"<b>{escape(name)}</b>", escape(does)) for name, does in BUILT_WITH])
