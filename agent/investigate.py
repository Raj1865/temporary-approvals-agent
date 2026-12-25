"""Evidence collection for a single approval.

The model chooses the look-ups. Required checks always run in code.
"""
import json
import re
from dataclasses import dataclass, field
from typing import Literal

from langchain.agents import create_agent
from langchain.agents.middleware import AgentMiddleware, ToolCallLimitMiddleware
from langchain_core.messages import HumanMessage, ToolMessage
from langchain_core.tools import tool
from pydantic import BaseModel, create_model

from . import company, connect, systems
from .ai import plain_errors
from .read import A_LENGTH, NAMES_A_DATE, YesNo, as_date, as_number
from .search import MESSAGE, RULE

INVESTIGATE = """You check one temporary approval at a company. Find out three things with the tools:
1. Its record in the company's systems, to see whether it is still running.
2. Whether a later message gave it more time, made it permanent, or shows that the event that ends it has happened.
3. The company rule or customer contract that says how much notice to give before it ends.

Read each result and decide what to check next. If a look-up finds nothing, try another name. If the approval ends with an event, search for news about that event. When you have checked all three, reply with the word: done."""

# Effects of a later message.
MORE_TIME, PERMANENT, STOPS, SAYS_NOTHING = (
    "it goes on for longer", "it stays for good", "it ends or has ended", "the message does not say")
EVENT = "the event that ends it has happened"

KEEPS_IT = re.compile(r"\b(keep\w*|kept|extend\w*|extension|extra time|more time|longer|until|till|permanent\w*|for good|"
                      r"continu\w*|stay\w*|going|remain\w*|another|further|carry on|renew\w*|always|forever|still|as long as|"
                      r"no end|open-ended)\b", re.IGNORECASE)

# Two wordings of the same question, to reduce missed events.
HAPPENED = ('Something was agreed "until {}". Does this message show that this moment has now come?',
            'Does this message show that this has happened: "{}"?')

COMPARE = f"""A company gave a temporary approval. A later message may say something about it. Say what happens to the approval according to that later message.

- "{MORE_TIME}": the writer extends it, or keeps it after it should have ended
- "{PERMANENT}": the writer says that it is permanent now
- "{STOPS}": the writer says that it ends, has ended or was taken off
- "{SAYS_NOTHING}": the message is about something else, sets the approval up, or only mentions it

One customer can have several things at once, such as a discount and a free service. A message about the discount says nothing about the free service.

about: first write in a few words what the later message is about.
new_end_date: the new last day as YYYY-MM-DD, only when the writer extends it to a date. Otherwise leave it empty."""


class LaterMessage(BaseModel):
    about: str
    what_happens: Literal[MORE_TIME, PERMANENT, STOPS, SAYS_NOTHING]
    new_end_date: str


GOES_ON = "something they already have goes on"

OUTSIDER = f"""Read a message from a customer or another outsider. Choose what fits best.

- "{GOES_ON}": the writer believes that their lower price, free service or login goes on, for longer or for good
- "something else": everything else, such as an order, a payment, a request for something new, or a thank-you

about: first write in a few words what the writer says about their price, service or login."""


class OutsiderSays(BaseModel):
    about: str
    says: Literal[GOES_ON, "something else"]


CHOOSE_RECORD = "Choose the system record that belongs to this temporary approval. Choose \"none\" if no record fits."

CHOOSE_RULE = """A temporary approval is going to end. Choose the rule that says how much notice to give, or how to end it.

Work through the rules one by one. A rule about customers does not cover staff, and a rule about pay does not cover customers. If no rule covers this, choose "none".

reason: first say in a few words which kind of approval this is and which rule covers it.
notice_days: the number of days' notice in the chosen rule. A week is 7 days and a month is 30 days. Use 0 if it says that no notice is needed."""

IN_WORDS = {
    "customer discount": "a price discount for a customer",
    "system access": "a login or access to a system",
    "extra pay": "a regular payment to staff on top of their wages",
    "free service": "a free service for a customer",
    "other": "the use of something that belongs to the company",
}


@dataclass
class Evidence:
    """Evidence for one approval, and the steps taken."""
    records: dict = field(default_factory=dict)
    messages: dict = field(default_factory=dict)
    rules: dict = field(default_factory=dict)
    steps: list = field(default_factory=list)

    def steps_to_show(self, used):
        """Return the steps for the UI. Results of other approvals are only counted."""
        shown = []
        for step in self.steps:
            named = [title for id, title in step["found"].items() if id in used]
            others = len(step["found"]) - len(named)
            if others:
                named.append(f"{others} {'other' if named else 'result'}{'s' * (others != 1)} that did not fit")
            shown.append({"did": step["did"], "found": named or ["Nothing found"]})
        return shown


