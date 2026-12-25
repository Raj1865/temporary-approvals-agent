"""Import and export of company data.

Tables are CSV or Excel files, rules are text files or an Excel sheet. The type of a table is detected by its columns.
A table with errors is not saved.
"""
import csv
import gc
import hashlib
import io
import json
import os
import re
import shutil
import zipfile
from dataclasses import dataclass, field
from datetime import datetime

from . import company, excel, settings, systems
from .terms import many

LONGEST_TEXT = 8000             # max characters per message or rule section
LARGEST_ZIP, MOST_FILES = 50_000_000, 300
LONGEST_CURRENCY = 5            # e.g. "CHF"
MOST_MISTAKES = 6               # max errors shown per file
HOW_TO, HOW_TO_SHEET = "How to fill in these files.txt", "How to"
OWN_NUMBERS = ("id", "record_id")           # ignored, ids are generated
PRIVATE = re.compile(r"\b(direct|private|personal|dms?)\b", re.IGNORECASE)       # sources that are excluded by default
EXCEL_ERROR = re.compile(r"#(N/A|REF!|VALUE!|NAME\?|DIV/0!|NULL!|NUM!|SPILL!|CALC!)")


@dataclass(frozen=True)
class Column:
    name: str
    about: str
    kind: str = "text"          # text, date, number or people
    needed: bool = True         # value required
    also: tuple = ()            # alternative headings


@dataclass(frozen=True)
class Table:
    title: str
    about: str
    columns: tuple
    needed: bool = False        # required for a scan
    same: tuple = ()            # columns that identify a row


CUSTOMER = Column("customer", "The name of the customer", also=("client", "customer_name", "client_name", "company", "company_name"))
STARTED = Column("started_on", "The first day", "date", also=("start", "start_date", "started", "since", "valid_from"))
ENDS = Column("ends_on", "The last day, if the system already has one", "date", needed=False,
              also=("end", "end_date", "ends", "until", "valid_until", "valid_to", "expires", "expires_on", "expiry_date"))
CHARGE_DAY = Column("charge_day", "The day of the month when it is billed or paid. Without it, the first", "number", needed=False,
                    also=("billing_day", "payday"))

TABLES = {
    "staff": Table("Staff", "Who works here, and who leads whom. Only these people can approve something.", (
        Column("name", "First and last name", also=("full_name", "employee", "employee_name")),
        Column("email", "Their address at work, which shows that a message is really from them", also=("e_mail", "mail", "email_address")),
        Column("role", "Their job", also=("job", "job_title", "position")),
        Column("team_lead", "The name of the person who leads them. Empty for the head of the company", needed=False,
               also=("manager", "line_manager", "lead", "supervisor", "reports_to")),
        Column("left_on", "The last working day, for people who have left", "date", needed=False,
               also=("left", "last_working_day", "leaving_date", "end_date"))), needed=True),
    "messages": Table("Messages", "Emails, tickets and chats in which people approve things.", (
        Column("date", "The day when it was written", "date", also=("sent", "sent_on", "sent_at", "received")),
        Column("place", "Where it was written, for example: Sales mailbox", also=("source", "channel", "folder", "mailbox")),
        Column("from", "Who wrote it", also=("sender", "from_name", "author")),
        Column("from_email", "The address of the writer", also=("sender_email", "from_address", "sender_address", "email")),
        Column("to", "Who got it: names, a group, or Everyone. Use commas between them",
               also=("receiver", "receivers", "recipient", "recipients", "to_name")),
        Column("subject", "The subject line", needed=False, also=("title",)),
        Column("text", "The whole message", also=("body", "message", "content"))), needed=True),
    "groups": Table("Groups", "Teams and mailing lists that get messages. They decide who may read what.", (
        Column("group", "The name of the group, as in the messages", also=("group_name", "team")),
        Column("member", "One person in it. Use one row for each person"))),
    "billing": Table("Billing", "Discounts that customers get right now.", (
        CUSTOMER,
        Column("price_per_month", "The normal price each month, without the discount", "number",
               also=("monthly_price", "monthly_bill", "monthly_fee", "monthly_amount")),
        Column("discount_percent", "The discount, for example: 10", "number", also=("discount",)),
        STARTED, ENDS, CHARGE_DAY), same=("customer", "discount_percent", "started_on")),
    "access": Table("Access", "Logins to your systems.", (
        Column("person", "Who has the login. Add “(shared account)” if it belongs to nobody", also=("user", "user_name", "username", "name")),
        Column("outside_firm", "The firm, if the person does not work for you", needed=False, also=("firm", "supplier")),
        Column("system", "What they can open, for example: finance folder", also=("application", "app", "tool")),
        Column("level", "What they can do there, for example: user, read-only, admin",
               also=("access_level", "permission", "permissions", "rights", "role")),
        STARTED, ENDS, Column("last_used_on", "When it was last used", "date", needed=False, also=("last_used", "last_login", "last_sign_in"))),
        same=("person", "system", "started_on")),
    "payroll": Table("Payroll", "Extra pay on top of normal wages.", (
        Column("payment", "What it is called, for example: Night allowance", also=("allowance", "extra_pay")),
        Column("people", "Who gets it: names from the staff list, with a semicolon between them", "people",
               also=("person", "employee", "employees", "name", "names")),
        Column("amount_each_per_month", "The amount for each person each month", "number", also=("amount_per_month", "monthly_amount")),
        STARTED, ENDS, CHARGE_DAY), same=("payment", "started_on")),
    "services": Table("Services", "Things that customers get for free right now.", (
        CUSTOMER,
        Column("service", "What they get, for example: free delivery", also=("free_service", "product")),
        Column("worth_per_month", "What it is worth each month", "number",
               also=("value_per_month", "monthly_value", "price_per_month", "monthly_price")),
        STARTED, ENDS, CHARGE_DAY), same=("customer", "service", "started_on")),
}
RULES = Table("Rules and contracts", "How much notice to give before something ends. A text file, or a sheet in Excel.", ())
# Additional Excel sheets.
MORE_SHEETS = {
    "company": Table("Company", "The name of your company, and its currency.", (
        Column("company_name", "The name, as it is in notes to customers and staff"),
        Column("currency", "The sign of your currency, for example: $ or CHF"),
        Column("places_left_out", "Places that the agent must not read, with a semicolon between them", needed=False))),
    "rules": Table(RULES.title, RULES.about, (
        Column("document", "The title. For a contract with one customer, write the word “contract” and the name of the customer"),
        Column("heading", "The heading of the rule", needed=False),
        Column("text", "The rule itself"))),
}
ALL_SHEETS = {"company": MORE_SHEETS["company"], **TABLES, "rules": MORE_SHEETS["rules"]}
HEADINGS = {name for table in ALL_SHEETS.values() for column in table.columns for name in (column.name, *column.also)}


