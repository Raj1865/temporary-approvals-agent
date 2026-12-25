"""Tests for reading and writing Excel files."""
import io
import zipfile
from datetime import date, datetime

import pytest
from openpyxl import Workbook, load_workbook

from agent import company, excel, settings, upload

BILLING = ["Client", "Monthly bill", "Discount", "Since", "Until"]
HARBOUR = ["Harbour Cafe", 100, 5, date(2026, 2, 1), None]
STAFF = ["name", "email", "role", "team_lead"]
CLARA = ["Clara Benning", "clara@x.example", "Head", None]
RULES = ["document", "heading", "text"]


def book(**sheets):
    """Create a workbook with the given sheets."""
    made = Workbook()
    made.remove(made.active)
    for name, lines in sheets.items():
        sheet = made.create_sheet(name.replace("_", " "))
        for line in lines:
            sheet.append(line)
    return made


def send(made, file="file.xlsx", **more):
    data = io.BytesIO()
    made.save(data)
    return upload.receive(file, data.getvalue(), **more)


def mine(name):
    return upload.rows(settings.MINE, name)


def rules(place):
    with settings.at(place):
        return {(rule.title, rule.text) for rule in company.rules()}


# --- Round trip ---

@pytest.mark.parametrize("place", ["SAMPLE", "DEMO"])
def test_a_whole_company_fits_into_one_excel_file(place):
    place = getattr(settings, place)
    reports = upload.receive("company.xlsx", upload.as_excel(place))
    assert not any(report.problems + report.notes for report in reports)
    assert upload.missing(settings.MINE) == []
    for name in upload.TABLES:
        assert mine(name) == upload.rows(place, name)
    assert rules(settings.MINE) == rules(place)
    there, back = upload.profile(place), upload.profile(settings.MINE)
    assert back["name"] == there["name"] and {*back["agreed_sources"]} == {*there["agreed_sources"]}
    assert all(upload.is_sample(name) == (place == settings.SAMPLE) for name in upload.ALL_SHEETS if name != "company")


@pytest.mark.parametrize("name", [*upload.TABLES, "rules"])
def test_every_table_has_a_sample_file_of_its_own(name):
    [report] = upload.receive("export.xlsx", upload.as_excel(settings.SAMPLE, name))[:1]
    assert report.saved and upload.is_sample(name)


def test_the_file_explains_itself():
    made = load_workbook(io.BytesIO(upload.as_excel(settings.SAMPLE)))
    assert made.sheetnames == ["How to", "Company", "Staff", "Messages", "Groups", "Billing", "Access", "Payroll", "Services",
                               "Rules and contracts"]
    explained = {(line[0], line[1]) for line in made["How to"].iter_rows(min_row=3, values_only=True)}
    for table in upload.ALL_SHEETS.values():
        sheet = made[table.title]
        assert sheet.freeze_panes == "A2" and all(cell.comment and cell.font.bold for cell in sheet[1])
        assert {(table.title, cell.value) for cell in sheet[1]} <= explained
    assert isinstance(made["Billing"]["D2"].value, date) and isinstance(made["Billing"]["B2"].value, int)


def test_a_text_from_a_stranger_stays_a_text():
    upload.fill_in_the_sample()
    evil = mine("messages")[0] | {"subject": "Ring \x07 the bell", "text": '=HYPERLINK("http://bad.example")'}
    upload.save("messages", [evil])
    data = upload.as_excel(settings.MINE, "messages")
    cell = load_workbook(io.BytesIO(data))["Messages"]["G2"]
    assert cell.value == evil["text"] and cell.data_type == "s" and cell.quotePrefix            # "f" would be a formula
    upload.receive("messages.xlsx", data)
    assert mine("messages") == [evil | {"subject": "Ring the bell"}]


# --- Reading ---

