---
title: "Alerts"
---
# Alerts

An alert tells you when a number you care about crosses a line: errors above 5%, a pod that keeps restarting, free disk below 10 GB. **Alerts** in the sidebar opens the Alerts page, and a panel's **Alert** tab makes the same kind of rule from a chart.

## What a rule is

A **rule** says "alert when any series of this query is above (or below) a number, for this long, checked this often".

- A rule belongs to a **project** or to a **group**. A group's rule runs once in each of the group's projects, so it holds one rule per project, each reading that project's own source through that project's label filter. A rule never reads another project's data.
- A rule has a name, a severity (**Critical**, **Warning** or **Info**), a message, and the contact points to notify.
- A rule's state is its **worst state**: the badge on a rule that runs in several projects shows the most serious one, in this order: **Firing**, **Query error**, **Can't check**, **Not applied**, **Pending**, **Not checked yet**, **No data**, **OK**, **Paused**.

## Where a rule runs

When you make a rule you choose **Where it runs**.

- **Checked by OmniKrux.** OmniKrux asks the source the rule's query on the interval you picked, and tells the contact points itself. It works with any source, but only while OmniKrux is running. The Alerts page says so under its title.
- **In the tool.** The tool that holds the data checks the rule and keeps doing so when OmniKrux is off. For Prometheus this is a `PrometheusRule` in the cluster, which the Prometheus Operator loads, so only a Prometheus the Operator runs can take it (a Prometheus installed some other way, such as a plain Helm chart, says "isn't run by the Prometheus Operator"); for Loki it is a rule in Loki's ruler. Each project says what it can do: the choice is greyed out when no project of the rule has a tool that can run it, and a project whose tool can't take the rule is checked by OmniKrux instead, with the reason shown.
  - A `PrometheusRule` is a change to the cluster, so it is **reviewed like any cluster change**: the review shows what will be created, changed or removed, and nothing happens until you confirm it. The rule reads **Not applied** until you do.
  - A Loki ruler rule is written (and removed) at once, and **Audit** records each change before it is made.
  - The notifications of a rule that runs in the tool come from that tool's Alertmanager, not from OmniKrux. Pick its **Channel** (an Alertmanager route, with the labels the rule must carry to reach it), or leave **Wherever its Alertmanager sends it**. Where OmniKrux installed the tools, the rule notifies contact points instead, sent by OmniKrux's own Alertmanager (see [Contact points and OmniKrux's own Alertmanager](https://omnikrux.com/docs/user/monitoring/installing-the-tools#contact-points-and-omnikruxs-own-alertmanager)).

A rule that runs in the tool and one OmniKrux checks look the same on the Alerts page, apart from the **Where** line (**checked by OmniKrux**, **in Prometheus** or **in Loki**).

## What the states mean

Every rule and every project it runs in shows one state word.

| State | What it means and what to do |
| --- | --- |
| **OK** | The query was checked and nothing crosses the line. |
| **Pending** | Something crosses the line, but not for the **For** time yet. |
| **Firing** | It has crossed the line for the whole **For** time. Contact points were told (once per series; see [Notifications](#notifications)). While a silence mutes it, it still reads **Firing**, with **silenced** after it (or how many of its series are silenced), and its row carries a **Silenced** tag. |
| **No data** | The query answered, but with no value to compare, for example because nothing matches its labels. Check the query in Explore. If a missing series should itself be an alert, alert on `absent(...)` or on a count instead. |
| **Can't check** | OmniKrux couldn't reach the source, so it doesn't know. Nothing is resolved and nothing new is claimed. Open the source on the **Sources** page and press **Test**, or see the reason on the rule. After three failed checks in a row OmniKrux sends one "can't check" message to the contact points. |
| **Query error** | The query can't run as written (a wrong query, no source of the right type in the project, or more series than OmniKrux can follow). The rule says why; fix the query or link the source on the project page. |
| **Not applied** | The rule should run in the tool but isn't there yet. **Review** opens the cluster change to confirm; **Retry** writes a Loki rule again. A rule that stays **Not applied** after the review is applied says why under its name. |
| **Not checked yet** | No check has run yet, so no state is known. A rule OmniKrux checks says when its first check runs ("Not checked yet: the first check runs within 1 min."). A rule in the tool says **Loading in Prometheus…** (or Loki) while the tool hasn't run it yet (Prometheus reloads its rules on a schedule); after ten minutes it turns into a **Query error** with the reason if the tool never loaded it. |
| **Paused** | You paused the rule. OmniKrux doesn't check it and tells nobody. Only a rule checked by OmniKrux can be paused; a rule in the tool keeps being checked there, so **Silence** it instead. |

If the page can't read the states for a moment, it keeps what it showed, says how old that is ("Couldn't refresh. Last known: Firing at 14:02:11.") and never shows an old state as current.

## The Alerts page

**Alerts** opens the page. Its header has the views **Rules**, **Incidents**, **Silences** and **Contact points**, and **New alert rule**. Press `1` to `4` to change view. The list groups the rules under their project or group: a heading with the word **Project** or **Group**, the name, the number of rules and, when some fire, a red **firing** count. Click a heading (or press Enter on it) to close or open its rules; closed groups are remembered in this browser, and a closed group opens when you move to a rule in it. A note under the title says whether OmniKrux's own checks are on time ("Last check 14:02:11"), running late or turned off.

In **Rules**:

- The list on the left has what is firing pinned on top, then every rule under its project or group. `↑` and `↓` move through it and show the rule; `Enter` opens it on a narrow window.
- The details on the right show the rule's **State** (for a firing rule, **Firing for {duration} in {project}**), **Where** it runs, how often it is **Checked** (left out while the rule hasn't been checked yet), what it **Notifies**, its **Severity**, and its project or group. A rule that runs in a tool says "In {source}: fires even when OmniKrux is off." The rule's query is shown without blank lines, and its chart leaves headroom above the threshold. A rule made from a panel says **From panel** and has **Edit on its panel**; any other rule has **Edit rule**.
- A chart draws the rule's query with the threshold, and **Recent** lists what happened lately: **Started firing**, **Resolved**, **Can't check**, **Checking again**, **Query error**, **Applied**, **Couldn't apply** and **Removed**. OmniKrux keeps seven days of it.
- **Silence** (or `s`) opens a silence for the selected rule. A dry run that finds the condition true right now, with the wait not yet over, says "Its condition holds now; it fires after {for}." **More actions** has **Pause** and **Resume**, **Attach to a panel…** (for a rule made on this page) and **Delete rule…**.

When a project's metrics report how often containers restart, or why they are waiting, and none of its rules watches that, the page says **No rule watches for crash looping pods** and offers **Review the rule**. It opens the rule form already filled in, and nothing is made until you save it. Only rules made in OmniKrux are counted: a rule that lives only in Prometheus is not seen. The offer is shown to people who may add rules.

Rules are read again every 15 seconds.

The rule's details end with **Across OmniKrux** when the rule targets a cluster: the cluster as Kubernetes shows it, with a link to it, and anything Calendar, Compliance or Security holds about it. In the other direction, a Pod's details list the Monitoring dashboards and firing alerts that name it, and an alert there opens back at its rule.

## Make a rule on the page

**New alert rule** opens the form.

1. **Name**, and whether it is for a project or a group, and the source it reads (**Prometheus-compatible** or **Loki**; by default the project's first source of that type).
2. **Query.** Write the query as you would in Explore. Variables aren't available here, but the built-ins are: `$__interval` is the check interval, and `$__rate_interval` is four times the check interval but never under four minutes. A query that returns log lines can't be an alert; count them (`sum(count_over_time({...}[5m]))`).
3. **The sentence.** **Alert when** *any series* or *the total* is **above** or **below** a **threshold**, **For** how long (right away, or a time such as 5 min), **Checked every** 30 seconds, 1 minute or 5 minutes. "The total" adds the series up before comparing.
4. **Details.** **Severity**, **Message** (it can use `{{value}}` and `{{label}}`) and **Notify**, the contact points to tell. With none yet, **Add one on the Contact points tab**.
5. **Where it runs**, as above.

While you write, a line under the sentence says how often the rule would have fired over the last 6 hours on the real data (a dry run: nothing is stored and nobody is told). When it would have fired often, it offers a calmer threshold: "That's often. At 0.5 it would have fired once." with a button **Use 0.5**. **Save rule** (or `Ctrl Enter`) saves it, after one last check of the query: a query the tool can't read is not saved, and the message sits on the Query field. If someone else changed the rule meanwhile you are told to open it again.

For a group rule the dry run counts across the projects, and a project whose query fails says so on its own line instead of counting as "would not have fired".

## An alert on a panel

A time series, stat, gauge or bar panel has an **Alert** tab in the dashboard editor; other types say "A table panel can't have an alert. Use a time series, stat, gauge or bar panel." **Add an alert** starts one on the panel's own query.

- It uses the same sentence, the same dry run (its advice shows in the recommendation bar above the tabs) and the same **Where it runs** and **Notify** choices. On the chart, a dashed line and a shaded area show where the alert would fire. When the rule has a state, the tab says **Now: Firing for 4 min**.
- **Variables use their defaults.** An alert has nobody to choose values, so each variable takes its default (the tab says "Alerts use each variable's default: ..."), and the built-ins come from the alert's own interval.
- **The alert is part of the dashboard.** It is saved with the dashboard (the dashboard's new version holds it), its rule appears on the Alerts page marked **From panel**, with a link back to the panel. Edit it on the panel, not on the page.
- **Removing it.** **Remove alert** deletes the rule when you save the dashboard. Removing the panel does the same. If the dashboard is **deleted**, its rules stay on the Alerts page as ordinary rules without a panel (the delete dialog says so); **Attach to a panel…** on a rule's menu (for a rule made on the page) puts it on a panel of one of that project's or group's dashboards. Attaching adds the rule's query to the panel unless the panel already has it; deleting the rule later takes that added query off again, if it is unchanged.
- **Copies drop alerts.** Copying a dashboard doesn't copy its alerts ("Alerts aren't copied; add them on the copy's panels.").
- Deleting a contact point removes it from the panels that name it, with a new version of each of those dashboards.

## Contact points

A **contact point** is where a message goes. Open **Contact points** (or `4`) and press **Add a contact point**. The type is chosen once and can't change after saving.

| Type | Fields |
| --- | --- |
| **Slack** | **Webhook address** (an incoming webhook). |
| **Teams** | **Webhook address** (a Microsoft Teams workflow or connector webhook). |
| **Email** | **Mail server**, **Port** (587 by default), **Security** (**STARTTLS**, **TLS** or **None**), **User name** and **Password** (optional), **From** and **To** (up to 20 addresses, separated by commas). A password is only sent over an encrypted connection. |
| **PagerDuty** | **Routing key** (32 letters and digits) and the **Events address** (the PagerDuty events API by default). A PagerDuty event carries the first 100 series and the total count. |
| **Webhook** | **Webhook address**, and an optional **Bearer token**. OmniKrux posts JSON to it. |

While you type a webhook address, **Show** reveals it so you can check it; **Hide** masks it again. Secrets (webhook addresses, tokens, passwords and routing keys) are stored encrypted and are never shown again: a saved one says "Saved. Leave empty to keep it." and a **Remove the saved ...** box takes an optional one away. Changing where a contact point sends to asks for its secret again.

**Send a test** sends a message that says "OmniKrux test message" to a saved contact point, and says what happened ("Sent. Check that the test message arrived." or the receiver's own refusal, without any address). Each contact point shows its last send, who uses it ("Used by 2 rules" or "Not used yet"), and deleting it first lists the rules that lose it.

## Notifications

OmniKrux tells the contact points of a rule it checks:

- **When a series starts firing**, one message per check and rule, listing the series that started (up to ten lines, then "And N more."). Series that fire together are in one message.
- **While it keeps firing**, again every 4 hours, so a long incident isn't forgotten and isn't repeated every minute.
- **When it resolves**, a **Resolved** message for each series somebody was told about, even when a silence started after the first message.
- **When it can't check**, after three failed checks in a row, one **Can't check** message, repeated every 4 hours while it lasts, and **Checking again** when the first check works, or when the rule is deleted or moves to another engine or source.

A message that could not be delivered is tried again, also after a restart. An email that reached some recipients counts as delivered and the contact point says who refused it; it is never sent to everyone again. A rule lists its first 50 series, with **Show all** for the rest, and the Contact points list shows a webhook as its host and a masked path.

**In the bell:** a rule that OmniKrux checks also puts one notice in the hub's bell when it starts firing, with the rule name, the project and the time. **Open** goes to that rule in Alerts. There is one notice for each time a rule starts firing, none while it keeps firing or when it resolves, and none while a silence mutes it. The bell notice is only in the bell: it is not sent to any channel, and a bell that can't be reached never delays the contact points.

A failed send is tried again (right away, after 5 and after 30 seconds) and recorded; the contact point shows its last result. A rule that runs in the tool is not sent by OmniKrux at all: that tool's Alertmanager sends it, so its contact points are only used in the projects where OmniKrux checks it instead (a project whose tool can't take the rule).

## Incidents

An incident is one problem that somebody should own. Open the **Incidents** tab on the Alerts page to see them.

- **A critical alert opens one by itself**, one per alert target. An admin chooses in **Settings** on that tab what opens one: **Critical alerts** (the start), **Warning and critical alerts**, or **No alerts, only by hand**. A paused or deleted rule opens nothing.
- **By hand.** An operator selects **New incident**. An operator can also select **I am on it** (or **Take it over** from someone), add notes (up to 2,000 characters), change how bad it is, and close it with **Close incident** and a line on what fixed it. When the alert still fires, the dialog says so: closing the incident does not stop the alert, and a new incident opens only after it goes back to OK and fires again. Viewers can read incidents.
- **Who is told.** An admin picks a channel under **Tell the person on call by** in Settings. The person on call is the Primary in [Calendar](https://omnikrux.com/docs/user/calendar#on-call-and-windows); with an email channel they get a mail at their Calendar address, with a chat channel the message goes to the channel and names them. After **Minutes before the next person is told** (5 at first, 1 to 60) the Secondary is told, and after the same wait again a critical notice in the bell says nobody has answered. Taking the incident, closing it, the alert going back to OK, or a silence that covers every firing series stops the steps. Until a channel is chosen the tab says "Nobody is told yet". Without Calendar, incidents still open and the bell notice still comes, and the timeline says nobody on call could be told.
- **Closed by itself.** An incident nobody took closes 30 minutes after the alert is back to OK, or its rule is deleted. Closed incidents are kept for a year.
- **What is going on.** With **Show open incidents to everybody who signs in** on (admins set it in Settings), everybody with an account can read `#/incidents`, the page "What is going on": the open ones and the ones fixed in the last 7 days, each with its title, how bad, state, since, until, who has it and how it ended. Today shows an open incident in place of the alert behind it. The page says when an admin turned it off or when Monitoring is not installed or does not answer.

## Silences

A **silence** mutes the notifications of what it matches; it never changes what the checks find (a silenced alert is still Firing, and its row says silenced). A silence carries the name of the person who made it, in OmniKrux and in Alertmanager (older ones say OmniKrux). Open **Silences** (or `3`) and press **New silence**.

- **Where.** **OmniKrux** silences the rules OmniKrux checks. Each linked Alertmanager is a choice of its own (listed under its name) and silences what it sends, which is how you silence a rule that runs in the tool. A rule's **Silence** button picks the right one and fills in the matchers. The list shows them as **In OmniKrux** and **In Alertmanager**.
- **Matchers.** Written like `alertname="API latency high"` or `project="shop", team=~"web|api"`. Use `=`, `!=`, `=~` and `!~`; regular expressions must match the whole value, and one that could take too long to match (many nested or optional parts) is refused with "Simplify it". At least one matcher must name something. While you type, a line says how many alerts it silences now and names the first rules.
- **Lasts.** **1 h**, **2 h**, **4 h**, **1 day** or **Until…** (a date and time; a silence lasts at most 90 days), and a **Comment** so others know why.
- A silence says where it is (**In OmniKrux** or **In {source}**) and, once over, **Expired at {time}**. Times in Alerts (silences, a contact point's last delivery and a rule's **Recent** list) read `HH:MM` for today and `D Mon HH:MM`, for example `24 Nov 09:15`, for any other day. With only expired silences it says **No active silences.** above the folded **Expired ({n})**; with none at all it says "No silences." Ended silences stay listed for a day, folded under **Expired ({n})**; an expired OmniKrux silence has **Remove**, which deletes it at once. **Expire silence** ends a running one now ("Its alerts notify again at their next check."); removing one that hasn't ended is refused ("Expire it first."). An Alertmanager that can't be reached is listed as **{name} (can't be reached)** and can't be chosen.
- Home's **Silence** opens this form with the matchers filled in. If the alert stopped firing meanwhile, the page says "That alert isn't firing any more, so there's nothing to prefill."
- A silence or contact point you are writing isn't kept anywhere else, so going elsewhere (the sidebar, Back, another view), switching or closing the Monitoring tab, or reloading asks first: **Leave "…" with unsaved changes?** ("Leaving loses what you entered in this form.").

An Alertmanager that can't be read is listed under **Problems**; it never hides the others. The count on **Rules** and on **Alerts** in the sidebar leaves out rules whose firing instances are all silenced.

## Contact point details

A Slack contact point's address must start with `https://hooks.slack.com/`; any other address is refused at its field. A page that a webhook answers with is never shown: the test says "{name} answered HTTP {status}." A failed test's words go as soon as you change a field. The list says **No rule uses it** or "Used by {n} rules", and after a test from its row **Last test {hh:mm}**. Email and chat messages don't print OmniKrux's own `omnikrux_rule` label; a webhook's JSON keeps every label.

## Alertmanager sources and channels

Link a Prometheus you run to its Alertmanager by adding an **Alertmanager** source (for example `http://alertmanager.example:9093`) to the project, the same way as any other source. An Alertmanager holds alerts, not metrics, so queries can't run on it. OmniKrux uses it for the channels of a rule in the tool, to mark which alerts it has silenced, and to list and create silences. Only routes matched by equality can be a channel, because those are the labels OmniKrux can add to a rule.

## Home and the sidebar

Home shows a **Firing** section above the projects: a row for each rule that fires, with its project, how long and a summary, which opens the rule, plus **Silence**. With nothing firing it says "All quiet" and how many rules there are; a rule that can't be checked adds a line that opens the Alerts page. When a source can't be reached, Home warns about it instead of saying "All quiet", and the warning opens the Sources page. In the Projects table the Alerts column says "2 firing" (a source that was not read adds "1 source not read" under "none firing", and a project with no rules says "no rules yet"); group cards say "2 firing", and **Alerts** in the sidebar carries the count of rules that still make noise (silenced ones aren't counted). If the alerts can't be read, Home says so rather than "All quiet".

## A rule that may read another cluster

If a Kubernetes project's source link has no label filter, because OmniKrux couldn't tell which label separates your clusters in a shared Prometheus or Loki, a rule there may fire on another cluster's data. The rule form, the rule's details, a panel's **Alert** tab and the project's link then warn: "…may include other clusters: OmniKrux couldn't tell which label separates them, so this rule may fire on another cluster's data. Add a filter on the project page." To fix it, open the project, add a [label filter](https://omnikrux.com/docs/user/monitoring/label-filters) such as `cluster="prod-east"` to that link, and save; the rule's query then carries the filter and the warning goes.

## Deleting things that have rules

- **Delete rule…** says what goes with it. A rule that runs in a cluster needs its own review to remove its `PrometheusRule`, and stays in the list, "being removed", until that is done. A Loki rule is removed from the ruler first, and nothing is deleted if the ruler refuses.
- **Delete project…** and **Delete group…** list "Alert rules that go with it". When some of a project's rules still run in its cluster, the review says "Remove its rules that run in ... first" and gives each a **Review** button that removes the rule and then opens its removal in the cluster for you to confirm. The project is deleted after that.
- Deleting a contact point first lists the rules that lose it.
- A project's delete review also lists its OmniKrux silences ("Its silences go too: {matchers; …}."); silences in an Alertmanager are never touched.

## Audit

The Audit log records **Added an alert rule**, **Changed an alert rule**, **Removed an alert rule**, **Added a contact point**, **Changed a contact point**, **Removed a contact point**, **Sent a test message**, **Added a silence**, **Expired a silence**, **Removed an expired silence** (its entry says "Removed the expired silence {matchers}."), and for rules in a Loki ruler **Wrote a Loki rule** and **Removed a Loki rule**. For incidents it records **Opened an incident**, **Took an incident**, **Added a note to an incident**, **Changed how bad an incident is**, **Closed an incident** and **Changed the incident settings**. A `PrometheusRule` goes through the normal cluster change record. An entry names the rule, contact point or silence and what changed, never a webhook address, token, password or routing key.
