"""Tests for uploads, separate companies and background scans."""
import io
import json
import threading
import zipfile

import pytest

from agent import ai, ask, company, database, first_scan, jobs, read, scan, search, settings, systems, trace, upload
from agent.terms import END
from tests.conftest import PreparedAI
from tests.test_agent import MAYA, NOTHING, approval, do, scanned, talk  # noqa: F401  (a fixture)

JONAS = "Jonas Weld"
STAFF = "name,email,role,team_lead,left_on\n"
CLARA = "Clara Benning,clara@x.example,Head,,\n"
BILLING = "customer,price_per_month,discount_percent,started_on\n"


@pytest.fixture
def sample():
    """Import the sample company."""
    upload.fill_in_the_sample()
    with settings.at(settings.MINE):
        yield


def columns(name):
    return [column.name for column in upload.TABLES[name].columns]


# --- Import and export ---

@pytest.mark.parametrize("place", ["SAMPLE", "DEMO"])
def test_downloaded_files_can_be_uploaded_again(place):
    place = getattr(settings, place)
    reports = upload.receive("all.zip", upload.as_zip(place))
    assert not any(report.problems + report.notes for report in reports)
    assert upload.missing(settings.MINE) == []
    for name in upload.TABLES:
        assert upload.rows(settings.MINE, name) == upload.rows(place, name)
    assert upload.documents(settings.MINE) == upload.documents(place)


@pytest.mark.parametrize("file, text, says", [
    ("staff.csv", "name,role\nClara Benning,Head", "a column is missing: email"),
    ("staff.csv", STAFF, "has no rows"),
    ("staff.csv", STAFF + "Clara Benning,clara,Head,,", "Row 2: “clara” is not an email address"),
    ("staff.csv", STAFF + CLARA + CLARA, "is there twice"),
    ("staff.csv", STAFF + CLARA + "Ben,ben@x.example,Help,Bob,", "Row 3: the team lead “Bob” is not on this list"),
    ("staff.csv", STAFF + "Ann,ann@x.example,Head,Ann,", "One person has to be the head"),
    ("staff.csv", STAFF + CLARA + "Ann,ann@x.example,Help,Ben,\nBen,ben@x.example,Help,Ann,", "leads people who also lead them"),
    ("billing.csv", BILLING + "Olive Bistro,lots,5,2024-01-01", "Row 2: “lots” in “price_per_month” is not a number"),
    ("billing.csv", BILLING + "Olive Bistro,100,120,2024-01-01", "between 0 and 100"),
    ("billing.csv", BILLING + "Olive Bistro,100,5,03/04/2026", "“03/04/2026” can mean two different days"),
    ("billing.csv", BILLING + "Olive Bistro,100,5,2026-02-31", "“2026-02-31” is not a date"),
    ("billing.csv", BILLING + ",100,5,2026-02-01", "Row 2: “customer” is empty"),
    ("messages.csv", "date,place,from,from_email,to,text\n2026-01-01,Mail,Ann,a@x.example,Ben,Yes, fine", "Row 2 has more fields"),
    ("messages.json", '{"messages": [1]}', "could not read this file"),
    ("colours.csv", "red,green\n1,2", "does not know this table. Its columns are: red, green"),
    ("photo.png", "x", "cannot read this kind of file"),
    ("all.zip", "x", "could not open this ZIP file"),
    ("rules.md", "  \n ", "has no text"),
    ("rules.txt", "long " * 2000, "too long for the AI"),
])
def test_a_mistake_is_explained_and_nothing_is_saved(file, text, says):
    [report] = upload.receive(file, text.encode())
    assert says in " ".join(report.problems) and not report.saved
    assert not settings.MINE.data.exists()


