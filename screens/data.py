"""Page for company data: upload, download and editing."""
from html import escape

import pandas as pd
import streamlit as st

from agent import ai, ask, company, database, decide, jobs, scan, settings, upload
from agent.terms import many
from screens.common import ai_note, card_head, chip, chosen_ai, empty, icon, on_its_own, page_head, plain

DEMO, MINE = settings.DEMO, settings.MINE
SIGNS = {"staff": "badge", "messages": "mail", "groups": "groups", "billing": "receipt_long", "access": "key", "payroll": "payments",
         "services": "redeem", "rules": "gavel"}
TITLES = {name: table.title for name, table in upload.TABLES.items()} | {"rules": upload.RULES.title}
ABOUT = {name: table.about for name, table in upload.TABLES.items()} | {"rules": upload.RULES.about}
EXCEL = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
is_demo = settings.here() == DEMO
# Lock the data while a scan is running.
reads = jobs.running().place if jobs.running() else None
busy = reads == MINE


def open_place(place):
    st.session_state.company = place.name
    upload.open_first(place)
    st.rerun()


def done(words):
    """Show a message and reload after a change."""
    jobs.forget(MINE)
    st.session_state.said = words
    st.rerun()


def as_frame(place, name):
    """Return a table as DataFrame. Private messages of the demo are hidden."""
    rows = upload.rows(place, name)
    if name == "messages" and place == DEMO:
        agreed = upload.profile(place)["agreed_sources"]
        rows = [row if row["place"] in agreed else row | {"subject": "(private)", "text": "The agent leaves this message alone."} for row in rows]
    return pd.DataFrame(rows, columns=[column.name for column in upload.TABLES[name].columns], dtype=str)


def download(place, name):
    """Show the download menu."""
    with st.popover("Download the files", icon=":material/download:"):
        st.download_button("One Excel file", lambda: upload.as_excel(place), f"{name}.xlsx", EXCEL, key=f"{name}-excel",
                           icon=":material/table_view:", on_click="ignore", width="stretch")
        st.download_button("CSV and text files", lambda: upload.as_zip(place), f"{name}.zip", "application/zip", key=f"{name}-zip",
                           icon=":material/folder_zip:", on_click="ignore", width="stretch")


# --- Companies ---

def companies():
    """Show the demo and the uploaded company."""
    left, right = st.columns(2, gap="small")
    with left, st.container(border=True, key="card-demo", height="stretch"):
        people, messages = len(upload.rows(DEMO, "staff")), len(upload.rows(DEMO, "messages"))
        st.html(f'<div class="head"><div><h3>{icon("science")} Demo company</h3>'
                f'<p>{escape(upload.profile(DEMO)["name"])}: {people} people and {messages} messages, all made up. A finished scan is '
                f'included.</p></div>{chip("Open", "good", "check") if is_demo else ""}</div>')
        with st.container(horizontal=True):
            if is_demo:
                if st.button("Start the demo again", icon=":material/restart_alt:", disabled=reads == DEMO):
                    start_again()
            elif st.button("Open the demo", icon=":material/login:"):
                open_place(DEMO)
            download(DEMO, "demo_company")
    with right, st.container(border=True, key="card-mine", height="stretch"):
        name, started = upload.profile(MINE).get("name"), upload.anything_there()
        words = (f"{name}: {many(len(upload.rows(MINE, 'staff')), 'person').replace('persons', 'people')} and "
                 f"{many(len(upload.rows(MINE, 'messages')), 'message')}." if name
                 else "The first files are here. The last step on this page says what is still missing." if started
                 else "Upload your own files, or begin with a small sample.")
        st.html(f'<div class="head"><div><h3>{icon("domain")} Your company</h3><p>{escape(words)} The files stay on this computer.</p></div>'
                f'{"" if is_demo else chip("Open", "good", "check")}</div>')
        with st.container(horizontal=True):
            if is_demo and st.button("Open your company" if name else "Set up your company", type="primary", icon=":material/login:"):
                open_place(MINE)
            if name:
                download(MINE, "my_company")
            if (name or started) and st.button("Delete my data", icon=":material/delete:", disabled=busy):
                delete_all()


