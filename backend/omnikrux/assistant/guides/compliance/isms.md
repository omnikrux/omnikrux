---
title: "Policies, records and audits"
---
# Policies, records and audits

Besides checking OmniKrux itself ([the compliance process](https://omnikrux.com/docs/user/compliance/process)), the Compliance app keeps the company's side of ISO 27001 and SOC 2: policies people accept, records, evidence files and audit periods. It helps you meet the controls. Only an accredited auditor certifies a company.

## Policies

**Policies** holds templates in OmniKrux's own words, plus a system description. Change the text so it says what your company does, give it an owner and a review date, and save it. An Admin then presses **Publish…**, sees how many people will be asked to accept it, and confirms. A published version can't be withdrawn. A text that still has a blank such as `[Company]` cannot be published.

An Admin can also add a **company policy** of your own: a title, a text, an owner, a review date and the controls it covers. It is published, versioned and accepted like a template policy. An Admin can delete one that was never published; a published one stays.

Each control's page lists the uploaded files and the policies mapped to it, with their dates.

People accept the published version under **My tasks**. A new version asks them again. The count, such as "Accepted by 3 of 5 people", is over the people in your sign-in directory who count, once a [directory read](https://omnikrux.com/docs/user/sign-in#directory) is set up: someone who has never signed in is in it and sees the policy under My tasks after their first sign-in. Without a directory read the count is over the people who have signed in at least once. The page always says which list it counts over and when the directory was read, and says so when that read is more than two days old or the last read failed.

## Records

**Records** holds access review records, incidents, changes, restore tests, management reviews, internal audits, corrective actions, training and suppliers. A supplier has an owner and a **Next review** date: the list shows the soonest first, marks an overdue one, and an overdue supplier or policy review joins the weekly notice and the owner's Today agenda. **Risks** holds the company's risk register, with the accepted check issues below it. An Operator adds and changes records, an Admin deletes them. Audit periods take an Admin for both. A deleted record stays readable in the [audit log](https://omnikrux.com/docs/user/compliance/audit-log).

**Applicability** is the Statement of Applicability: for each Annex A control, whether it applies and why. The controls are grouped by Annex A theme and can be filtered to **Not answered**, **Applies** or **Excluded**. **Reopen** (Admin) clears an answer, and the audit log keeps what it said.

## Own frameworks

Under **Own frameworks**, an Operator can bring a list of rules of your own, such as a customer's security questionnaire. Paste the cells from Excel, or choose a CSV file (German Excel files with semicolons and umlauts work). The first row names the columns: `ref`, `title`, `text` and `controls`. In `controls`, write OmniKrux control ids, ISO 27001 Annex A numbers such as `5.1`, or SOC 2 criteria such as `CC1.3`, separated by commas.

The preview names every problem by row, such as a repeated reference or an unknown control, and nothing is saved until there is none. A cell starting with `=`, `+`, `-` or `@` is kept as text. Each item shows its controls and their state. An item counts as covered only when every control mapped to it is met, and an item with no control is shown as not mapped, never as passed. The page says how many items are covered and how many are not mapped. Two people changing the same mapping: the second is told it changed meanwhile. An Admin can remove a framework; controls, answers and evidence stay. The auditor's export adds one CSV per own framework.

## Evidence files

Under **Evidence**, an Operator uploads a file (25 MB at most), gives it a date and ticks the controls it is evidence for (type an id or a word to find one). Check a file before you upload it: you may not be able to remove it for a long time (see below). Files are stored encrypted in the app's database, so they are part of its backup. Downloads are written to the audit log.

An Admin can delete a file, giving a reason. The audit log keeps the file's name, fingerprint and the reason. Deleting is refused while an audit period that isn't closed covers the file's date, or while the audit trail retention still covers it: with records kept 400 days, a file dated or uploaded in the last 400 days stays, and with records kept for ever no file can be deleted.

## Audit periods

Under **Audits**, add a period with its framework, dates and status. While a period is planned or open, OmniKrux keeps audit records from its first day on, even when the retention setting is shorter. If the hub cannot be told about a period, the change is not saved.

For each period the page lists what every control has: files, records and policies dated in it, and passed checks from scans run in it. A control with nothing is listed first. Something on file is not the same as enough: the auditor decides that.

## Export for the auditor

An Auditor or Admin of Compliance downloads a period as a zip, in ISO 27001 layout (a folder per Annex A control, plus the Statement of Applicability) or SOC 2 layout (a folder per criterion). The page offers the layout of the period's framework, or both. It holds the files, records, policies and check results, and the audit records of the period. The audit records need the Auditor role on OmniKrux as well; without it the zip is made without them and its README says so. A control that answers only the main clauses, not Annex A or a criterion, such as the risk register, is in the `management-system` folder.

The zip also holds the period's change log, `changes.csv` and `changes.json`, in the change management folder (A.8.32, or CC8.1): when, app, action, target, who made the change, who approved it, whether break-glass was used, the plan or request, and the outcome. Shells into pods and nodes and debug containers are listed in it as well. Like the audit records, it needs the Auditor role on OmniKrux. Each check also has its own CSV and JSON file under `checks/`, in the folders of the controls it covers.

## My tasks

Everyone with a role on Compliance has **My tasks**: published policies to read and accept, training to confirm, and open tasks whose owner is their name or email address. Tasks are grouped as Overdue, Due soon, Later and No date, then Done. An overdue task says since when. A task made from a scan check has **Open the check**, which goes to that issue on the Overview, and training is marked apart from scan tasks. A person with only the **Member** role sees this page and nothing else.

## Reminders

A person with a published policy to accept or a task past due gets a reminder, then one a week while it stays open. An Operator can also press **Request from owner** on a task, once a day at most.

Reminders show in the bell in OmniKrux, to everyone who can view Compliance, and go to the delivery channel set up in OmniKrux when there is one. They name the people who are due; they are not sent to each person's own mailbox. Without a delivery channel nobody gets mail, and the page says so.