@dataclass
class Report:
    """Result for one file or sheet."""
    file: str
    saved: str = ""                                     # e.g. "Staff: 6 rows"
    problems: list = field(default_factory=list)        # errors, nothing was saved
    notes: list = field(default_factory=list)           # hints


@dataclass
class Found:
    """A parsed table or text before validation."""
    file: str                   # file name, with the sheet name if there are several
    kind: str                   # table name, "text" or "settings"
    content: object             # rows, text or settings
    headings: list = ()
    missing: list = ()          # missing required columns
    first: int = 2              # row number of the first row in Excel

    @property
    def goal(self):
        """Describe what this part replaces. Used to detect duplicates in an upload."""
        if self.kind == "text":
            return f"texts with the name “{_file_name(self.file.rpartition('.')[0]).lower()}”"
        if self.kind in TABLES and self.kind != "messages" and not self.missing:        # message tables are merged
            return f"tables for “{TABLES[self.kind].title}”"
        return None


# --- Reading ---

def receive(name, data, add=False):
    """Import one file."""
    return receive_all([(name, data)], add)


def receive_all(files, add=False):
    """Import several files. Each table replaces the existing one. Messages can also be appended."""
    found, came, reports = [part for name, data in files for part in _unpack(name, data)], set(), []
    goals = [part.goal for part in found if isinstance(part, Found)]
    for part in found:
        if isinstance(part, Report):
            reports.append(part)
        elif part.goal and goals.count(part.goal) > 1:
            way_out = "give them different names" if part.kind == "text" else "put all rows into one table"
            reports.append(Report(part.file, problems=[f"This upload has {goals.count(part.goal)} {part.goal}, and the agent cannot know which "
                                                       f"one is right. Please leave out the wrong one, or {way_out}."]))
        elif part.kind == "text":
            reports.append(_receive_rules(part.file, part.file.rpartition(".")[0], part.content, came))
        elif part.kind == "settings":
            reports.append(_receive_profile(part.file, part.content))
        else:
            reports += _receive_table(part, add, came)
    return reports


def _unpack(name, data):
    """Parse a file. Returns a report if the file cannot be read."""
    kind = name.rpartition(".")[2].lower()
    if kind == "zip":
        return _from_zip(name, data)
    if kind in ("xlsx", "xlsm"):
        return _from_excel(name, data)
    if kind == "xls":
        return [Report(name, problems=[excel.SAVE_AGAIN])]
    try:
        text = _decode(data)
        if kind in ("md", "txt"):
            return [Found(name, "text", text)]
        if kind == "json" and isinstance(content := json.loads(text), dict) and "messages" not in content:
            return [Found(name, "settings", content)]
        if kind not in ("csv", "json"):
            return [Report(name, problems=["The agent cannot read this kind of file. It takes Excel, CSV, TXT, MD, JSON and ZIP."])]
        rows, headings = _rows_in_json(content) if kind == "json" else _rows_in_csv(text)
    except (ValueError, KeyError, TypeError, AttributeError, csv.Error):
        return [Report(name, problems=["The agent could not read this file. Is it complete? The sample file shows the right form."])]
    table, missing = _which_table(headings, [_plain(name.rpartition(".")[0])])
    return [Found(name, table, rows, headings, missing)]


