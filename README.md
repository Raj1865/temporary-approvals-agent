# Temporary Approvals Agent

Companies say yes to many things "just for now": a discount until June, extra pay for three months, a login for a contractor. The yes is in a message, but no system knows the end date. So it simply goes on, and nobody notices.

This agent reads the company's messages, finds these approvals, and checks in the company's systems whether they are still running. Then it asks the person who said yes: end it, extend it, or keep it? Nothing changes until that person decides. People can also ask the agent questions, and each answer shows the texts that prove it.

![The dashboard shows what was paid after the agreed end, month by month, and who has to decide](docs/dashboard.png)

In the demo company it reads 39 messages and finds 15 temporary approvals. Nine need a decision:

- **$202,080** was given away or paid after the agreed end dates.
- **4 logins** are still open. One gives a contractor who left long ago full control of the warehouse system.

It is built with LangChain, LangGraph, RAG and MCP, and the AI runs on your own computer. The demo company, its people and its messages are made up. You can also upload the data of your own company, as Excel or CSV files.

## Start it

You need Windows and [Python](https://www.python.org) 3.11 or newer. It was tested on Windows 11 with Python 3.11.

Double-click `start.bat`. If the Python packages are missing, it asks before it downloads them (about 120 MB, into the folder `.venv`).

The demo comes with a finished scan, so you can click through it straight away. Three things need the [Ollama](https://ollama.com) app: a new scan, the page "Ask" and the page "Test a message". They were tested with a graphics card with 8 GB. On a new computer, install Ollama and get the two free AI models:

```powershell
ollama pull qwen3:8b
```

```powershell
ollama pull nomic-embed-text
```

## A five-minute demo

In the menu, "Viewing as" shows the app through the eyes of another person.

1. **Dashboard** as Hannah Lindqvist, the managing director. The red bars show how long things went on after the agreed end.
2. **My decisions** as Maya Fernandes. On the card of Corvane Retail, the red word "Careful" shows that a customer tried to give the AI a secret order. Open "How the agent found this" to see its steps. Then choose "End it", look at the preview, and confirm.
3. **Ask**, still as Maya: "How much did we lose with Corvane Retail?" Open the sources. Then ask the same as Femi Adeyemi. Femi may not read these texts, so the agent finds nothing.
4. **My decisions** as Grace Whitfield: end the night crew allowance. Then, as Femi, who works nights, raise a concern. The change is now on hold.
5. As Grace again, choose "Extend it" with a new date and write Femi an answer. Everyone on the night crew gets an update.
6. **Test a message**. Write your own, or try to trick the AI.
7. **Company data**. Choose "Set up your company", then "Fill in the sample company for me", then "Start the scan". The agent reads a second company in about a minute.

"Start the demo again" on the page "Company data" clears all decisions.

![A decision: the evidence, the rule, and what happens after a click](docs/decision.png)

## Use your own data

On the page "Company data", choose "Set up your company".

1. **Get the sample files**, as one Excel file or as CSV and text files. They show the right form, with a few example rows, and explain every column.
2. **Upload your files**: Excel or CSV for tables, TXT or MD for rules and contracts, or everything in one Excel or ZIP file. In Excel, each sheet can hold one table. Two tables are enough to start: staff and messages. With billing, access, payroll and services, the agent also sees what is still running and what it costs. Lists from other programs work too, if they have usual headings such as "Client" or "Start date". The page shows how the agent read them.
3. **Correct mistakes.** If something is wrong with a table, the page names the row and the reason, and does not save that table. You can also change the tables on the page.
4. **Choose what the agent may read.** Under "Settings" is a list of all places that your messages come from. Places that sound private, such as "Direct messages", are left out. Leave out everything else that people did not agree to share.
5. **Start the scan.** It runs in the background and takes about 5 seconds for each new message.

Your files stay in the folder `my_data` on your computer. Git leaves this folder out, so it does not get to GitHub. "Delete my data" removes everything.

![The page "Company data": sample files, upload, and a check of every table](docs/company_data.png)

## What it is built with

| What companies ask for today | How this project does it | Code |
|---|---|---|
| Workflows with LangGraph | Three of them: a scan, a decision and a question. Decisions are saved, so they can wait for months and survive a restart | [scan.py](agent/scan.py), [decide.py](agent/decide.py), [ask.py](agent/ask.py) |
| An AI agent with LangChain | It plans its own look-ups in billing, access, payroll and services, reads each result, and decides what to check next | [investigate.py](agent/investigate.py) |
| RAG | Qdrant, a vector database, searches by meaning and by words at once. It leaves out what the person may not read | [search.py](agent/search.py) |
| Gen AI that keeps data private | Qwen3 8B runs on your own computer, for free. You can switch to Claude on the page "AI model" | [ai.py](agent/ai.py) |
| Answers that people can check | A second look compares each sentence with its source. If it is not proven, the AI writes it again, says that it found nothing, or shows a warning | [ask.py](agent/ask.py) |
| People in charge | The workflow stops and waits for the responsible person | [decide.py](agent/decide.py) |
| MCP, the open standard for tools | The company's systems are behind an MCP server. The AI only gets tools that read. Without a confirmed decision, the systems refuse a change | [mcp_server.py](agent/mcp_server.py) |
| Protection against tricks | It notices messages that give orders to an AI (prompt injection), and shows them to a person | [guard.py](agent/guard.py) |
| Your own data | Excel and CSV files are checked row by row. The demo and your company never mix: each has its own files, search index and decisions | [upload.py](agent/upload.py), [excel.py](agent/excel.py), [settings.py](agent/settings.py) |
| Measured quality | Fixed questions with known answers show whether a change makes the agent better or worse | [quality.py](tests/quality.py) |
| Monitoring | Steps, times, tokens and errors of the last runs. It never records what a message says | [trace.py](agent/trace.py) |

Ordinary code checks the AI: a quote and a date must really be in the message, a notice period must be in the rule, and an amount in an answer must belong to the right name. Sums are never left to the AI.

Why so much care? In [LangChain's survey on building agents](https://www.langchain.com/state-of-agent-engineering) (1,106 answers, late 2026), the two biggest hurdles were security and compliance (33%) and quality (28%).

## What changes for people

| | Today | With the agent |
|---|---|---|
| Maya, Sales Director | Finds out by chance, years later, that a customer still gets 10% off | Gets one question, with the old message, the cost so far and the rule from the contract |
| Arjun, IT Manager | Old logins stay open until something goes wrong | Sees each one with its last use, and can close it at once |
| Femi, night crew | Extra pay stops one day without a word | Is told 30 days before, and can object |

## People stay in control

- Only the person who gave the approval can decide. If they have left, their manager decides.
- Before anyone confirms, the agent shows the last day, the money and the note. Every word of the note can be changed.
- Customers and staff get the notice that the contract or the company rule asks for.
- Staff have 14 days to object when their pay would change. Their pay stays as it is until they get an answer.
- People see only their own approvals and those of their team. The answers on the page "Ask" also use only what that person may read.
- The agent reads only the places on an agreed list. In the demo, it leaves two private messages alone.
- Every step is in the audit log, and a decision can be taken back.

## How good is it?

Three more made-up companies test the agent on messages that it had never seen. The right answers were written before the agent read them.

| Company | Messages | Right on the first try | After fixing the causes |
|---|---|---|---|
| Brightfen Packaging, used to build the agent | 39 | not a fair test | 15 of 15 |
| Oakhollow Clinics | 21 | 10 of 12, and 1 false alarm | 12 of 12 |
| Larkmoor Storage | 23 | 10 of 12, and 1 false alarm | 12 of 12 |
| Thistledown Events, after the change to LangGraph | 25 | 11 of 12 | 12 of 12 |

The first-try numbers are the fair ones: 31 of 36, with 2 false alarms. So the agent will sometimes be wrong, which is one more reason why people decide.

"Right" means the right person, money and end date. An end date that is one day off still counts, which happened with 2 of 45 dates.

| Also tested | Right |
|---|---|
| Messages with hidden orders for an AI in these companies are noticed | 3 of 3 |
| Their other messages are not suspected by mistake | 105 of 105 |
| More tricks: hidden orders for an AI are noticed | 22 of 24 |
| Harmless messages that sound like such orders are not suspected | 20 of 24 |
| The search finds the text with the answer among 129 texts, in the first five | 23 of 26 |
| Questions answered with the right fact, or rightly not answered | 21 of 22 |
| The same, with questions that were not used to improve the agent | 17 of 20 |

Four of the 42 questions went wrong. Three times, the agent said "I could not find this", although it may read the text. Once, it wrote something true that did not answer the question. It made nothing up in this run. But in an earlier one, an answer named a customer who did not belong in it, so do open the sources.

These numbers can change by one or two from run to run, because a small AI does not always answer the same. The page "How it works" shows the latest ones.

The program has about 250 tests. They need no AI and take a minute or two. On GitHub, they run by themselves after every change:

```powershell
.venv\Scripts\python.exe -m pytest
```

To measure the quality again, which needs the Ollama app and takes about ten minutes:

```powershell
.venv\Scripts\python.exe -m tests.quality
```

## Use Claude instead

You can choose Claude Opus 5.6 on the page "AI model". Then messages are sent to Anthropic, and each scan and each question costs money. Email addresses, card numbers and bank account numbers are taken out first.

- Sign in with [`ant auth login`](https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart), or set `ANTHROPIC_API_KEY` to a key from the [Claude Console](https://platform.claude.com).
- This model needs an account that allows 30-day data retention.
- If a safety check stops a request, another Claude model answers it. You can switch this off in [ai.py](agent/ai.py).
- This option was tested against a stand-in, not yet against the real service.

## Limits

- The four company systems are small tables, in the demo and in your own data. A real company would connect its own systems through MCP.
- It was tested with five made-up companies. With real messages, expect more mistakes at first, and check what it finds.
- There is room for the demo and one company of your own. Very old Excel files (`.xls`) have to be saved as `.xlsx` first.
- Notes appear in the app. They are not sent by email.
- There is no sign-in, so anyone who opens the app can act as anyone. It only opens on your own computer.
- It finds only what was written down. A yes on the phone stays invisible.
- It does not notice every trick. That is why the AI itself cannot change anything, and only a message from someone who may decide can extend an approval.
- You start each scan yourself. In real use it would run every night.

## What is where

| Folder | What is in it |
|---|---|
| [agent](agent) | The agent: reading, looking things up, deciding, searching, answering, uploading |
| [screens](screens) and [app.py](app.py) | The pages of the app and their look |
| [data](data) | The demo company, with its finished scan |
| [samples](samples) | The sample files that you can download in the app |
| [tests](tests) | The tests, the three other companies, and the measured quality |
| `workspace` and `my_data` | What the agent saves about the demo, and your own files. They only exist on your computer |