@st.dialog("Start the demo again?")
@on_its_own
def start_again():
    st.write("This clears all decisions, notes and concerns in the demo. The last scan stays, and so does your own company.")
    if st.button("Clear them", type="primary"):
        database.reset()
        decide.start((scan.last_scan() or {"approvals": []})["approvals"])
        st.session_state.said = "The demo starts again."
        st.rerun()


@st.dialog("Delete your data?")
@on_its_own
def delete_all():
    st.write("This deletes your files, the last scan, all decisions and the audit log of your company from this computer. "
             "It cannot be undone. The demo stays.")
    if st.button("Delete everything", type="primary", icon=":material/delete:"):
        try:
            upload.remove_everything()
        except OSError:
            st.error("The agent is still working with these files. Wait a moment, then try again.")
            return
        ask.forget(MINE)
        for name in ("viewer", "started", "reports", "talk_id"):
            st.session_state.pop(name, None)
        st.session_state.company = DEMO.name
        done("Your data is deleted.")


# --- Demo ---

def look_at_the_demo():
    with st.container(border=True, key="card-tables"):
        card_head(f"The files of {upload.profile(DEMO)['name']}", "These are the same tables that you can upload for your own company.")
        for tab, name in zip(st.tabs(list(TITLES.values())), TITLES):
            with tab:
                st.html(f'<p class="quiet">{escape(ABOUT[name])}</p>')
                if name == "rules":
                    for text in upload.documents(DEMO).values():
                        title, _, rest = text.partition("\n")
                        with st.expander(plain(title.strip("# "))):
                            st.html(f'<p class="letter">{escape(rest.strip())}</p>')
                else:
                    st.dataframe(as_frame(DEMO, name), hide_index=True, width="stretch", height=390)


# --- Own company ---

def get_samples():
    with st.container(border=True, key="card-step-1", height="stretch"):
        card_head("1. Get the sample files", "They show the right form, with a few example rows, and explain every column.")
        st.download_button("Sample as one Excel file", lambda: upload.as_excel(settings.SAMPLE), "sample_company.xlsx", EXCEL,
                           icon=":material/table_view:", on_click="ignore", key="sample-excel", width="stretch")
        st.download_button("Sample as CSV and text files", lambda: upload.as_zip(settings.SAMPLE), "sample_files.zip", "application/zip",
                           icon=":material/folder_zip:", on_click="ignore", key="sample-zip", width="stretch")
        if st.button("Fill in the sample company for me", icon=":material/auto_fix_high:", width="stretch",
                     disabled=busy or upload.anything_there(),
                     help="A small coffee company with nine messages. It only works as long as you have no files of your own here."):
            upload.fill_in_the_sample()
            upload.open_first(MINE)
            st.session_state.reports = []
            done("The sample company is ready. Now you can start a scan.")


def send_files():
    with st.container(border=True, key="card-step-2", height="stretch"):
        card_head("2. Upload your files", "Excel or CSV for tables, TXT or MD for rules, or everything in one Excel or ZIP file. The agent sees "
                                          "by the columns what a table is. Each file can have up to 50 MB.")
        add = bool(upload.rows(MINE, "messages")) and st.checkbox(
            "Keep the messages that are already here, and add the new ones", key="add-messages",
            help="Without this, a new file takes the place of the old one. The same message is never added twice.")
        number = st.session_state.get("upload_number", 0)
        files = st.file_uploader("Your files", ["xlsx", "xlsm", "xls", "csv", "txt", "md", "json", "zip"], accept_multiple_files=True,
                                 disabled=busy, key=f"files-{number}", label_visibility="collapsed")
        if files:
            st.session_state.reports = upload.receive_all([(file.name, file.getvalue()) for file in files], add)
            st.session_state.upload_number = number + 1             # reset the uploader
            jobs.forget(MINE)
            st.rerun()
        what_came_in(st.session_state.get("reports", []))