def _from_zip(name, data):
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as folder:
            files = [file for file in folder.infolist() if not file.is_dir()
                     and not re.search(r"(^|/)(__MACOSX/|\.)", file.filename) and not file.filename.endswith(HOW_TO)]
            if len(files) > MOST_FILES or sum(file.file_size for file in files) > LARGEST_ZIP:
                return [Report(name, problems=[f"This ZIP file is too big. It can hold {MOST_FILES} files and 50 MB."])]
            # Use the base name only, to prevent path traversal.
            return [part for file in files for part in _unpack(file.filename.rpartition("/")[2], folder.read(file))
                    ] or [Report(name, problems=["This ZIP file is empty."])]
    except (zipfile.BadZipFile, NotImplementedError, RuntimeError):         # damaged or encrypted
        return [Report(name, problems=["The agent could not open this ZIP file."])]


def _from_excel(file, data):
    """Parse all known tables in a workbook. Hidden sheets are reported, not read."""
    try:
        sheets, hidden = excel.read(data, LARGEST_ZIP)
    except excel.Problem as problem:
        return [Report(file, problems=[str(problem)])]
    except Exception:           # damaged files raise different errors
        return [Report(file, problems=["The agent could not open this Excel file. If it has a password, save a copy without one."])]
    sheets = {name: lines for name, lines in sheets.items() if lines and name != HOW_TO_SHEET}
    found, unused = [], [f"“{name}” (hidden)" for name in hidden]
    for name, lines in sheets.items():
        headings, below, first = _below_the_headings(lines)
        table, missing = _which_table(headings, [_plain(name)] + [_plain(file.rpartition(".")[0])] * (len(sheets) == 1))
        label = f"{file}, sheet “{name}”" if len(sheets) > 1 else file
        if not table and len(sheets) > 1:
            unused.append(f"“{name}”")
        elif any(any(row.values()) for row in below):
            found.append(Found(label, table, below, headings, missing, first))
        elif documents(settings.MINE) if table == "rules" else table in TABLES and rows(settings.MINE, table):
            found.append(Report(label, notes=["This sheet has no rows, so what is already here stays as it is."]))
    left = [f"Not used: the sheet{'s' * (len(unused) > 1)} {_listed(unused)}."] * bool(unused)
    if not found:
        return [Report(file, problems=["The agent found no rows in this file that it can use. The sample file shows the right headings.", *left])]
    return found + [Report(file, notes=left)] * bool(left)


def _below_the_headings(lines):
    """Find the header row. There can be a title above the table.

    Returns the headings, the rows, and the Excel row number of the first row.
    """
    at = max(range(min(len(lines), 20)), key=lambda number: (sum(_plain(text) in HEADINGS for text in lines[number]), any(lines[number])))
    return lines[at], [dict(zip(lines[at], line)) for line in lines[at + 1:]], at + 2