class Toolbox(AgentMiddleware):
    """Read-only tools for one approval. Logs every step and skips repeated calls."""

    def __init__(self, search, messages, rules, found):
        super().__init__()
        self.evidence, self.done = Evidence(), set()

        @tool(response_format="content_and_artifact")
        def search_messages(question: str):
            """Search the messages that came after the approval by meaning. Returns the closest ones."""
            # Only later messages can change an approval.
            texts = search.find(question, [MESSAGE], since=found.message.date, leave_out=[found.message.id])
            later = [messages[text.metadata["id"]] for text in texts]
            return "\n\n".join(m.as_text() for m in later) or "There are no later messages.", later

        @tool(response_format="content_and_artifact")
        def search_rules(question: str):
            """Search the company's rules and customer contracts by meaning. Returns the closest ones."""
            fitting = [rules[text.metadata["id"]] for text in search.find(question, [RULE], count=3)]
            return "\n\n".join(f"{r.title}\n{r.text}" for r in fitting), fitting

        self.tools = [*connect.tools_for_ai(), search_messages, search_rules]

    def wrap_tool_call(self, request, handler):
        """LangChain hook for each tool call."""
        call = request.tool_call
        return self._once(call["name"], call["args"], lambda: handler(request)) or ToolMessage(
            "You already did this. Check something else, or reply: done.", tool_call_id=call["id"])

    def check(self, name, /, did=None, **wanted):
        """Run a required check, unless the model already did."""
        call = {"type": "tool_call", "id": "check", "name": name, "args": wanted}
        self._once(name, wanted, lambda: next(t for t in self.tools if t.name == name).invoke(call), did)

    def _once(self, name, wanted, run, did=None):
        this = (name, json.dumps(wanted, sort_keys=True).lower())
        if this in self.done:
            return None
        self.done.add(this)
        answer = run()
        question = wanted.get("name") or wanted.get("question") or ""
        if name == "look_up":
            found = connect.records_in(answer.artifact) if answer.artifact else []
            self.evidence.records.update({r.id: r for r in found})
            did, titles = f"Looked up “{question}” in the {wanted.get('system')} system", {r.id: r.title for r in found}
        elif name == "search_messages":
            self.evidence.messages.update({m.id: m for m in answer.artifact or []})
            did = did or f"Searched later messages for “{question}”"
            titles = {m.id: f"{m.subject} ({systems.day(m.date)})" for m in answer.artifact or []}
        elif name == "search_rules":
            self.evidence.rules.update({r.id: r for r in answer.artifact or []})
            did, titles = f"Searched rules and contracts for “{question}”", {r.id: r.title for r in answer.artifact or []}
        else:                       # unknown tool name
            return answer
        self.evidence.steps.append({"did": did, "found": titles})
        return answer


def notice_in_days(wanted, rule_text):
    """Validate the notice period against the rule text. Falls back to the longest period in the rule."""
    days = {"day": 1, "week": 7, "month": 30, "year": 365}
    stated = [as_number(number) * days[unit.lower()] for number, unit in A_LENGTH.findall(rule_text)]
    if wanted == 0 or wanted in stated:
        return wanted
    return max(stated) if stated else wanted if str(wanted) in re.findall(r"\d+", rule_text) else 0


def could_keep(text):
    """Check if a message contains words for an extension."""
    return bool(KEEPS_IT.search(text) or NAMES_A_DATE.search(text))


def describe(found):
    """Describe the approval for the model."""
    ends = found.end_date or found.end_event or "no end was given"
    return (f"Temporary approval\nWhat: {found.what}\nFor: {found.given_to}\nKind: {found.kind}\n"
            f"Approved by: {found.approver} on {found.message.date}\nShould end: {ends}\n"
            f"Words used: {found.quote}")