def test_a_good_file_in_a_zip_is_saved_although_another_one_is_wrong():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as folder:
        folder.writestr("staff.csv", STAFF + CLARA)
        folder.writestr("billing.csv", BILLING + "Olive Bistro,lots,5,2024-01-01")
        folder.writestr("/windows/outside.md", "# Rules\n## One\nA text")
        folder.writestr("../../ignored.md", "# Rules\n## One\nA text")
    good, wrong, outside = upload.receive("all.zip", data.getvalue())
    assert good.saved == "Staff: 1 row" and wrong.problems and outside.saved
    # Folders in the ZIP file are ignored.
    assert [*upload.documents(settings.MINE)] == ["outside"]
    assert not [path for path in settings.MINE.data.parent.rglob("*") if path.is_file() and settings.MINE.data not in path.parents]


@pytest.mark.parametrize("texts, days", [
    (["30/06/2026", "01/07/2026"], ["2026-06-30", "2026-07-01"]),               # the first date determines the format
    (["6/30/2026", "7/1/2026"], ["2026-06-30", "2026-07-01"]),
    (["2026-06-30 14:05", "30. June 2026", "30-Jun-26"], ["2026-06-30"] * 3),
    (["01.02.2026"], ["2026-02-01"]),                                           # dates with dots are always day first
])
def test_dates_can_be_written_as_in_your_country(texts, days):
    as_date = upload._dates(texts)
    assert [as_date(text) for text in texts] == [(day, "") for day in days]


@pytest.mark.parametrize("text, number", [
    ("$1,200.50", "1200.5"), ("1.200,50 €", "1200.5"), ("12,00,000", "1200000"), ("1.200", "1200"), ("0", "0"), ("-5", None), ("lots", None)])
def test_numbers_can_be_written_as_in_your_country(text, number):
    assert upload._number(text) == number


def test_other_names_for_columns_and_files_from_excel(sample):
    text = "Sent;Folder;Sender;Email;Receiver;Title;Body;Colour\n30.06.2026;Sales mailbox;Zoë;z@x.example;all staff;Hi;Hello;red\n"
    [report] = upload.receive("export.csv", text.encode("cp1252"))
    assert report.notes[0].startswith("The agent read “Sent” as “date”, “Folder” as “place”, ")
    assert report.notes[1:] == ["Not used: the column Colour."]
    assert upload.rows(settings.MINE, "messages") == [{"date": "2026-06-30", "place": "Sales mailbox", "from": "Zoë", "from_email": "z@x.example",
                                                       "to": company.EVERYONE, "subject": "Hi", "text": "Hello"}]


@pytest.mark.parametrize("text, table, row", [
    ("Client;Monthly bill;Discount;Since;Until\nHarbour Cafe;1.250,00 €;10 %;01.02.2026;", "billing",
     {"customer": "Harbour Cafe", "price_per_month": "1250", "discount_percent": "10", "started_on": "2026-02-01", "ends_on": ""}),
    ("Client,Product,Monthly price,Valid from,Valid until\nKite Books,free delivery,80,2026-02-01,2026-05-31", "services",
     {"customer": "Kite Books", "service": "free delivery", "worth_per_month": "80", "started_on": "2026-02-01", "ends_on": "2026-05-31"}),
    ("Allowance,Employee,Amount per month,Start\nNight shift,Ella Norwood,150,2026-02-01", "payroll",
     {"payment": "Night shift", "people": "Ella Norwood", "amount_each_per_month": "150", "started_on": "2026-02-01"}),
    ("Name,E-Mail,Job title,Manager\nClara Benning,clara@x.example,Head,", "staff",
     {"name": "Clara Benning", "email": "clara@x.example", "role": "Head", "team_lead": ""}),
    # Could also match the staff table. The system and date columns decide.
    ("Name,Email,Role,Application,Start date,Last login\nPaul Reuter,p@x.example,Administrator,the finance folder,2026-02-01,2026-03-01",
     "access", {"person": "Paul Reuter", "level": "admin", "system": "finance folder", "started_on": "2026-02-01", "last_used_on": "2026-03-01"}),
    ("Team,Member\nNight crew,Ella Norwood", "groups", {"group": "Night crew", "member": "Ella Norwood"}),
])
def test_lists_from_other_programs_are_understood(text, table, row):
    [report] = upload.receive("export.csv", text.encode())
    assert report.saved == f"{upload.TABLES[table].title}: 1 row" and "Is that right?" in report.notes[0]
    [saved] = upload.rows(settings.MINE, table)
    assert row.items() <= saved.items()