def _decode(data):
    """Decode UTF-8, UTF-16 or Windows-1252."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def _rows_in_csv(text):
    first = text.lstrip().partition("\n")[0]
    table = csv.DictReader(io.StringIO(text.lstrip(), newline=""), delimiter=max(",;\t", key=first.count))
    return list(table), table.fieldnames or []


def _rows_in_json(content):
    rows = content["messages"] if isinstance(content, dict) else content
    return [{key: str(value or "") for key, value in row.items()} for row in rows], list(rows[0]) if rows else []


def _plain(column):
    return re.sub(r"[^a-z0-9]+", "_", str(column).strip().lower()).strip("_")


def _which_table(headings, hints):
    """Return the best matching table and its missing columns. The file or sheet name is used as a hint."""
    there = {_plain(heading) for heading in headings}
    lacks = {name: [column.name for column in table.columns if column.needed and not there & {column.name, *column.also}]
             for name, table in ALL_SHEETS.items()}
    needs = {name: sum(column.needed for column in table.columns) for name, table in ALL_SHEETS.items()}
    share = {name: len(lacks[name]) / needs[name] for name in ALL_SHEETS}
    # These need an exact match, because their columns are common in other lists.
    possible = [name for name in ALL_SHEETS if name in TABLES or not lacks[name]]
    name = min(possible, key=lambda name: (share[name], name not in hints, -needs[name]))
    if lacks[name] and (named := [hint for hint in hints if hint in TABLES]):
        name = named[0]
    elif share[name] > 0.5:
        return "", []
    return name, lacks[name]


def _receive_table(part, add, came):
    """Validate and save a table. "came" contains the tables already saved in this upload."""
    name, file = part.kind, part.file
    if not name:
        return [Report(file, problems=[f"The agent does not know this table. Its columns are: {_listed(part.headings) or 'none'}. "
                                       "The sample files show the right names."])]
    table = ALL_SHEETS[name]
    if part.missing:
        return [Report(file, problems=[f"This looks like “{table.title}”, but a column is missing: {_listed(part.missing)}."])]
    headings = {_plain(heading): heading for heading in part.headings}
    names = {found[0]: column.name for column in table.columns if (found := [one for one in (column.name, *column.also) if one in headings])}
    if twice := [headings[one] for one in names if sum(_plain(heading) == one for heading in part.headings) > 1]:
        return [Report(file, problems=[f"There are two columns with the heading “{twice[0]}”. Please keep only the right one."])]
    too_long = [number for number, row in enumerate(part.content, start=part.first) if None in row]
    if too_long:
        return [Report(file, problems=[f"Row {too_long[0]} has more fields than the first row. A text with a comma in it needs "
                                       "quotation marks around it."])]
    # Remove the quote that was added on export.
    new_rows = [{names[_plain(key)]: re.sub(r"^'(?=[=+@-])", "", str(value or "").strip())
                 for key, value in row.items() if _plain(key) in names} for row in part.content]
    clean, problems = check(name, new_rows, part.first)
    if problems:            # use the column names of the file
        as_in_file = {name: headings[found] for found, name in names.items()}
        return [Report(file, problems=[re.sub(r"“(\w+)”", lambda name: f"“{as_in_file.get(name[1], name[1])}”", one) for one in problems])]
    if name == "company":
        if len(clean) > 1:
            return [Report(file, problems=["This table is only for the name of your own company, so it can have just one row."])]
        return [_receive_profile(file, {"name": clean[0]["company_name"], "currency": clean[0]["currency"],
                                        "left_out": [*filter(None, re.split(r"\s*;\s*", clean[0]["places_left_out"]))] or None})]
    if name == "rules":
        return _receive_rules_in_a_table(file, clean, came)
    before = rows(settings.MINE, name) if name == "messages" and (add or name in came) else []
    came.add(name)
    save(name, before + clean)
    unused = [heading for heading in part.headings if _plain(heading) not in (*names, *OWN_NUMBERS, "")]
    count, notes = len(rows(settings.MINE, name)), []
    if other := [f"“{headings[found]}” as “{name}”" for found, name in names.items() if found != name]:
        notes.append(f"The agent read {', '.join(other)}. Is that right?")
    if unused:
        notes.append(f"Not used: the column{'s' * (len(unused) > 1)} {_listed(unused)}.")
    if name == "billing" and all(float(row["discount_percent"]) < 1 for row in clean):
        notes.append("All discounts are below 1 percent. If 0.1 means 10 percent in this file, please write 10.")
    return [Report(file, saved=f"{table.title}: {many(count, 'row')}" + f", {count - len(before)} of them new" * bool(before), notes=notes)]


def _receive_rules(file, name, text, came):
    """Save a rule document or contract."""
    name = _file_name(name)
    if ("text", name.lower()) in came:
        return Report(file, problems=[f"Two texts with the name “{name}” came in this upload, and only the first one is saved. Please give "
                                      "them different names."])
    sections = company.sections(name, text)
    if not sections:
        return Report(file, problems=["This file has no text."])
    if too_long := [section for section in sections if len(section.text) > LONGEST_TEXT]:
        return Report(file, problems=[f"The part “{too_long[0].title}” is too long for the AI. Split it with headings: a line that "
                                      "starts with “## ” begins a new part."])
    _write(settings.MINE.data / "documents" / f"{name}.md", text)
    came.add(("text", name.lower()))
    _start_afresh()
    return Report(file, saved=f"{sections[0].title.partition(',')[0]}: {many(len(sections), 'rule')}")


def _receive_rules_in_a_table(file, table, came):
    """Save all rules from an Excel sheet. Replaces the existing rules."""
    old = {title: name for title, (name, _) in _by_title(settings.MINE).items() if ("text", name.lower()) not in came}
    texts = {}
    for row in table:
        _, parts = texts.setdefault(_file_name(row["document"]).lower(), (row["document"], []))
        parts.append(f"## {row['heading']}\n" * bool(row["heading"]) + row["text"])
    reports = [_receive_rules(file, old.pop(title, title), f"# {title}\n\n" + "\n\n".join(parts), came) for title, parts in texts.values()]
    if old and not any(report.problems for report in reports):
        for name in old.values():
            if ("text", name.lower()) not in came:                          # the file name may have been reused
                remove(name)
        reports[-1].notes.append(f"No longer there, because they are not in this table: {_listed(old)}.")
    return reports


def _by_title(place):
    """Return the documents as {title: (file name, text)} with unique titles."""
    found = {}
    for name, text in documents(place).items():
        first = text.strip().partition("\n")[0]
        title = first.strip("# ") if first.startswith("# ") else name
        found[f"{title} ({name})" if title in found else title] = name, text
    return found


def _file_name(title):
    name = re.sub(r"[^\w-]+", "-", title).strip("-") or "rules"
    return name if len(name) <= 60 else f"{name[:49]}-{_short_hash(name.lower())}"


def _receive_profile(file, content):
    known = {key: str(content[key]).strip()[:80] for key in ("name", "currency") if content.get(key)}
    if isinstance(left_out := content.get("left_out"), list):
        known["left_out"] = [str(place) for place in left_out]
    if not known:
        return Report(file, problems=["The agent does not know this file."])
    if len(known.get("currency", "")) > LONGEST_CURRENCY:
        return Report(file, problems=[f"The sign of the currency can have {LONGEST_CURRENCY} characters at most, for example $ or CHF."])
    set_profile(**known)
    _sort_places()
    return Report(file, saved=f"Company: {known.get('name', 'settings')}")


# --- Validation ---

def check(name, rows, first=2):
    """Normalize and validate the rows. Returns the rows and a list of errors."""
    table, clean, problems = ALL_SHEETS[name], [], []
    numbered = [(number, row) for number, row in enumerate(rows, start=first) if any(row.values())]
    if not numbered:
        return [], ["This table has no rows."]
    as_date = _dates([row[column.name] for _, row in numbered for column in table.columns if column.kind == "date" and row.get(column.name)])
    for number, row in numbered:
        new, wrong = {}, []
        for column in table.columns:
            text = row.get(column.name, "").replace("\r\n", "\n")
            text = text if column.name == "text" else " ".join(text.split())
            if not text:
                new[column.name] = ""
                if column.needed:
                    wrong.append(f"“{column.name}” is empty")
            elif EXCEL_ERROR.fullmatch(text):
                new[column.name] = ""
                wrong.append(f"“{text}” in “{column.name}” is an error from Excel")
            elif column.kind == "date":
                new[column.name], problem = as_date(text)
                wrong += [problem] * bool(problem)
            elif column.kind == "number":
                new[column.name] = _number(text)
                if new[column.name] is None:
                    wrong.append(f"“{text}” in “{column.name}” is not a number from 0 up")
            elif column.kind == "people":
                new[column.name] = "; ".join(filter(None, (part.strip() for part in re.split(r"[;,\n]", text))))
            else:
                new[column.name] = text
        problems += [f"Row {number}: {one}." for one in wrong + _more_checks(name, new) * (not wrong)]
        clean.append(new)
    if not problems and name == "staff":
        problems = _check_leads(clean, [number for number, _ in numbered])
    if len(problems) > MOST_MISTAKES:
        problems = [*problems[:MOST_MISTAKES], f"And {len(problems) - MOST_MISTAKES} more like these."]
    return clean, problems


def _more_checks(name, row):
    if name == "staff" and "@" not in row["email"]:
        return [f"“{row['email']}” is not an email address"]
    if len(row.get("text", "")) > LONGEST_TEXT:
        return [f"the text is too long for the AI. It can have {LONGEST_TEXT:,} characters"]
    if name == "messages":
        row["to"] = ", ".join(company.EVERYONE if name.lower() in ("everyone", "everybody", "all", "all staff") else name
                              for name in re.split(r"\s*[,;]\s*", row["to"]) if name)
    if name == "billing" and not 0 < float(row["discount_percent"]) <= 100:
        return ["the discount has to be between 0 and 100"]
    if row.get("charge_day") and not float(row["charge_day"]) in range(1, 32):
        return ["“charge_day” has to be a day from 1 to 31"]
    if name == "access":            # e.g. "admin access to the finance folder"
        row["level"] = re.sub(r"\s+access$", "", row["level"].lower()).replace("administrator", "admin")
        row["system"] = re.sub(r"^the\s+", "", row["system"], flags=re.IGNORECASE)
    return []


def _check_leads(staff, numbers):
    """Check that the team leads form a tree with one root."""
    leads = {row["name"]: row["team_lead"] for row in staff}
    if len(leads) < len(staff):
        names = [row["name"] for row in staff]
        return [f"“{next(name for name in names if names.count(name) > 1)}” is there twice. Every name has to be different."]
    if unknown := [f"Row {number}: the team lead “{row['team_lead']}” is not on this list." for number, row in zip(numbers, staff)
                   if row["team_lead"] and row["team_lead"] not in leads]:
        return unknown
    if all(leads.values()):
        return ["One person has to be the head of the company. Leave “team_lead” empty for this person."]
    for name in leads:
        chain = [name]
        while leads[chain[-1]]:
            if leads[chain[-1]] in chain:
                return [f"“{name}” leads people who also lead them. Please check “team_lead”."]
            chain.append(leads[chain[-1]])
    return []


DAY_FIRST, MONTH_FIRST = "%d/%m/%Y", "%m/%d/%Y"
OTHER_FORMS = ("%Y-%m-%d", "%Y/%m/%d", "%d/%B/%Y", "%d/%b/%Y", "%d/%b/%y", "%B/%d/%Y", "%b/%d/%Y")


def _as_date(text, form):
    text = re.sub(r"[ T]+\d{1,2}:\d\d.*$", "", text)                     # remove the time
    if form == MONTH_FIRST and re.match(r"\d+\.", text):                 # dates with dots are always day first
        return ""
    if form != "%Y-%m-%d":
        text = re.sub(r"[\s.,/-]+", "/", text)                           # normalize separators
    try:
        return datetime.strptime(text, form).date().isoformat()
    except ValueError:
        return ""


def _dates(texts):
    """Detect the date format of a table (day first or month first).

    Returns a function that converts a text to (ISO date, error).
    """
    pairs = [(_as_date(text, DAY_FIRST), _as_date(text, MONTH_FIRST)) for text in texts]
    day_first, month_first = (sum(map(bool, column)) for column in zip(*pairs)) if pairs else (0, 0)
    form = DAY_FIRST if day_first > month_first else MONTH_FIRST if month_first > day_first else None

    def read(text):
        found = next(filter(None, (_as_date(text, one) for one in (*OTHER_FORMS, form or DAY_FIRST))), "")
        # Ambiguous date, e.g. 03/04/2026.
        if not form and found and _as_date(text, MONTH_FIRST) not in ("", found):
            return "", f"“{text}” can mean two different days. Please write dates like 2026-06-30"
        return found, "" if found else f"“{text}” is not a date. Please write dates like 2026-06-30"
    return read


def _number(text):
    """Parse numbers such as "$1,200.50", "1.200,50" and "1200.5"."""
    digits = re.sub(r"[^\d.,-]", "", text)
    if "," in digits and "." in digits:
        digits = digits.replace("." if digits.rfind(",") > digits.rfind(".") else ",", "")
    elif re.fullmatch(r"\d{1,3}(,\d{2,3})*,\d{3}|\d{1,3}(\.\d{3})+", digits):     # thousands separators
        digits = re.sub(r"\D", "", digits)
    try:
        value = float(digits.replace(",", "."))
    except ValueError:
        return None
    return f"{value:.2f}".rstrip("0").rstrip(".") if value >= 0 else None


# --- Saving ---

def save(name, rows):
    """Replace a table and reset the last scan."""
    folder = settings.MINE.data
    if name == "messages":
        # Stable ids, so that decisions stay linked after a new upload.
        messages = {(number := "M" + _short_hash(*(row[key] for key in ("date", "from", "subject", "text")))): {
            "id": number, "date": row["date"], "source": row["place"], "from": row["from"], "from_email": row["from_email"],
            "to": row["to"], "subject": row["subject"], "text": row["text"]} for row in rows}
        _write(folder / "messages.json", json.dumps({"messages": list(messages.values())}, indent=2, ensure_ascii=False))
        _sort_places()
    elif name == "groups":
        groups = {}
        for row in rows:
            groups.setdefault(row["group"], []).append(row["member"])
        set_profile(groups=groups)
    else:
        if TABLES[name].same:
            letter, seen = name[0].upper(), {}
            for row in rows:
                key = _short_hash(*(row[column] for column in TABLES[name].same))
                seen[key] = seen.get(key, 0) + 1
                row["record_id"] = f"{letter}-{key}" + f"-{seen[key]}" * (seen[key] > 1)
                row["charge_day"] = row.get("charge_day") or "1"
        columns = ["record_id"] * bool(TABLES[name].same) + [column.name for column in TABLES[name].columns]
        _write(_file(settings.MINE, name), _csv(rows, columns))
    _start_afresh()


def _sort_places():
    """Update the list of sources that the agent may read. Private ones are excluded by default."""
    known, there = profile(settings.MINE), places(settings.MINE)
    before, left_out = known.get("agreed_sources", []), known.get("left_out", [])
    choose_places([place for place in there if place not in left_out and (place in before or not PRIVATE.search(place))])


def choose_places(agreed):
    there = places(settings.MINE)
    # Keep the choice for sources without messages.
    others = [place for place in profile(settings.MINE).get("left_out", []) if place not in there]
    set_profile(agreed_sources=agreed, left_out=[place for place in there if place not in agreed] + others)


def _file(place, name):
    return place.data / f"{name}.csv" if name == "staff" else place.data / "systems" / f"{name}.csv"


def _write(path, text):
    """Write to a temporary file first, then replace the old file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    new = path.with_name(path.name + ".new")
    new.write_text(text, encoding="utf-8", newline="")
    os.replace(new, path)


