# Runbook: personal data was lost, read or changed

Use this when someone who should not have it may have seen, copied, changed or deleted personal data kept by Stonks: email addresses, names, portfolios, orders, trades, tax settings, chats, broker keys or the security log. A lost backup, a stolen PC, a leaked admin token or a bug that showed one person another person's portfolio all count.

EU data protection law (GDPR Articles 33 and 34) asks the data controller to tell the data protection authority within 72 hours, and to tell the people affected without delay when they are put at high risk. This page is the way to do both. It is not legal advice. Ask a lawyer when you are not sure.

```mermaid
flowchart LR
  A[breach found] --> B[1 contain]
  B --> C[2 find out what was reached]
  C --> D[3 write the record]
  D --> E{risk to people?}
  E -- yes --> F[4 tell the authority, 72 hours]
  E -- high --> G[5 tell the people affected]
  E -- no --> H[record only]
```

## Who decides

The owner of the install is the data controller (owner decision QUAL9). The owner decides whether there is a risk to people, whether to tell the authority, and what the people affected are told. The owner signs the notice.

When the owner cannot be reached, any admin does steps 1 to 3 at once, and keeps trying to reach the owner. The 72 hours do not wait for the owner: if the owner is still away when 48 hours have passed, the admin sends the notice to the authority in the owner's name and says so in it.

Start the clock when someone first had good reason to think personal data was reached. Write that time down first.

## 1. Contain

Do the steps of [the security incident runbook](security-incident.md) that fit the case: stop trading, sign out every session, revoke tokens, change keys. Stopping more data from leaving comes before finding out what already left.

Keep what shows what happened. Export the audit log as CSV (System, Audit log), and keep the app's log files and the backup from before the breach. Do not delete or restore anything until you have copies.

## 2. Find out what was reached

Answer these, as far as you can now. You can send the notice before every answer is known and add the rest later.

- What happened, and when it started and ended.
- Which kinds of data: account details, portfolios and trades, tax settings, chats, broker keys, the security log.
- Whose data, and how many people. `uv run stonks users list` lists the accounts. The audit log shows who signed in and what was read or changed.
- Whether the data was encrypted where it was reached. Backups and broker keys are encrypted. A lost encrypted backup with its key kept safe is a low risk.
- What could happen to the people: money taken through a broker, fraud with their email, someone learning what they own.

## 3. Write the record

Every breach goes into the breach record, even a small one you do not report (Article 33(5)). Keep it with the owner's papers, outside Stonks and outside this public repository. One entry for each breach:

| Field | What to write |
|---|---|
| Found | Date and time, and who found it |
| What happened | The facts from step 2 |
| Data and people | The kinds of data, and how many people |
| Risk | None, some, or high, and why |
| Done | What was done to contain it and to stop it happening again |
| Authority told | Date and time, and the reference you got, or why not |
| People told | Date, how, and what they were told, or why not |

## 4. Tell the authority within 72 hours

Tell the data protection authority of the country where the owner runs the install, unless the breach is unlikely to put anyone at risk. A breach that only reached encrypted data whose key is safe is usually unlikely to put anyone at risk. If you are not sure, tell them.

Use the authority's own breach form on its website. Give:

- What happened, the kinds of data, and about how many people and records.
- The owner's name and how to reach them.
- What may happen to the people.
- What was done and will be done, including what people can do to protect themselves.

Past 72 hours, send it anyway and say why it is late. Add facts later as you learn them.

## 5. Tell the people affected

Tell each person whose data was reached when the risk to them is high: broker keys, passwords, or portfolios and trades that others could use against them. Tell them without delay, and do not wait for the authority to answer.

Write to each person at the email address of their account, one email each, never one email with every address in it. Someone who also uses Telegram or push alerts can get a short note there pointing to the email. A person whose account is deleted is told only when their address is still known.

Say, in plain words:

- What happened and when.
- Which of their data was reached.
- What may happen to them.
- What was done, and what they should do now: change their password, revoke their API tokens, check their broker account and its keys, and watch for emails that pretend to be from Stonks.
- Who to ask: the owner, at the contact address on the contact page.

You do not need to tell each person when the data was encrypted and the key is safe, or when the risk is gone because of what you did. Write in the record why you did not.

## After

- Close the record with what was learned.
- If a control was missing, add it to the gaps in the [threat model](../threat-model.md#open-gaps).
- Read this page again after any breach and change what did not work.