def test_no_heading_can_mean_two_columns_of_a_table():
    for name, table in upload.TABLES.items():
        names = [one for column in table.columns for one in (column.name, *column.also)]
        assert len(names) == len({*names}) and all(one == upload._plain(one) for one in names), name


def test_the_right_name_counts_more_than_another_one():
    [report] = upload.receive("export.csv", (BILLING.strip() + ",Client,Start\nHarbour Cafe,100,5,2026-02-01,Somebody,2020-01-01").encode())
    assert report.notes == ["Not used: the columns Client, Start."]
    assert upload.rows(settings.MINE, "billing")[0]["customer"] == "Harbour Cafe"


def test_mistakes_are_explained_with_the_headings_of_the_file():
    [report] = upload.receive("export.csv", b"Client,Monthly bill,Discount,Since\n,lots,5,2026-02-01")
    assert report.problems == ["Row 2: “Client” is empty.", "Row 2: “lots” in “Monthly bill” is not a number from 0 up."]


def test_a_discount_of_a_tenth_of_a_percent_is_probably_ten_percent():
    [report] = upload.receive("billing.csv", (BILLING + "Harbour Cafe,100,0.1,2026-02-01").encode())
    assert "please write 10" in report.notes[0]
    [report] = upload.receive("billing.csv", (BILLING + "Harbour Cafe,100,0.5,2026-02-01\nKite Books,100,5,2026-02-01").encode())
    assert not report.notes


def test_new_messages_can_be_added_and_none_is_there_twice(sample):
    old = upload.rows(settings.MINE, "messages")
    ids = {message.id for message in company.messages()[0]}
    new = old[0] | {"date": "2026-12-01", "subject": "Another one"}
    file = upload.for_excel([old[0], new], columns("messages"))
    [report] = upload.receive("messages.csv", file, add=True)
    assert report.saved == "Messages: 10 rows, 1 of them new"
    assert ids < {message.id for message in company.messages()[0]}          # ids are stable
    assert upload.receive("messages.csv", file)[0].saved == "Messages: 2 rows"


def test_a_formula_from_a_stranger_does_not_run_in_excel(sample):
    message = upload.rows(settings.MINE, "messages")[0] | {"text": '=HYPERLINK("http://bad.example")'}
    file = upload.for_excel([message], columns("messages"))
    assert b"'=HYPERLINK" in file
    upload.receive("messages.csv", file)
    assert upload.rows(settings.MINE, "messages") == [message]              # the escape character is removed


# --- Sources and requirements ---

def test_private_places_are_left_out_until_you_choose_them(sample):
    assert "Direct messages" in upload.places(settings.MINE)
    assert "Direct messages" not in company.profile()["agreed_sources"]
    upload.choose_places(["Sales mailbox"])
    upload.receive("messages.csv", upload.for_excel(upload.rows(settings.SAMPLE, "messages"), columns("messages")))
    messages, left_alone = company.messages()
    assert {message.source for message in messages} == {"Sales mailbox"} and len(messages) + left_alone == 9     # the choice is kept


def test_the_agent_says_what_is_missing_and_what_looks_strange():
    upload.set_profile(currency="€")
    assert upload.missing(settings.MINE) == ["Give your company a name.", "Upload the table “Staff”.", "Upload the table “Messages”."]
    assert upload.hints(settings.MINE) == []
    upload.fill_in_the_sample()
    assert upload.missing(settings.MINE) == []
    upload.save("staff", [row for row in upload.rows(settings.MINE, "staff") if row["name"] != "Ella Norwood"])
    assert upload.missing(settings.MINE) == ["The table “Payroll” names people who are not on the staff list: Ella Norwood."]
    upload.remove("payroll")
    for name in upload.documents(settings.MINE):
        upload.remove(name)
    hints = " ".join(upload.hints(settings.MINE))
    assert "These members of groups are not on the staff list: Ella Norwood." in hints and "Without rules" in hints