def _short_hash(*parts):
    return hashlib.sha256("|".join(parts).encode()).hexdigest()[:10]


def _start_afresh():
    settings.MINE.last_scan.unlink(missing_ok=True)


def set_profile(**changes):
    """Update the company settings. None removes a value."""
    known = {key: value for key, value in (profile(settings.MINE) | changes).items() if value is not None}
    _write(settings.MINE.data / "company.json", json.dumps(known, indent=2, ensure_ascii=False))
    _start_afresh()


def remove(name):
    """Delete a table or a rule document."""
    if name == "groups":
        set_profile(groups=None)
    else:
        path = {"messages": settings.MINE.data / "messages.json"}.get(name) or (
            _file(settings.MINE, name) if name in TABLES else settings.MINE.data / "documents" / f"{name}.md")
        path.unlink(missing_ok=True)
        _start_afresh()


def remove_everything():
    """Delete all uploaded data and the workspace."""
    gc.collect()                    # release open files on Windows
    if settings.MINE.data.exists():
        shutil.rmtree(settings.MINE.data)


def fill_in_the_sample():
    """Import the sample company."""
    remove_everything()
    return receive("sample.zip", as_zip(settings.SAMPLE))


# A marker file shows which company was open last.

def opens_first():
    return settings.MINE if (settings.MINE.data / "open_first").exists() else settings.DEMO


