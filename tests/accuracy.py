"""Compare a scan with the expected results.

    python -m tests.accuracy                 last scan of the demo company
    python -m tests.accuracy second          scan and check the second company (also: first, third, fourth)
    python -m tests.accuracy third claude    same with Claude
"""
import json
import sys
from datetime import date
from pathlib import Path

from agent import ai, scan, settings

HERE = Path(__file__).resolve().parent
COMPANIES = {name: settings.Place(name, data, folder / "workspace") for name, data, folder in [
    ("first", settings.PROJECT / "data", HERE),
    *((name, HERE / f"{name}_company", HERE / f"{name}_company") for name in ("second", "third", "fourth"))]}


def work_in(name):
    """Use the data of a test company with a separate workspace. Returns the expected results."""
    settings.use(COMPANIES[name])
    return json.loads((COMPANIES[name].workspace.parent / "answers.json").read_text(encoding="utf-8"))


def compare(result, answers):
    """Return the report lines and the number of correct approvals."""
    found = {a["id"]: a for a in result["approvals"]}
    lines, right = [], 0
    for key, want in answers.items():
        got = found.pop(key, None)
        if got is None:
            lines.append(f"MISSED  {want['what']}")
            continue
        wrong = [f"{name}: got {got[name]}, should be {want[name]}"
                 for name in ("status", "money", "owner", "notice_days") if name in want and got[name] != want[name]]
        # "claims" are statements by people who may not decide, "warnings" are prompt injections.
        # Both must be reported and must not change anything.
        for kind in ("claims", "warnings"):
            ids = [note["message_id"] for note in got[kind]]
            if ids != want.get(kind, []):
                wrong.append(f"{kind}: got {ids}, should be {want.get(kind, [])}")
        # Allow one day of difference, e.g. for "three weeks from today".
        if (got["end"] is None) != (want["end"] is None) or (
                want["end"] and abs((date.fromisoformat(got["end"]) - date.fromisoformat(want["end"])).days) > 1):
            wrong.append(f"end: got {got['end']}, should be {want['end']}")
        right += not wrong
        lines.append(f"{'WRONG ' if wrong else 'right '}  {want['what']}" + "".join(f"\n          {w}" for w in wrong))
    lines += [f"EXTRA   {a['title']} (not a temporary approval)" for a in found.values()]
    return lines, right


def main():
    name = next((name for name in COMPANIES if name in sys.argv[1:]), None)
    if name:
        answers = work_in(name)
        result = scan.run(ai.CHOICES["claude" if "claude" in sys.argv else "local"]())
    else:
        answers = json.loads((HERE / "answers.json").read_text(encoding="utf-8"))
        result = scan.last_scan() or sys.exit("There is no scan yet. Run: python -m agent.scan")
    lines, right = compare(result, answers)
    print("\n".join(lines))
    print(f"\n{result['company']}: {right} of {len(answers)} completely right, read by {result['ai']} in {result['seconds']} seconds")


if __name__ == "__main__":
    main()