class Investigator:
    def __init__(self, ai, search, messages, rules):
        self.ai = ai
        self.search = search
        self.messages = {m.id: m for m in messages}
        self.rules = {r.id: r for r in rules}

    def collect(self, found):
        """Run the agent, then the required checks."""
        toolbox = Toolbox(self.search, self.messages, self.rules, found)
        system = systems.SYSTEM_FOR_KIND.get(found.kind)
        task = describe(found) + f"\n\nToday is {company.today()}."
        if system:
            task += f" Records of this kind are in the {system} system."
        agent = create_agent(self.ai.model, system_prompt=INVESTIGATE, name="investigator", middleware=[
            *self.ai.guards, toolbox, ToolCallLimitMiddleware(run_limit=8, exit_behavior="end")])
        with plain_errors():
            agent.invoke({"messages": [HumanMessage(task)]})

        # Required checks.
        if system and not any(r.system == system for r in toolbox.evidence.records.values()):
            toolbox.check("look_up", system=system, name=f"{found.given_to} {found.what}")
        toolbox.check("search_messages", question=f"{found.given_to} {found.what}")
        toolbox.check("search_messages", question=f"{found.message.subject}\n{found.message.text}",
                      did="Searched for later messages like the first one")
        if found.end_event:
            toolbox.check("search_messages", question=found.end_event)
        toolbox.check("search_rules", question=f"notice before {IN_WORDS[found.kind]} ends for {found.given_to}")
        toolbox.check("search_rules", question=found.what)
        return toolbox.evidence

    def yes(self, message, question):
        return self.ai.fill_in(YesNo, "Answer yes or no.", f"{message.as_text()}\n\n{question}").answer == "yes"

    def compare(self, found, message):
        """Return the effect of a later message and the new end date. The effect is None if the message is not related."""
        effect, new_end = self._effect(found, message)
        # External senders cannot change an approval, but their claims are reported.
        if (effect in (None, SAYS_NOTHING) and message.sender not in company.staff() and could_keep(message.text)
                and self.ai.fill_in(OutsiderSays, OUTSIDER, message.text).says == GOES_ON):
            return MORE_TIME, None
        return effect, new_end

    def _effect(self, found, message):
        """Determine the effect with several short questions."""
        this = f"{found.given_to}: {found.what}"
        if found.end_event and any(self.yes(message, question.format(found.end_event)) for question in HAPPENED):
            return EVENT, message.date
        if not self.yes(message, f"Is this message about {this}?"):
            return None, None
        ends = found.end_date or found.end_event or "no date given"
        answer = self.ai.fill_in(
            LaterMessage, COMPARE, f"The approval\n{this}. Approved by {found.approver} on {found.message.date}. "
                     f"It should end: {ends}.\n\nThe later message\n{message.as_text()}")
        effect = answer.what_happens
        # An extension needs matching words and a second confirmation.
        if effect in (MORE_TIME, PERMANENT) and not (could_keep(message.text) and self.yes(
                message, f"Does the writer clearly say that they extend or keep this: {this}? "
                         "Setting it up for the first time, or saying thank you for it, does not count.")):
            effect = SAYS_NOTHING
        return effect, as_date(answer.new_end_date) if effect == MORE_TIME else None

    def choose_record(self, found, records):
        """Return the system record of the approval. The model is only asked if several match."""
        if len(records) < 2:
            return records[0] if records else None
        listed = "\n".join(f"{r.id}: {r.title}, since {r.started_on}" for r in records)
        form = create_model("ChosenRecord", record=(Literal[*(r.id for r in records), "none"], ...))
        chosen = self.ai.fill_in(form, CHOOSE_RECORD, f"{describe(found)}\n\nRecords\n{listed}").record
        return next((r for r in records if r.id == chosen), None)

    def find_record(self, found):
        system = systems.SYSTEM_FOR_KIND.get(found.kind)
        return self.choose_record(found, connect.look_up(system, f"{found.given_to} {found.what}")) if system else None

    def choose_rule(self, found, evidence):
        """Return the matching rule and its notice period in days."""
        rules = sorted(evidence.rules.values(), key=lambda r: r.id)     # stable order
        contracts = [r for r in rules if "contract" in r.title.lower()]
        own_contract = [r for r in contracts if systems.words(found.given_to) & systems.words(r.title)]
        general = [r for r in rules if r not in contracts]
        # The customer's own contract comes first. Other contracts are ignored.
        for group in (own_contract, general):
            if not group:
                continue
            listed = "\n\n".join(f"{r.id}: {r.title}\n{r.text}" for r in group)
            form = create_model("ChosenRule", reason=(str, ...), rule=(Literal[*(r.id for r in group), "none"], ...),
                                notice_days=(int, ...))
            answer = self.ai.fill_in(
                form, CHOOSE_RULE, f"The approval: {IN_WORDS[found.kind]}. {found.given_to}: {found.what}.\n\nRules\n{listed}")
            if answer.rule in evidence.rules:
                rule = evidence.rules[answer.rule]
                return rule, notice_in_days(answer.notice_days, rule.text)
        return None, 0