def open_first(place):
    mark = settings.MINE.data / "open_first"
    if place == settings.MINE:
        _write(mark, "The app opens with your company.")
    else:
        mark.unlink(missing_ok=True)


# --- Queries ---

def profile(place):
    path = place.data / "company.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def rows(place, name):
    """Return a table in the upload format."""
    if name == "groups":
        return [{"group": group, "member": member} for group, members in profile(place).get("groups", {}).items() for member in members]
    if name == "messages":
        path = place.data / "messages.json"
        content = json.loads(path.read_text(encoding="utf-8"))["messages"] if path.exists() else []
        return [{"place": m["source"], **{column.name: m[column.name] for column in TABLES[name].columns if column.name != "place"}}
                for m in content]
    path = _file(place, name)
    if not path.exists():
        return []
    with open(path, encoding="utf-8", newline="") as file:
        return [{column.name: row.get(column.name, "") for column in TABLES[name].columns} for row in csv.DictReader(file)]


def documents(place):
    """Return the rules and contracts as {name: text}."""
    return {path.stem: path.read_text(encoding="utf-8") for path in sorted((place.data / "documents").glob("*.md"))}


def has_rules_called(title):
    """Check if a document with this title exists."""
    names = {_file_name(one).lower() for title, (name, _) in _by_title(settings.MINE).items() for one in (title, name)}
    return _file_name(title).lower() in names