def what_came_in(reports):
    """Show the upload results, errors first."""
    rows = "".join(f'<li>{icon("error")}<div><b>{escape(report.file)}</b><small>Not saved. Please correct this and upload the file again:</small>'
                   + "".join(f"<p>{escape(line)}</p>" for line in report.problems) + "</div></li>" for report in reports if report.problems)
    saved = "".join(chip(report.saved, "good", "check") for report in reports if report.saved)
    notes = "".join(f'<p class="quiet small">{escape(report.file)}: {escape(line)}</p>' for report in reports for line in report.notes)
    if rows:
        st.html(f'<ul class="reports">{rows}</ul>')
    if saved or notes:
        st.html(f'<p class="saved"><b>Saved</b>{saved}</p>' * bool(saved) + notes)


def what_is_there():
    """Show the tables with row counts, sample files and an edit button."""
    with st.container(border=True, key="card-step-3"):
        card_head("3. Check what the agent has", "You can also correct a table here, or fill it in by hand.")
        rules = upload.documents(MINE)
        for name, title in TITLES.items():
            count = len(rules) if name == "rules" else len(upload.rows(MINE, name))
            needed = name != "rules" and upload.TABLES[name].needed
            sample = upload.is_sample(name)
            words = many(count, "sample " * sample + ("document" if name == "rules" else "row"))
            there = chip(words, "soon" if sample else "good", "check") if count else (
                chip("Needed", "late") if needed else chip("Optional", "calm"))
            with st.container(horizontal=True, vertical_alignment="center", key=f"row-{name}"):
                st.html(f'<div class="file"><span class="sign soon">{icon(SIGNS[name])}</span><div><b>{escape(title)}</b>'
                        f"<small>{escape(ABOUT[name])}</small></div></div>")
                with st.container(horizontal=True, vertical_alignment="center", horizontal_alignment="right", width="content"):
                    st.html(there)
                    download_sample(name)
                    if st.button("Edit", key=f"edit-{name}", icon=":material/edit:", disabled=busy):
                        st.dialog(title, width="large", icon=f":material/{SIGNS[name]}:")(edit_rules if name == "rules" else edit_table)(name)


def download_sample(name):
    st.download_button("Sample file", lambda: upload.as_excel(settings.SAMPLE, name), f"{name}.xlsx", EXCEL, key=f"sample-{name}",
                       icon=":material/download:", on_click="ignore", help=f"Download {name}.xlsx with example rows")


@on_its_own
def edit_table(name):
    table = upload.TABLES[name]
    st.html(f'<p class="quiet small">{escape(table.about)} Click a cell to change it, or the empty row at the end to add one.</p>')
    explained = {column.name: st.column_config.TextColumn(help=column.about + "." + " Can be empty." * (not column.needed),
                                                          width="large" if column.name == "text" else None) for column in table.columns}
    frame = st.data_editor(as_frame(MINE, name), num_rows="dynamic", hide_index=True, width="stretch", height=360,
                           column_config=explained, key=f"rows-{name}")
    with st.container(horizontal=True):
        save = st.button("Save", type="primary", icon=":material/save:")
        remove = bool(upload.rows(MINE, name)) and st.button("Remove this table", icon=":material/delete:")
    if save:
        rows = frame.astype(object).where(frame.notna(), "").astype(str).to_dict("records")
        clean, problems = upload.check(name, rows)
        if problems:
            st.error("Nothing is saved yet.  \n" + "  \n".join(map(plain, problems)))
            return
        upload.save(name, clean)
        done(f"{table.title}: {many(len(clean), 'row')} saved.")
    if remove:
        upload.remove(name)
        done(f"The table “{table.title}” is removed.")


@on_its_own
def edit_rules(_):
    documents, new = upload.documents(MINE), "Write a new one"
    st.html('<p class="quiet small">Begin with a title such as “# House rules”, and put “## ” in front of the heading of each rule. For a '
            "contract, put the word “contract” and the name of the customer in the title.</p>")
    name = st.selectbox("Document", [*documents, new])
    text = st.text_area("Text", documents.get(name, "# House rules\n\n## Discounts\nCustomers are told in writing at least 30 days before "
                                              "a discount ends.\n"), height=300, key=f"rule-{name}")
    with st.container(horizontal=True):
        save = st.button("Save", type="primary", icon=":material/save:")
        remove = name != new and st.button("Remove this document", icon=":material/delete:")
    if save:
        title = text.strip().partition("\n")[0].strip("# ") or "rules"
        if name == new and upload.has_rules_called(title):
            st.error(plain(f"There is already a document called “{title}”. To change it, choose it above. Or give the new one another title."))
            return
        report = upload.receive(f"{title if name == new else name}.md", text.encode())[0]
        if report.problems:
            st.error(plain(" ".join(report.problems)))
            return
        done("The rules are saved.")
    if remove:
        upload.remove(name)
        done("The document is removed.")