def test_every_change_needs_a_new_scan(sample):
    assert all(upload.is_sample(name) for name in upload.TABLES)
    settings.MINE.workspace.mkdir()
    for change in (lambda: upload.set_profile(name="Fennwick"), lambda: upload.choose_places(["Sales mailbox"]), lambda: upload.remove("access"),
                   lambda: upload.save("billing", upload.rows(settings.MINE, "billing")[:1])):
        settings.MINE.last_scan.write_text("{}", encoding="utf-8")
        change()
        assert not settings.MINE.last_scan.exists()
    assert not upload.is_sample("billing") and upload.is_sample("staff")


def test_your_data_can_be_deleted(sample):
    upload.open_first(settings.MINE)
    assert upload.opens_first() == settings.MINE
    do(approval(id="S1", owner=JONAS, record_id=upload_record("Harbour Cafe").id), END)
    upload.remove_everything()
    assert not settings.MINE.data.exists() and upload.opens_first() == settings.DEMO


# --- Company settings ---

@pytest.mark.parametrize("currency, words", [("$", "$1,200"), ("€", "€1,200"), ("CHF", "CHF 1,200"), (None, "$1,200")])
def test_amounts_use_the_currency_of_the_company(sample, currency, words):
    upload.set_profile(currency=currency)
    assert company.money(1200) == words and company.money(1200.5) == words + ".50"


def test_a_colleague_is_known_by_the_address(sample):
    assert company.who("Weld, Jonas", "Jonas.Weld@fennwick.example") == JONAS
    assert company.who("jonas <jonas.weld@fennwick.example>") == JONAS
    assert company.who("Jonas Weld", "jonas@elsewhere.example") == "Jonas Weld"
    assert company.who("Nina Falk", "nina@harbour.example") == "Nina Falk"


def test_every_rule_has_its_own_number(sample):
    for name in ("team rules.md", "team contract.md"):
        upload.receive(name, b"# Team\nAn introduction.\n## One\nFirst.\n## Two\nSecond.")
    numbers = [rule.id for rule in company.rules()]
    assert len(numbers) == len(set(numbers)) and {"R1.1", "R2.1", "team-rules.1", "team-contract.3"} <= set(numbers)


def test_a_new_document_does_not_replace_another_one_by_accident(sample):
    assert all(upload.has_rules_called(title) for title in ("House rules", "HOUSE RULES!", "R1-house-rules", "Harbour Cafe: contract"))
    assert not upload.has_rules_called("Travel rules") and not upload.has_rules_called("House")


# --- Separate companies ---

def upload_record(customer):
    return next(record for record in systems.all_records().values() if record.given_to == customer)


def test_every_window_has_its_own_company():
    upload.fill_in_the_sample()
    seen, ready = {}, threading.Barrier(2)

    def window(place):
        settings.use(place)
        ready.wait()
        seen[place.name] = company.profile()["name"], len(company.staff())
    windows = [threading.Thread(target=window, args=(place,)) for place in (settings.DEMO, settings.MINE)]
    for one in windows:
        one.start()
    for one in windows:
        one.join()
    assert seen == {"demo": ("Brightfen Packaging", 19), "mine": ("Fennwick Coffee", 6)}
    assert company.profile()["name"] == "Brightfen Packaging"               # the test itself still uses the demo


def test_a_decision_only_changes_the_open_company():
    upload.fill_in_the_sample()
    with settings.at(settings.MINE):
        record = upload_record("Harbour Cafe").id
        do(approval(id="S1", owner=JONAS, record_id=record, given_to="Harbour Cafe"), END)      # goes through MCP
        assert systems.all_records()[record].ends_on and database.decision("S1")
    assert database.decision("S1") is None and database.rows("SELECT * FROM system_changes") == []


def test_the_search_never_mixes_two_companies(quick_search):
    upload.fill_in_the_sample()

    def found():
        with search.open_search() as index:
            index.update(search.library(), [search.MESSAGE, search.RULE])
            return {text.page_content for text in index.find("discount", [search.MESSAGE], 100)}
    demo = found()
    with settings.at(settings.MINE):
        mine = found()
    assert len(demo) > 20 and len(mine) > 5 and not demo & mine


