# Bellhaven · CRM reconciliation

**Which account should a sales team use after a care facility changes hands?** Bellhaven compares public listings with CRM records, shows the evidence behind each proposed change, and protects billing history when ownership changes.

[Run the offline demo](#run-the-offline-demo) · [See the results](#case-study) · [Explore the matching rules](#matching-and-billing-rules)

![The Bellhaven reviewer compares the published name and CRM name for a synthetic Mapleton facility, with a proposed correction and approve or reject controls.](review-preview.png)

*Offline demo with synthetic data. Built with Python, Flask, Beautiful Soup, SQLite and vanilla JavaScript.*

## Case study

A fictional senior care operator listed **35 communities** across its website. The CRM started with **121 accounts** spanning multiple parent companies. A directory-only import would have missed one location announced on the homepage.

| Review outcome | Result |
| --- | --- |
| Facility matches after review | **34 of 35** linked to distinct accounts under the correct parent |
| Decisions | **23 approved**, **2 rejected** for insufficient evidence |
| Financial history | **2** old accounts preserved with **$16,200** in combined open receivables |
| Repeat scans | **0** pending proposals on each of two unchanged runs |

The 23 approvals included eight field corrections, three direct parent changes, four missing accounts, two ownership changes with historical balances, three duplicate links and three records flagged for investigation. The six new accounts brought the final total to 127.

One location remained unresolved. Three accounts shared the same address and care type. None had a matching phone number or administrator, so the reviewer had no basis for choosing a single account. That case stays visible in **Investigate**.

## Run the offline demo

Use Python 3.10 or later. From the repository root on macOS or Linux, run the following commands.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python app.py demo --open
```

No CRM credentials are needed. The demo runs locally at [127.0.0.1:8787](http://127.0.0.1:8787). Stop it with Ctrl+C. On macOS, `bash Start.command` offers a menu of modes.

1. **Mapleton** · Compare the two names. The normalized address, phone and administrator match. Approve the name correction and look in **Decisions**.
2. **Greenlake** · Inspect the outstanding receivables. A change of ownership creates a new account and links the old one to it.
3. **Oakcrest** · Open **Investigate** to see why two plausible accounts block a write.
4. **Refresh sources** · Confirm that the decided item stays out of the queue. Demo decisions persist locally. Set `BELLHAVEN_STATE` to a fresh private directory to start again.

## Matching and billing rules

| Evidence | Decision |
| --- | --- |
| Same city and state, normalized street, and at least one matching ZIP, name or phone | Consider the record a candidate. Keep unit and house numbers. |
| Different billing street, but matching city, state, name, phone and ZIP | Allow a mailing address to differ from the facility address. |
| Multiple candidates | Rank name, phone, administrator and parent agreement. Hold close scores or weak identities for review. |
| Parent changes with positive revenue **and** open receivables | Create a current account. Set only `chow_current_account` on the historical account. |
| Either billing amount is zero | Propose changing the parent on the existing account. Missing amounts block the change. |
| Confirmed duplicate | Retain the strongest account. Mark the other inactive and link it with `duplicate_of_account`. |
| Missing from the public site | Propose **Needs Review** with a note. Absence alone cannot establish a sale or closure. |

## How it works

- [Source collection](source.py) follows directory pagination and homepage announcements, reads all care offerings and checks the published totals.
- [CRM adapter](crm.py) paginates accounts and contacts, maps field names and retries transient reads. Writes never retry automatically.
- [Matching logic](match.py) ranks candidate records and produces field-level proposals with supporting evidence.
- [Review workflow](workflow.py) stores snapshots in SQLite, rechecks each approval against fresh evidence and reads back the result. A decision key includes the evidence and proposed change. Changed evidence can reopen a case.
- [Local application](app.py) serves the queue on loopback and validates the origin and session of each action.

### Operating modes

| Command | Behavior |
| --- | --- |
| `python app.py demo --open` | Work with synthetic data offline. |
| `python app.py review --open` | Inspect the exercise data with decisions disabled. |
| `python app.py practice --open` | Apply decisions to a disposable local copy. |
| `python app.py scan` | Refresh the local snapshot without writing to the CRM. |
| `python app.py live --open` | Send approved changes to an authorized exercise CRM. |

The connected modes require an exercise credential. Use the hidden prompt or inject `BELLHAVEN_TOKEN` from a secret manager. Keep the credential, private workspace HTML, exports and `.state/` out of version control. The [daily schedule](daily.cron) is an example for a read-only scan at 06:15 local time. Configure absolute paths and use the same private state as the reviewer.

### Verification and limits

Run `python -m unittest -v` for 21 offline tests. They cover incomplete crawls, conflicting identities, changed balances, approval checks, interrupted writes and repeated runs.

The local ledger is designed for one reviewer. A fresh installation has no rejection history. After an interrupted create, **Verify & resume** checks for an existing result before continuing and never repeats the create request. Server-side idempotency keys and conditional writes would further reduce the risk of concurrent edits.

This portfolio project uses fictional assessment data. ChatGPT and Codex assisted with implementation, testing and review. The running application requires no AI service.
