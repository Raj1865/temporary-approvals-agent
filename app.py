"""Streamlit app. Run with "python -m streamlit run app.py"."""
from html import escape

import streamlit as st

from agent import company, decide, first_scan, jobs, scan, settings, upload
from agent.systems import day
from agent.terms import NEEDS_DECISION, many
from screens.common import chip, face, on_its_own, open_company, plain

LOOK = settings.PROJECT / "screens"
st.set_page_config(page_title="Temporary approvals", page_icon=str(LOOK / "icon.svg"), layout="wide")
st.html(LOOK / "style.css")
st.logo(LOOK / "logo.svg", size="large", icon_image=LOOK / "icon.svg")


# Close the menu on small screens.
CLOSE_THE_MENU = """<script>
window.closeTheMenu ??= (() => {
  const close = () => {
    if (innerWidth > 768) return;
    document.querySelector('[data-testid="stSidebar"][aria-expanded="true"] [data-testid="stSidebarCollapseButton"] button')?.click();
    // Do not store the collapsed state.
    setTimeout(() => Object.keys(localStorage).filter(key => key.startsWith("stSidebarCollapsed")).forEach(key => localStorage.removeItem(key)), 500);
  };
  addEventListener("click", event => event.target.closest('[data-testid="stSidebar"] [data-testid="stPageLink-NavLink"]') && close(), true);
  close();
  return close;
})();
</script>"""


def page(file, title, icon, **more):
    return st.Page(f"screens/{file}.py", title=title, icon=f":material/{icon}:", **more)


DATA, AI_MODEL = page("data", "Company data", "database"), page("ai_model", "AI model", "memory")
DECISIONS = page("decisions", "My decisions", "rule")
MENU = {
    "Work": [page("dashboard", "Dashboard", "space_dashboard", default=True), DECISIONS,
             page("approvals", "Approvals", "list_alt"), page("ask", "Ask", "forum")],
    "Control": [page("audit_log", "Audit log", "history"), page("how_it_works", "How it works", "account_tree")],
    "Setup": [DATA, AI_MODEL, page("try_message", "Test a message", "edit_note")],
}

# --- Company and user ---

if "company" not in st.session_state:
    st.session_state.company = upload.opens_first().name
open_company()
is_demo = settings.here() == settings.DEMO
if is_demo:
    first_scan.unpack()
missing = upload.missing(settings.here())
result = scan.last_scan() if not missing else None
approvals = result["approvals"] if result else []


def everyone():
    """Return the staff: head of the company, people with open tasks, then the rest."""
    open_ones = sorted((a for a in approvals if a["status"] in NEEDS_DECISION), key=lambda a: -a["money"])
    staff = company.staff()
    here = [name for name, row in staff.items() if not row["left_on"]]
    first = [*(name for name in here if not staff[name]["team_lead"]), *(a["owner"] for a in open_ones),
             *(person for a in open_ones for person in a["people"])]
    return list(dict.fromkeys([*(name for name in first if name in here), *here]))


def to_do(name):
    """Return the number of open tasks of a person."""
    told = {note["approval_id"] for note in decide.notes_for(name)}
    return sum(decide.is_waiting(a) if a["owner"] == name else a["id"] in told and decide.can_object(a, name) for a in approvals)


people = everyone() if not missing else []
waits_for = {name: to_do(name) for name in people}
if people and st.session_state.get("viewer") not in people:
    st.session_state.viewer = people[0]
if people and st.session_state.get("started") != settings.here().name:
    st.session_state.started = settings.here().name
    decide.start(approvals)             # start the decision workflows
    decide.finish_open_steps()          # resume interrupted steps


# --- Layout ---

@st.fragment(run_every=1)
@on_its_own
def progress():
    """Show the scan progress. Refreshes every second."""
    if not (job := jobs.running()):
        st.rerun()
    st.session_state.watched = job.started
    st.html(f'<p class="nav-group">Scan</p><p class="scanning">{escape(job.text)}</p>')
    st.progress(job.share)


def company_name(name):
    return upload.profile(settings.MINE if name == settings.MINE.name else settings.DEMO).get("name") or "Your company"


def pick_company():
    names = [settings.DEMO.name, settings.MINE.name]
    # The labels are part of the key, because browsers cache the options.
    chosen = st.selectbox("Company", names, names.index(settings.here().name), label_visibility="collapsed",
                          format_func=lambda name: company_name(name) + " (demo)" * (name == settings.DEMO.name),
                          key=f"company-{settings.here().name}-{company_name(settings.MINE.name)}")
    if chosen != settings.here().name:
        st.session_state.company = chosen
        upload.open_first(settings.MINE if chosen == settings.MINE.name else settings.DEMO)
        st.rerun()


def pick_viewer():
    # The counts are part of the key, for the same reason.
    st.session_state.viewer = st.selectbox(
        "Viewing as", people, people.index(st.session_state.viewer), key=f"viewer_list-{list(waits_for.values())}",
        format_func=lambda name: name + f" ({waits_for[name]} to do)" * bool(waits_for[name]), label_visibility="collapsed")
    st.html(f'<p class="role">{escape(company.staff()[st.session_state.viewer]["role"])}. Here you can look through '
            "anyone's eyes. In real use, people sign in and see only their own pages.</p>")


current = st.navigation([one for pages in MENU.values() for one in pages], position="hidden")
with st.sidebar:
    st.html('<p class="nav-group">Company</p>')
    pick_company()
    menu = st.container()               # filled after the user is selected
    if people:
        st.html('<p class="nav-group">Viewing as</p>')
        pick_viewer()
    if jobs.running():
        progress()
    st.html(CLOSE_THE_MENU, unsafe_allow_javascript=True)       # static script
who = st.session_state.viewer if people else ""
with menu:
    for group, pages in MENU.items():
        st.html(f'<p class="nav-group">{group}</p>')
        for one in pages:
            count = waits_for.get(who, 0) if one is DECISIONS else 0
            st.page_link(one, label=one.title + f" :red-badge[{count}]" * bool(count), width="stretch",
                         disabled=bool(missing) and one not in (DATA, AI_MODEL))

group = next(name for name, pages in MENU.items() if current in pages)
st.html(f'<div class="topbar"><div class="path">{group}<span>/</span><b>{escape(current.title)}</b></div><div class="now">'
        f'<b class="firm">{escape(company_name(settings.here().name))}</b>'
        + chip("Demo data" if is_demo else "Your data", "soon" if is_demo else "good")
        + (f'<span class="today">{day(company.today())}</span><span class="me">{face(who)}{escape(who)}</span>' if who else "")
        + "</div></div>")

# --- Page ---

job = jobs.last()
if job and job.found is not None and st.session_state.get("watched") == job.started:
    st.session_state.watched = None
    st.session_state.said = f"The scan is finished. It found {many(job.found, 'temporary approval')}."
if said := st.session_state.pop("said", None):
    st.toast(plain(said), icon=":material/check:")
if missing and current not in (DATA, AI_MODEL):
    st.switch_page(DATA)
current.run()