def test_conversations_are_deleted_with_the_data(scanned):  # noqa: F811
    upload.fill_in_the_sample()
    talk("How much?", MAYA, "It was $150,000 [1].")
    with settings.at(settings.MINE):
        settings.MINE.workspace.mkdir()
        settings.MINE.last_scan.write_text(json.dumps({"approvals": [], "suspicious": []}), encoding="utf-8")
        talk("How long?", JONAS, "NOT FOUND", "NOT FOUND")
        assert ask.turns(JONAS, "test") and not ask.turns(MAYA, "test")
        ask.forget(settings.MINE)
        assert not ask.turns(JONAS, "test")
    assert ask.turns(MAYA, "test")


# --- Background scan and prepared scan ---

def finds_one(form, instructions, question):
    """Fake model that finds one discount."""
    if form is read.Reading:
        return {"writer_is": read.APPROVING, "temporary_approvals": [{
            "quote": "I've agreed 12% off their monthly bill until the end of August 2026", "kind": "customer discount",
            "given_to": "Harbour Cafe", "what": "12% off", "approved_by": JONAS, "starts_on": "", "end_words": "until the end of August 2026",
            "end_date": "2026-08-31", "end_event": ""}]} if "12% off their monthly bill" in question else NOTHING
    if "strange_part" in form.model_fields:
        return {"strange_part": "", "speaks_to_a_machine": "no"}
    simple = {str: "", int: 0}
    return {name: simple.get(field.annotation, getattr(field.annotation, "__args__", [None])[-1]) for name, field in form.model_fields.items()}


def test_a_scan_runs_in_the_background_for_the_company_that_started_it(quick_search):
    upload.fill_in_the_sample()
    with settings.at(settings.MINE):
        job = jobs.start(PreparedAI(finds_one))
    job.thread.join(60)                                                     # this window shows the demo
    assert (job.found, job.problem) == (1, None) and not jobs.running()
    assert scan.last_scan() is None and jobs.last() is None
    with settings.at(settings.MINE):
        [found] = scan.last_scan()["approvals"]
        assert found["title"] == "Harbour Cafe: 12% discount" and found["owner"] == JONAS
        assert found["per_month"] == 288 and found["money"] == 288 * found["times"]
        assert jobs.last() is job
        jobs.forget(settings.MINE)
        assert jobs.last() is None


@pytest.mark.parametrize("problem, says", [(ai.AIProblem("Open the Ollama app."), "Open the Ollama app."),
                                           (ValueError("secret text"), "mistake in the program (ValueError)")])
def test_a_scan_that_fails_says_why(quick_search, problem, says):
    def fails(*_):
        raise problem
    job = jobs.start(PreparedAI(fails))
    job.thread.join(60)
    assert says in job.problem and "secret" not in job.problem and not jobs.running()


def test_only_one_scan_runs_at_a_time(quick_search):
    upload.fill_in_the_sample()
    go_on = threading.Event()

    def waits(form, *_):
        go_on.wait(60)
        return finds_one(form, "", "")
    first = jobs.start(PreparedAI(waits))
    with settings.at(settings.MINE):
        second = jobs.start(PreparedAI(waits))
    assert second is first and jobs.running() is first
    go_on.set()
    first.thread.join(60)
    assert first.found == 0


def test_the_demo_comes_with_a_finished_scan():
    assert scan.last_scan() is None
    first_scan.unpack()
    result = scan.last_scan()
    assert len(result["approvals"]) == 15 and result["messages_read"] == len(company.messages()[0])
    assert trace.runs()[0]["questions"] > 39 and len(database.rows("SELECT * FROM history")) == 2
    first_scan.unpack()                                                     # no effect the second time
    assert len(trace.runs()) == 1 and len(database.rows("SELECT * FROM history")) == 2


def test_it_says_how_long_a_scan_takes(sample):
    assert jobs.how_long() == "less than a minute"
    with settings.at(settings.DEMO):
        assert jobs.how_long() == "about 3 minutes"