def is_sample(name):
    """Check if a table is still the sample table."""
    mine, sample = (sorted(map(str, _rules_as_rows(place) if name == "rules" else rows(place, name))) for place in (settings.MINE, settings.SAMPLE))
    return mine == sample != []


def places(place):
    """Return the message sources with their counts."""
    count = {}
    for row in rows(place, "messages"):
        count[row["place"]] = count.get(row["place"], 0) + 1
    return count


def _left_out(place):
    """Return the sources that are excluded."""
    agreed = profile(place).get("agreed_sources")
    return [one for one in places(place) if (PRIVATE.search(one) if agreed is None else one not in agreed)]


def missing(place):
    """Return what is still missing for a scan."""
    known, there = profile(place), {name: rows(place, name) for name in ("staff", "messages", "payroll")}
    problems = ["Give your company a name."] * (not known.get("name"))
    problems += [f"Upload the table “{table.title}”." for name, table in TABLES.items() if table.needed and not there[name]]
    if there["messages"] and not known.get("agreed_sources"):
        problems.append("Choose at least one place that the agent may read.")
    paid = {name for row in there["payroll"] for name in row["people"].split("; ")}
    if there["staff"] and (strangers := paid - {row["name"] for row in there["staff"]}):
        problems.append(f"The table “Payroll” names people who are not on the staff list: {_listed(sorted(strangers))}.")
    return problems


def anything_there():
    """Check if there is any uploaded data."""
    return bool(documents(settings.MINE)) or any(rows(settings.MINE, name) for name in TABLES)


