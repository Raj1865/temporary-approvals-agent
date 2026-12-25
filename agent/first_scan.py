"""Prepared scan of the demo company.

Run "python -m agent.first_scan" to replace it with the last demo scan.
"""
import json
import sys
import threading

from . import database, scan, settings

# Log and trace entries that belong to a scan.
KEPT = {"history": "SELECT at, who, what, about FROM history WHERE who = 'Agent' AND (about IS NULL OR about LIKE 'message %') ORDER BY id",
        "trace": "SELECT * FROM trace WHERE run LIKE 'scan %' ORDER BY started"}
_lock = threading.Lock()


def _file():
    return settings.here().data / "first_scan.json"


def unpack():
    """Copy the prepared scan to the workspace if there is no scan yet."""
    with _lock:                     # two windows can open at the same time
        if scan.last_scan() or not _file().exists():
            return
        content = json.loads(_file().read_text(encoding="utf-8"))
        with database.open_database() as db:
            for table in KEPT:
                for row in content[table]:
                    db.execute(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", list(row.values()))
        settings.here().last_scan.write_text(json.dumps(content["result"], indent=2, ensure_ascii=False), encoding="utf-8")


def pack():
    content = {"result": scan.last_scan()} | {table: database.rows(query) for table, query in KEPT.items()}
    _file().write_text(json.dumps(content, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    if not scan.last_scan():
        sys.exit("There is no scan yet. Run: python -m agent.scan")
    pack()
    print(f"Saved as {_file().name}")