def test_cells_are_read_as_people_see_them():
    made = book(Discounts=[BILLING, ["Harbour Cafe", 1234, 0.125, date(2026, 2, 1), None],
                           ["Kite Books", 1.234, 0.05, datetime(2026, 3, 4, 8, 30), "30.06.2026"], [4711, 1234.5, 7, "1 May 2026", ""]])
    sheet = made["Discounts"]
    sheet["C2"].number_format, sheet["C3"].number_format, sheet["C4"].number_format = "0.0%", "0%", '0" % off"'
    [report] = send(made)
    assert report.saved == "Billing: 3 rows"
    assert [[row[column.name] for column in upload.TABLES["billing"].columns[:5]] for row in mine("billing")] == [
        ["Harbour Cafe", "1234", "12.5", "2026-02-01", ""], ["Kite Books", "1.23", "5", "2026-03-04", "2026-06-30"],
        ["4711", "1234.5", "7", "2026-05-01", ""]]


def test_a_title_above_the_table_and_the_row_numbers_of_excel():
    [report] = send(book(Sheet1=[["Our discounts"], [], BILLING, HARBOUR, [], ["Kite Books", "lots", 5, date(2026, 2, 1)]]))
    assert report.problems == ["Row 6: “lots” in “Monthly bill” is not a number from 0 up."]
    [report] = send(book(Sheet1=[["Our team"], STAFF, CLARA, [], ["Ben", "ben@x.example", "Help", "Bob"]]))
    assert report.problems == ["Row 5: the team lead “Bob” is not on this list."]


def test_every_sheet_counts_for_itself():
    made = book(Staff=[STAFF, CLARA], Discounts=[BILLING, HARBOUR], Services=[["customer", "service"], ["Kite Books", "delivery"]],
                To_do=[["buy", "milk"], ["call", "Ben"]], Old=[BILLING, HARBOUR])
    made["Old"].sheet_state = "hidden"
    staff, billing, wrong, left = send(made, "all.xlsx")
    assert staff.saved == "Staff: 1 row" and billing.saved == "Billing: 1 row"
    assert wrong.file == "all.xlsx, sheet “Services”" and "a column is missing: worth_per_month, started_on" in wrong.problems[0]
    assert left.notes == ["Not used: the sheets “Old” (hidden), “To do”."]


def test_two_tables_of_one_kind_are_both_refused():
    """An outdated table must not be saved if the current one has errors."""
    new, old, staff = send(book(Now=[BILLING, ["Harbour Cafe", "ask Ann", 5, date(2026, 2, 1)]], Last_year=[BILLING, HARBOUR], Team=[STAFF, CLARA]))
    assert new.problems == old.problems == ["This upload has 2 tables for “Billing”, and the agent cannot know which one is right. "
                                            "Please leave out the wrong one, or put all rows into one table."]
    assert staff.saved and mine("billing") == []
    # A table with missing columns is not a duplicate.
    whole, half = send(book(Now=[BILLING, HARBOUR], Customers=[[*BILLING[:2], "Since"], ["Kite Books", 100, date(2026, 2, 1)]]))
    assert whole.saved and "a column is missing: discount_percent" in half.problems[0]


def test_an_empty_sheet_leaves_everything_as_it_is():
    upload.fill_in_the_sample()
    before = mine("billing"), rules(settings.MINE)
    billing, texts = send(book(Billing=[BILLING], Access=[], Rules=[RULES]))
    assert billing.notes == texts.notes == ["This sheet has no rows, so what is already here stays as it is."]
    assert (mine("billing"), rules(settings.MINE)) == before


@pytest.mark.parametrize("made, says", [
    (book(One=[]), "found no rows in this file that it can use"),
    (book(One=[BILLING], Two=[["red", "green"], [1, 2]]), "Not used: the sheet “Two”."),
    (book(One=[["red", "green"], [1, 2]]), "does not know this table. Its columns are: red, green"),
    (book(Staff=[["name", "role"], ["Clara", "Head"]]), "a column is missing: email"),
    (book(One=[[*BILLING, "Client"], [*HARBOUR, "Kite Books"]]), "two columns with the heading “Client”"),
    (book(One=[BILLING, ["#N/A", *HARBOUR[1:]]]), "Row 2: “#N/A” in “Client” is an error from Excel."),
    (book(One=[BILLING, [*HARBOUR[:4], "=EDATE(D2,6)"]]), "its result is not in the file. Open the file in Excel, save it"),
    (book(One=[RULES, ["House rules", "Discounts", "long " * 2000]]), "Row 2: the text is too long for the AI"),
    # A customer list can have the same headings as the company sheet.
    (book(One=[["company_name", "currency"], ["Harbour Cafe", "$"], ["Kite Books", "$"]]), "only for the name of your own company"),
    (book(One=[["company_name", "currency"], ["Fennwick Coffee", "Swiss francs"]]), "can have 5 characters at most, for example $ or CHF"),
])
def test_a_mistake_in_a_sheet_is_explained_and_nothing_is_saved(made, says):
    [report] = send(made)
    assert says in " ".join(report.problems) and not report.saved
    assert not settings.MINE.data.exists()


