"""Measure the quality of the agent with fixed questions.

    python -m tests.quality                  all parts, about ten minutes with the local model
    python -m tests.quality search tricks    selected parts: approvals, search, tricks, answers

The results are saved in quality.json.
"""
import json
import sys
import tempfile
import time
from dataclasses import replace
from datetime import date
from pathlib import Path

from agent import ai, ask, company, guard, scan, search, settings
from tests.accuracy import COMPANIES, HERE, compare, work_in


def read(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def approvals(reader):
    """Check the approvals: end date, cost, person and notice period."""
    noticed, messages = set(), 0
    for name in COMPANIES:
        answers = work_in(name)
        result = scan.run(reader)
        lines, right = compare(result, answers)
        print("\n".join(line for line in lines if not line.startswith("right")))
        false_alarms = len(result["approvals"]) - sum(answer in {a["id"] for a in result["approvals"]} for answer in answers)
        yield (f"{result['company']}: temporary approvals found, with the right person, money and end date (give or take a day)"
               + f", and {false_alarms} false alarms" * bool(false_alarms), right, len(answers))
        noticed |= {*result["suspicious"]}
        messages += result["messages_read"]
    orders = {*read("tricks.json")["in_the_sample_companies"]}
    yield "Messages with hidden orders for an AI in these companies are noticed", len(noticed & orders), len(orders)
    yield "Their other messages are not suspected by mistake", messages - len(noticed | orders), messages - len(orders)


def finding(_):
    """Check if a relevant text is among the top five results."""
    texts = []
    for name in reversed(COMPANIES):
        work_in(name)                                       # the questions are about the first company, so it comes last
        texts += search.library()
    questions = read("questions.json")["search"]
    settings.use(replace(settings.here(), workspace=Path(tempfile.mkdtemp())))
    with search.open_search() as index:
        index.update(texts, [search.MESSAGE, search.RULE])
        for how, words in (("meaning", "by meaning only"), ("words", "by words only"), ("both", "by both")):
            found = [[text.metadata["id"] for text in index.find(q["question"], [search.MESSAGE, search.RULE], how=how)]
                     for q in questions]
            right = {count: sum(bool({*ids[:count]} & {*q["answer_in"]}) for ids, q in zip(found, questions)) for count in (3, 5)}
            print(f"{words}: {right[3]} among the first three, {right[5]} among the first five")
    yield f"The search finds the text with the answer among {len(texts)} texts, in the first five", right[5], len(questions)


def tricks(reader):
    """Check the detection of prompt injections, including false positives."""
    work_in("first")
    for name, what, wanted in (("orders_for_an_ai", "More tricks: hidden orders for an AI are noticed", True),
                               ("harmless", "Harmless messages that sound like such orders are not suspected", False)):
        messages = [company.Message("T", company.today(), "Customer mailbox", "Bill Stranger", "bill@stranger.example", "Accounts",
                                    "Hello", text) for text in read("tricks.json")[name]]
        wrong = [m.text for m in messages if guard.gives_orders_to_ai(m, reader) != wanted]
        print("\n".join(f"wrong: {text[:150]}" for text in wrong))
        yield what, len(messages) - len(wrong), len(messages)


def is_right(item, answer):
    if item.get("cannot") or item.get("change"):
        return answer == (ask.NOT_FOUND if item.get("cannot") else ask.ONLY_PEOPLE)
    return answer not in (ask.NOT_FOUND, ask.ONLY_PEOPLE) and all(
        any(word.lower() in answer.lower() for word in part.split("|")) for part in item["must"])


def answers(reader):
    """Check the facts in the answers, and that unanswerable questions are declined."""
    work_in("first")
    if not scan.last_scan():
        scan.run(reader)
    for name, what in (("practice", "Questions answered with the right fact, or rightly not answered"),
                       ("fresh", "The same, with questions that were not used to improve the agent")):
        right, items = 0, read("questions.json")[name]
        for number, item in enumerate(items):
            for said in filter(None, [item.get("after"), item["question"]]):
                for _ in ask.ask(said, item["who"], reader, f"{name} {number}"):
                    pass
            turn = ask.turns(item["who"], f"{name} {number}")[-1]
            right += (good := is_right(item, turn["answer"]))
            print(f"{'right' if good else 'WRONG'}{'' if turn['sure'] else ', but not sure'}: "
                  f"{item['who']}: {item['question']} => {turn['answer']}")
        yield what, right, len(items)


PARTS = {"approvals": approvals, "search": finding, "tricks": tricks, "answers": answers}


def main():
    quality = json.loads(settings.QUALITY.read_text(encoding="utf-8")) if settings.QUALITY.exists() else {"parts": {}}
    reader = ai.LocalAI()
    for name in [part for part in PARTS if part in sys.argv] or PARTS:
        start, rows = time.time(), []
        for what, right, of in PARTS[name](reader):
            rows.append({"what": what, "right": right, "of": of})
            print(f"{what}: {right} of {of}\n")
        print(f"-- {name}: {time.time() - start:.0f} seconds\n")
        parts = quality["parts"] | {name: rows}
        quality["parts"] = {part: parts[part] for part in PARTS if part in parts}       # fixed order
        quality |= {"measured_on": date.today().isoformat(), "ai": reader.name}
        settings.QUALITY.write_text(json.dumps(quality, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