def settings_card():
    known, places = upload.profile(MINE), upload.places(MINE)
    with st.container(border=True, key="card-step-4", height="stretch"):
        card_head("4. Settings", "The agent uses the name in its notes to customers and staff.")
        # The saved values are part of the keys, so that the fields update after an upload.
        name = st.text_input("Name of your company", known.get("name", ""), max_chars=80, disabled=busy, key=f"name-{known.get('name')}")
        sign = st.text_input("Currency sign", known.get("currency", "$"), max_chars=upload.LONGEST_CURRENCY, width=130, disabled=busy,
                             key=f"sign-{known.get('currency')}", help="For example $, €, £, ₹ or CHF")
        agreed = st.pills("Places that the agent may read", list(places), selection_mode="multi", default=known.get("agreed_sources", []),
                          format_func=lambda place: f"{plain(place)} ({places[place]})", disabled=busy,
                          key=f"places-{known.get('agreed_sources')}") if places else []
        if places:
            st.caption("The agent never looks at messages from the other places. Leave out everything that people did not agree to share.")
        changes = {"name": name.strip(), "currency": sign.strip() or "$"}
        if changes != {"name": known.get("name", ""), "currency": known.get("currency", "$")} or {*agreed} != {*known.get("agreed_sources", [])}:
            if st.button("Save the settings", type="primary", icon=":material/save:", disabled=busy):
                upload.set_profile(**changes)
                upload.choose_places([place for place in places if place in agreed])
                done("The settings are saved.")


def start_card():
    """Show the scan button, or what is missing."""
    with st.container(border=True, key="card-step-5", height="stretch"):
        card_head("5. Let the agent read")
        still = upload.missing(MINE)
        if still:
            st.html('<p class="quiet">This is still missing:</p><ul class="effects">' + "".join(f"<li>{escape(one)}</li>" for one in still) + "</ul>")
            return
        if hints := upload.hints(MINE):
            with st.expander(f"Please check {many(len(hints), 'thing')}", icon=":material/lightbulb:"):
                st.html('<ul class="effects">' + "".join(f"<li>{escape(one)}</li>" for one in hints) + "</ul>")
        result, job = scan.last_scan(), jobs.last()
        if busy:
            empty("hourglass_top", "The agent is reading", "The menu shows how far it is. You can go on working in the demo.")
            return
        if job and job.problem:
            st.error(plain(job.problem))
        messages, left_alone = company.messages()
        st.html(f'<p>{icon("task_alt")} <b>{"The scan is up to date." if result else "Everything is there."}</b> '
                f"{many(len(messages), 'message')} to read, and {many(left_alone, 'private one')} to leave alone.</p>")
        if result:
            st.page_link("screens/dashboard.py", label=f"See the {many(len(result['approvals']), 'approval')} that it found",
                         icon=":material/arrow_forward:")
        ai_note("Read by")
        if st.button("Scan again" if result else "Start the scan", type="secondary" if result else "primary", icon=":material/play_arrow:",
                     disabled=bool(reads)):
            try:
                jobs.start(chosen_ai())
            except ai.AIProblem as problem:
                st.error(plain(problem))
                return
            st.rerun()
        st.caption("The next scan only reads new messages, and checks all approvals again." if result else
                   f"This takes {jobs.how_long()}. You can go on working in the meantime.")


page_head("Company data", "Explore the demo, or bring the data of your own company. This page is for the person who looks after the agent.")
companies()
if is_demo:
    look_at_the_demo()
else:
    left, right = st.columns([1, 1.6], gap="small")
    with left:
        get_samples()
    with right:
        send_files()
    what_is_there()
    left, right = st.columns(2, gap="small")
    with left:
        settings_card()
    with right:
        start_card()