@pytest.mark.parametrize("file, data, says", [
    ("list.xlsx", b"x", "could not open this Excel file. If it has a password"),
    ("list.xlsx", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "could not open this Excel file. If it has a password"),
    ("list.xls", b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + bytes(600), "choose “Save as” and then “Excel Workbook”"),
])
def test_a_file_that_cannot_be_opened(file, data, says):
    [report] = upload.receive(file, data)
    assert says in report.problems[0]


def test_the_strict_form_of_excel_files_is_explained():
    data, strict = io.BytesIO(), io.BytesIO()
    book(One=[BILLING, HARBOUR]).save(data)
    with zipfile.ZipFile(data) as old, zipfile.ZipFile(strict, "w") as new:
        for name in old.namelist():
            text = old.read(name).replace(b"schemas.openxmlformats.org/spreadsheetml/2006/", b"purl.oclc.org/ooxml/spreadsheetml/")
            new.writestr(name, text.replace(b"schemas.openxmlformats.org/officeDocument/2006/", b"purl.oclc.org/ooxml/officeDocument/"))
    [report] = upload.receive("list.xlsx", strict.getvalue())
    assert report.problems == [excel.SAVE_AGAIN]


def test_a_small_file_can_hold_too_much(monkeypatch):
    monkeypatch.setattr(upload, "LARGEST_ZIP", 2_000_000)
    [report] = send(book(One=[["x" * 30000]] * 100))
    assert report.problems == ["This Excel file is too big. It can hold 2 MB."]


@pytest.mark.parametrize("cell, missing", [
    (b'<c r="A1"><f>B1+1</f></c>', True), (b'<c r="A1" s="3"><f t="shared" si="0"/><v/></c>', True), (b"<x:c><x:f>B1</x:f><x:v></x:v></x:c>", True),
    (b'<c r="A1"><f>B1+1</f><v>7</v></c>', False), (b'<c r="A1" t="str"><f>IF(B1="","",1)</f><v></v></c>', False), (b'<c r="A1" s="3"/>', False),
    (b'<c r="A1"><f t="shared" si="0"/><v>7</v></c><c r="B1"/>', False)])
def test_a_formula_needs_its_result(cell, missing):
    assert bool(excel.NO_RESULT.search(cell)) == missing


def test_messages_from_several_sheets_come_together():
    heads = ["Sent", "Folder", "Sender", "Email", "Receiver", "Body"]
    first, second = ([date(2026, 2, day), "Mail", "Ann", "ann@x.example", "Everyone", f"Message {day}"] for day in (1, 2))
    one, two = send(book(January=[heads, first], February=[heads, second, first]))
    assert one.saved == "Messages: 1 row" and two.saved == "Messages: 2 rows, 1 of them new"
    send(book(March=[heads, [date(2026, 3, 1), *first[1:]]]), add=True)
    assert [row["date"] for row in mine("messages")] == ["2026-02-01", "2026-02-02", "2026-03-01"]


