"""Dashboard with costs, open approvals and next steps."""
from datetime import date, timedelta
from html import escape

import altair as alt
import pandas as pd
import streamlit as st

from agent import company, costs, database, decide, jobs, scan, systems
from agent.company import money
from agent.terms import END, PAST, many
from screens.common import card_head, empty, face, icon, nothing_yet, page_head, plain, scan_dialog, state_chip

INK, QUIET, GRID, LATE, AGREED = "#16233f", "#5a6780", "#e6ebf3", "#c0272d", "#b4bfd0"
# Chart colors, checked for color blindness.
KINDS = {"customer discount": ("Discounts", "#257de0"), "extra pay": ("Extra pay", "#f47230"), "free service": ("Free services", "#00b894")}
AXIS = {"labelFontSize": 12, "labelColor": QUIET, "domain": False, "ticks": False, "title": None}

viewer = st.session_state.viewer
today = company.today()
result = scan.last_scan()
if not result:
    page_head("Dashboard")
    nothing_yet()
    st.stop()

approvals = [a for a in result["approvals"] if company.may_see(viewer, a["owner"])]
waiting = [a for a in approvals if decide.is_waiting(a)]


def cards():
    """Show the key figures."""
    decided = [a for a in approvals if (made := database.decision(a["id"])) and made["choice"] == END and not decide.is_on_hold(a)]
    saved = sum(a["per_month"] for a in decided)
    logins = [a for a in waiting if a["kind"] == "system access"]
    outside = sum(any("outside the company" in risk for risk in a["risks"]) for a in logins)
    whose = ("that should have ended" if not outside else "for someone outside the company" if len(logins) == 1 else
             f"{outside} of them for someone outside the company")
    numbers = [
        ("payments", "late", "Cost so far", money(sum(a["money"] for a in approvals)), "given away or paid after the agreed end"),
        ("trending_up", "warn", "Still running", money(sum(a["per_month"] for a in waiting)),
         "a month, until somebody decides" if not saved else f"a month. {money(saved)} a month stops after decisions"),
        ("rule", "soon", "To decide", str(len(waiting)), f"of {many(len(approvals), 'approval')}"),
        ("key", "calm", "Open logins", str(len(logins)), whose),
    ]
    st.html('<div class="kpis">' + "".join(
        f'<div class="kpi"><span class="sign {look}">{icon(sign)}</span><div><span class="label">{label}</span><b>{escape(number)}</b>'
        f"<small>{escape(meaning)}</small></div></div>" for sign, look, label, number, meaning in numbers) + "</div>")


def month_by_month():
    """Show the cost per month."""
    records, rows = systems.all_records(), []
    for a in approvals:
        if a["status"] == PAST and a["money"]:
            for paid in costs.charge_dates(date.fromisoformat(a["end"]) + timedelta(days=1), today, records[a["record_id"]].charge_day):
                rows.append({"month": paid.replace(day=1), "kind": KINDS[a["kind"]][0], "cost": a["per_month"]})
    if not rows:
        return
    table = pd.DataFrame(rows).groupby(["month", "kind"], as_index=False)["cost"].sum()
    table["month"], table["shown"] = pd.to_datetime(table["month"]), table["cost"].map(money)
    used = [(name, colour) for name, colour in KINDS.values() if name in set(table["kind"])]
    with st.container(border=True, key="card-months", height="stretch"):
        card_head("Cost each month", f"After the agreed end dates, in {company.currency()}")
        if len(used) > 1:
            st.html('<p class="key">' + "".join(f'<span style="--dot:{colour}">{name}</span>' for name, colour in used) + "</p>")
        st.altair_chart(alt.Chart(table).mark_bar(cornerRadiusTopLeft=2, cornerRadiusTopRight=2, stroke="#fff", strokeWidth=1).encode(
            x=alt.X("yearmonth(month):O", axis=alt.Axis(format="%b %Y", labelAngle=0, labelOverlap="greedy", **AXIS),
                    scale=alt.Scale(paddingInner=0.35, paddingOuter=0.2)),
            y=alt.Y("sum(cost):Q", axis=alt.Axis(format="~s", labelExpr="datum.value ? datum.label : '0'", tickCount=4, gridColor=GRID, **AXIS)),
            color=alt.Color("kind:N", scale=alt.Scale(domain=[n for n, _ in used], range=[c for _, c in used]), legend=None),
            order=alt.Order("kind:N"),
            tooltip=[alt.Tooltip("yearmonth(month):T", title="Month", format="%B %Y"), alt.Tooltip("kind:N", title="Kind"),
                     alt.Tooltip("shown:N", title="Cost")],
        ).properties(height=236).configure_view(strokeWidth=0), width="stretch")


def who_decides():
    """Show the people with open decisions."""
    owners = {}
    for a in waiting:
        owners.setdefault(a["owner"], []).append(a)
    each_month = {name: sum(a["per_month"] for a in theirs) for name, theirs in owners.items()}
    rows = "".join(
        f'<li>{face(name)}<div><b>{escape(name)}</b><small>{escape(company.staff()[name]["role"])}</small></div><div class="right">'
        f'<b>{many(len(owners[name]), "decision")}</b><small>{money(cost) + " a month" if cost else "no monthly cost"}</small></div></li>'
        for name, cost in sorted(each_month.items(), key=lambda pair: -pair[1]))
    with st.container(border=True, key="card-owners", height="stretch"):
        card_head("Who has to decide", "The most expensive first")
        st.html(f'<ul class="people">{rows}</ul>' if rows else '<p class="quiet">Nobody. Everything is decided.</p>')