def hints(place):
    """Return hints that do not block a scan."""
    if missing(place):
        return []
    with settings.at(place):
        staff, groups, found = company.staff(), profile(place).get("groups", {}), []
        senders = {company.who(row["from"], row["from_email"]) for row in rows(place, "messages")} - {*staff}
        if senders:
            found.append(f"These writers are not on the staff list, so they cannot approve anything: {_listed(sorted(senders))}.")
        receivers = {name for row in rows(place, "messages") for name in row["to"].split(", ")}
        unknown = {name for name in receivers if company.who(name) not in staff and name not in groups and name != company.EVERYONE}
        if unknown:
            found.append(f"The agent does not know these receivers: {_listed(sorted(unknown))}. If one is a team, add it to the groups.")
        if outsiders := {name for members in groups.values() for name in members} - {*staff}:
            found.append(f"These members of groups are not on the staff list: {_listed(sorted(outsiders))}.")
        if not documents(place):
            found.append("Without rules, the agent does not know how much notice to give before something ends.")
        if not systems.all_records():
            found.append("Without billing, access, payroll or services, the agent cannot see whether something is still running.")
    return found


# --- Export ---

def _csv(table, columns):
    text = io.StringIO(newline="")
    out = csv.writer(text, lineterminator="\r\n")
    out.writerows([columns, *([row.get(column, "") for column in columns] for row in table)])
    return text.getvalue()


def for_excel(table, columns):
    """Return a table as CSV for Excel, with a BOM. Formulas are escaped."""
    def harmless(value):
        text = "" if value is None else str(value)
        return "'" + text if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text
    return b"\xef\xbb\xbf" + _csv([{column: harmless(row.get(column)) for column in columns} for row in table], columns).encode()


def as_zip(place):
    """Return all files of a company as a ZIP file."""
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as folder:
        folder.writestr(HOW_TO, explanation())
        known = {key: value for key, value in profile(place).items() if key in ("name", "currency")}
        folder.writestr("company.json", json.dumps(known | {"left_out": _left_out(place)}, ensure_ascii=False))
        for name, table in TABLES.items():
            if content := rows(place, name):
                folder.writestr(f"{name}.csv", for_excel(content, [column.name for column in table.columns]))
        for name, text in documents(place).items():
            folder.writestr(f"rules/{name}.md", text)
    return data.getvalue()


def as_excel(place, only=None):
    """Return a company as an Excel file, or only one table of it."""
    known = profile(place)
    content = {"company": [{"company_name": known.get("name", ""), "currency": known.get("currency", "$"),
                            "places_left_out": "; ".join(_left_out(place))}],
               **{name: rows(place, name) for name in TABLES}, "rules": _rules_as_rows(place)}
    sheets = [(table.title, [(one.name, one.kind, f"{one.about}.{' Can be empty.' * (not one.needed)}") for one in table.columns], content[name])
              for name, table in ALL_SHEETS.items() if only in (None, name)]
    return excel.write([_how_to()] * (not only) + sheets)


def _how_to():
    """Create the sheet with the instructions."""
    names = ("sheet", "column", "what to write", "can be empty")
    lines = [("All sheets", "", "Replace the examples with your own rows, and keep the first row of each sheet. Then upload this file. "
                                "Only “Company”, “Staff” and “Messages” are needed. The other sheets can stay empty.", "")]
    lines += [(table.title, one.name, one.about + ".", "yes" * (not one.needed)) for table in ALL_SHEETS.values() for one in table.columns]
    return HOW_TO_SHEET, [(name, "text", "") for name in names], [dict(zip(names, line)) for line in lines]


def _rules_as_rows(place):
    """Return one row per rule section."""
    found = []
    for title, (_, text) in _by_title(place).items():
        first, *parts = re.split(r"(?m)^##[ \t]+", text.strip())
        parts = [("", first.partition("\n")[2] if first.startswith("# ") else first), *(part.partition("\n")[::2] for part in parts)]
        found += [{"document": title, "heading": heading.strip(), "text": rule.strip()} for heading, rule in parts if rule.strip()]
    return found


def explanation():
    """Describe all files and columns as text."""
    lines = ["HOW TO FILL IN THESE FILES", "",
             "Open the CSV files in Excel or in any other program for tables. Replace the examples with your own rows and keep",
             "the first row. Save them as CSV or as Excel files. Write dates like 2026-06-30.",
             "Then upload the files, one by one or all together as a ZIP file.", "",
             "You already have a list from another program? Usual headings work, too, such as “Client” or “Start date”.",
             "After the upload, the page shows how the agent read them.", ""]
    for name, table in TABLES.items():
        lines += [f"{name}.csv{'  (needed)' if table.needed else ''}", f"   {table.about}"]
        lines += [f"   - {column.name}: {column.about}.{'' if column.needed else ' (can be empty)'}" for column in table.columns] + [""]
    lines += ["rules/*.md  or  *.txt", f"   {RULES.about}",
              "   Start with a title such as “# House rules”, and put “## ” in front of the heading of each rule.",
              "   For a contract with one customer, put the word “contract” and the name of the customer in the title.", ""]
    return "\r\n".join(lines)


def _listed(names):
    names = [str(name) for name in names if name]
    more = len(names) - 8
    return ", ".join(names[:8]) + (f" and {more} more" if more > 0 else "")