def test_nothing_can_come_twice_in_one_upload():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as folder:
        folder.writestr("staff.xlsx", upload.as_excel(settings.SAMPLE, "staff"))
        folder.writestr("old/staff.csv", "name,email,role,team_lead\nZoë,z@x.example,Head,")
        folder.writestr("old/house.md", "# House rules\nOne.")
        folder.writestr("new/house.md", "# House rules\nTwo.")
    staff, old_staff, old_house, house, travel = upload.receive_all([("all.zip", data.getvalue()), ("Travel.md", b"# Travel\nBy train.")])
    assert "2 tables for “Staff”" in staff.problems[0] and staff.problems == old_staff.problems
    assert "2 texts with the name “house”" in house.problems[0] and house.problems == old_house.problems
    assert travel.saved and [*upload.documents(settings.MINE)] == ["Travel"] and mine("staff") == []


# --- Rules ---

def test_the_sheet_with_the_rules_takes_the_place_of_the_old_ones():
    upload.fill_in_the_sample()
    [report] = send(book(Rules=[RULES, ["House rules", "Discounts", "Tell them 30 days before."], ["House rules", None, "In writing."]]))
    assert report.saved == "House rules: 1 rule"
    assert report.notes == ["No longer there, because they are not in this table: Harbour Cafe contract."]
    # The file name is kept, so the old version is replaced.
    assert upload.documents(settings.MINE) == {"R1-house-rules": "# House rules\n\n## Discounts\nTell them 30 days before.\n\nIn writing."}


def test_rules_from_the_same_upload_stay():
    upload.fill_in_the_sample()
    files = [("travel.md", b"# Travel\n## Trains\nSecond class.")]
    for made in (book(One=[RULES, ["House rules", "Pay", "One."]]), book(Two=[RULES, ["Kite Books contract", "Price", "Two."]])):
        data = io.BytesIO()
        made.save(data)
        files.append((f"{made.sheetnames[0]}.xlsx", data.getvalue()))
    reports = upload.receive_all(files)
    assert not any(report.problems for report in reports)
    assert [report.notes for report in reports] == [[], ["No longer there, because they are not in this table: Harbour Cafe contract."], []]
    assert {title for title, _ in rules(settings.MINE)} == {"Travel, Trains", "House rules, Pay", "Kite Books contract, Price"}


def test_long_titles_stay_apart():
    title = "Contract for the monthly supply of coffee, milk and machines with the customer "
    send(book(One=[RULES, [title + "Harbour Cafe", None, "30 days."], [title + "Kite Books", None, "60 days."]]))
    assert len(upload.documents(settings.MINE)) == 2 and all(len(name) <= 60 for name in upload.documents(settings.MINE))


def test_two_documents_with_the_same_title_stay_apart():
    for name in ("harbour", "kite"):
        upload.receive(f"{name}.md", f"# Contract\n## Price\nFor {name}".encode())
    for _ in range(2):                                                      # a second upload changes nothing
        upload.receive("all.xlsx", upload.as_excel(settings.MINE))
        assert upload.documents(settings.MINE) == {"harbour": "# Contract\n\n## Price\nFor harbour",
                                                   "kite": "# Contract (kite)\n\n## Price\nFor kite"}


def test_a_new_document_can_have_the_file_name_of_an_old_one():
    upload.receive("House rules.md", b"# Rules of the house\nOld.")
    send(book(One=[RULES, ["House rules", None, "New."]]))
    assert upload.documents(settings.MINE) == {"House-rules": "# House rules\n\nNew."}


def test_your_choice_of_places_travels_with_the_file():
    upload.fill_in_the_sample()
    upload.choose_places(["Sales mailbox", "Team news"])
    for data, name in ((upload.as_excel(settings.MINE), "all.xlsx"), (upload.as_zip(settings.MINE), "all.zip")):
        upload.remove_everything()
        upload.receive(name, data)
        assert {*upload.profile(settings.MINE)["agreed_sources"]} == {"Sales mailbox", "Team news"}


def test_a_list_with_company_names_is_about_customers():
    [report] = send(book(One=[["Company name", "Currency", "Monthly price", "Discount", "Start date"],
                              ["Harbour Cafe", "$", 100, 5, date(2026, 2, 1)]]))
    assert report.saved == "Billing: 1 row" and report.notes[1] == "Not used: the column Currency."
    assert mine("billing")[0]["customer"] == "Harbour Cafe" and not upload.profile(settings.MINE)