def timeline(late):
    """Show the agreed and the actual duration of each approval."""
    kinds = {"customer discount": "discount", "system access": "login", "extra pay": "", "free service": "free service"}
    rows = []
    for a in late:
        end = date.fromisoformat(a["end"])
        name = f"{a['given_to'].split(' (')[0]} {kinds.get(a['kind'], '')}".strip()
        shared = {"name": name, "ended": f"{end:%d %b %Y}", "too_long": costs.how_long(end, today), "days": (today - end).days,
                  "cost": money(a["money"]) if a["money"] else "No direct cost, but a risk"}
        rows += [shared | {"part": "Agreed time", "start": a["approved_on"], "stop": a["end"]},
                 shared | {"part": "Past the agreed end", "start": a["end"], "stop": today.isoformat()}]
    table = pd.DataFrame(rows).astype({"start": "datetime64[ns]", "stop": "datetime64[ns]"})
    first = table["start"].min()
    years = first.year < today.year - 1
    tooltip = [alt.Tooltip("name", title="Approval"), alt.Tooltip("ended", title="Should have ended"),
               alt.Tooltip("too_long", title="Too long by"), alt.Tooltip("cost", title="Cost since then")]
    base = alt.Chart(table).encode(tooltip=tooltip, y=alt.Y(
        "name:N", sort=alt.EncodingSortField("days", op="max", order="descending"),
        axis=alt.Axis(labelLimit=230, labelPadding=10, **AXIS | {"labelFontSize": 13, "labelColor": INK})))
    when = alt.X("start:T", scale=alt.Scale(domain=[(first - pd.Timedelta(days=12)).isoformat(), today.isoformat()]),
                 axis=alt.Axis(format="%Y" if years else "%b %Y", tickCount="year" if years else 6, grid=True, gridColor=GRID, labelOverlap="parity",
                               labelFlush=False, **AXIS))
    # Two layers, to leave a gap between the bars.
    agreed = base.transform_filter(alt.datum.part == "Agreed time").mark_bar(size=12, x2Offset=-1, color=AGREED).encode(x=when, x2="stop:T")
    after = base.transform_filter(alt.datum.part == "Past the agreed end").mark_bar(
        size=12, xOffset=1, cornerRadiusTopRight=3, cornerRadiusBottomRight=3, color=LATE).encode(x=when, x2="stop:T")
    label = base.transform_filter(alt.datum.part == "Past the agreed end").mark_text(
        align="left", dx=8, fontSize=13, color=INK).encode(x="stop:T", text="too_long:N")
    with st.container(border=True, key="card-timeline"):
        card_head("How long they went on after the agreed end")
        st.html(f'<p class="key"><span style="--dot:{AGREED}">Agreed time</span><span style="--dot:{LATE}">Past the agreed end</span></p>')
        st.altair_chart((agreed + after + label).properties(height=32 * len(late) + 30).configure_view(strokeWidth=0), width="stretch")


def next_up():
    """Show the most expensive open approvals."""
    shown = sorted(waiting, key=lambda a: -a["money"])[:5]
    if not shown:
        return
    with st.container(border=True, key="card-next"):
        card_head("Waiting for a decision", "The five that cost the most" if len(waiting) > 5 else "")
        rows = "".join(f"<tr><td>{escape(a['title'])}</td><td>{state_chip(a)}</td><td>{escape(a['owner'])}</td>"
                       f"<td class='number'>{money(a['money']) if a['money'] else '–'}</td></tr>" for a in shown)
        st.html('<div class="wide"><table class="log"><tr><th>Approval</th><th>State</th><th>Decides</th><th class="number">Cost so far</th></tr>'
                f"{rows}</table></div>")
        with st.container(horizontal=True):
            st.page_link("screens/approvals.py", label="See all approvals", icon=":material/arrow_forward:")
            if any(a["owner"] == viewer for a in waiting):
                st.page_link("screens/decisions.py", label="Go to my decisions", icon=":material/arrow_forward:")


whole_company = len(approvals) == len(result["approvals"])
with st.container(horizontal=True, horizontal_alignment="distribute", vertical_alignment="center", key="title-row"):
    page_head("Dashboard", f"All temporary approvals at {result['company']}." if whole_company else
              "The temporary approvals that you and your team are responsible for.")
    with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", width="content"):
        st.html(f'<p class="quiet small last-scan">{icon("done_all")} Last scan: {many(result["messages_read"], "message")} '
                f'in {result["seconds"]} seconds</p>')
        if st.button("Scan again", icon=":material/refresh:", disabled=bool(jobs.running()), key="scan-again"):
            scan_dialog()

if (job := jobs.last()) and job.problem:
    st.error(plain(job.problem))
if not approvals:
    empty("verified_user", "Nothing to show here", "You and your team have no temporary approvals. People only see their own and those of "
          "the people they lead.")
    st.stop()

cards()
left, right = st.columns([1.9, 1], gap="small")
with left:
    month_by_month()
with right:
    who_decides()
if late := [a for a in approvals if a["status"] == PAST and a["end"]]:
    timeline(late)
next_up()
