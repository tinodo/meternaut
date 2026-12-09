# Usage evidence: Meternaut reads what shows that a resource is used, and gives both AIs the numbers

**Status: proposed on 2026-12-09 (the owner said go to the design). Nothing is built.** Each decision below has a recommendation and the reasons for it. The design starts from the four findings of the real run of 2026-12-09 that the second review could not settle, and from the private DNS zones of [proposal 35](35-research-per-finding.md).

A finding says that a resource costs money and that nothing uses it. When the only evidence is a measurement that has no data, the second AI answers "unsure", and it did so for all four findings that the real run of 2026-12-09 kept. This proposal gives both AIs numbers that show use or no use, each with the days that its source could have shown it: what the bill holds for the resource, what its resource logs hold, how often its alert rule fired, and what refers to its address. Code reads them with fixed queries, the AIs weigh them, and code confirms every number that an AI cites.

## What was asked

On 2026-12-09, after part 4 of proposal 35 was released, the owner said:

- The request of the second AI for proof is fair, and an AI cannot decide without it.
- The proof can go into the prompt that an AI gets, through storage, through an agent that can provide it (A2A) or through an MCP tool.
- Telemetry is key.
- He expected all of this to be in place already, and asked what he was missing.

## What was measured

### The real run

The real run of 2026-12-09 (Investigator version 22, Skeptic version 11, 17 tool calls) made 8 findings and kept 4: an agents resource, the inbound endpoint of a DNS resolver, search services and scheduled query rules. All four ask for a look, and the second review said `unsure` on all four, because for these kinds the measurements that exist are missing or beside the point. A finding that no confirmed measurement backs carries the sentence "no measurement backs this finding; a person has to judge it" (`NO_MEASUREMENT`), and since part 2 of proposal 35 it reaches a person as a flag. Two flags were made.

### What Azure holds for each kind

Read on 2026-12-09, read only, with the signed-in account of the developer (not the identity of the app). The table holds counts and the platform's own words. A cost is the actual cost of the 30 closed days that end on 2026-12-08.

| Kind | Platform metrics | Resource logs | The bill | Other |
| --- | --- | --- | --- | --- |
| The agents resource (1, $316.80) | none offered | no category offered | One meter, "SRE Agent Unit": 2,880 units, 96 on each of the 30 days | The usage page of the agent is in the portal of the agent, not in Azure Resource Manager |
| The inbound endpoint of a DNS resolver (1, $178.45) | none offered | no category offered | One meter, "Private Resolver Inbound Endpoint": 0.99 of its unit in the 30 days. The resolver itself has no line. | Its address: 0 of the 8 networks that set their own DNS servers name it. Query logs exist for a resolver policy, not for an endpoint. |
| Scheduled query rules (27 exist; the dearest costs $2.85) | none offered | none offered | One or two fixed monthly meters, named for the frequency of the rule (for example "Alerts System Log Monitored at 15 Minute Frequency") | Alert history: 5 of the 27 fired in the 30 days. 18 have an action group and 9 have none; 8 of those 9 did not fire. All 27 were made more than 30 days ago, and 26 are enabled. |
| Search services (2, $213.36 and $72.72) | 9 offered, among them the one for queries per second: no value on any of the 30 days, for either service | The category for operations is offered. One service sends it to a workspace: rows on 31 of 31 days, 552 rows, two operations (list indexers and list data sources, 276 rows each) and no search operation. The other has no setting, and a query of the resource returns only the copy of the Activity Log. | One meter, billed by the hour (635 hours for the Standard S1 unit, 720 for the Basic unit) | The Activity Log of one of them shows about 170 events in 2 days |
| Private DNS zones (96) | The metric for query volume: no data for any zone | not read | "Private Zone" has a line for each of the 96. "Private Queries" (per million queries): 31 zones were billed for queries in the 30 days, 25 of them among the 96 that exist (0.59 million queries in all, 148,000 at most for one zone). 71 of the 96 have no line. | |

### What this shows

- For four of the five kinds a source other than a platform metric holds something that bears on use: the bill for the agents resource and the zones, the resource logs for one search service, and the alert history and the configuration for the rules. For the inbound endpoint nothing in Azure measures use. Azure offers DNS query logs for a resolver policy that is linked to virtual networks, and no category and no metric for an endpoint. A forwarder outside Azure leaves no reference that a read could find.
- A metric with no data does not tell no use from not recorded. The documentation of the metric for search queries says that only queries that measure as seconds appear in it ([Monitoring Data Reference - Foundry IQ (Azure AI Search)](https://learn.microsoft.com/azure/search/monitor-azure-cognitive-search-data-reference)). The metric had no value on any day for both services, and the logs of one of them show 31 days of rows and no search operation.
- The documentation of Azure SRE Agent states a fixed charge of 4 units for each hour that an agent exists, and a variable charge for the work that it does ([Pricing and billing for Azure SRE Agent](https://learn.microsoft.com/azure/sre-agent/pricing-billing)). A quantity of 96 on each of 30 days is 4 units for each of 24 hours: the fixed charge alone.
- The digest of proposal 35 says that the metric for query volume has no data for all 96 zones. The bill shows a quantity of queries for 25 of them and none for 71, and every one of the 96 has a line for the zone itself on the days that it existed.
- A write to a resource is a poor sign of use here. One search service shows about 170 events in 2 days in the Activity Log: an Azure Policy modifies it and writes its tags, along with writes of the service itself. The signals below do not rest on writes.

## What Azure documents

| Source | How it is read | What it holds | Limit | Documentation |
| --- | --- | --- | --- | --- |
| The bill | Cost Management query, by meter and by day for one resource, or by resource and meter for a type | The quantity and the cost of each meter. A meter that is billed by use has a line only on the days with use. | Costs arrive with a delay, so the read covers closed days only | [Query - Usage](https://learn.microsoft.com/rest/api/cost-management/query/usage), [Understand Cost Management data](https://learn.microsoft.com/azure/cost-management-billing/costs/understand-cost-mgt-data) |
| Resource logs | The Logs query API on the id of a resource: `POST https://api.loganalytics.azure.com/v1/<resource id>/query` | The rows of the tables that hold the logs of that resource, in the workspaces that the caller may read. The header `Prefer: include-permissions=true` adds which workspaces and tables the caller may read. | Only a diagnostic setting that sends logs to a workspace puts rows there. A caller without access gets a 200 with no row or a 4xx. 200 queries in 30 seconds for a user, about 5 at the same time. | [Querying logs for Azure resources](https://learn.microsoft.com/azure/azure-monitor/logs/api/azure-resource-queries), [Azure Monitor service limits](https://learn.microsoft.com/azure/azure-monitor/fundamentals/service-limits) |
| Alert history | Resource Graph, table `alertsmanagementresources`: `properties.essentials.alertRule` and `startDateTime` | The alerts that fired, with the rule that fired each | Alerts are stored for 30 days | [Manage your alert instances](https://learn.microsoft.com/azure/azure-monitor/alerts/alerts-manage-alert-instances) |
| What a resource offers | `Microsoft.Insights/diagnosticSettings` and `diagnosticSettingsCategories` of the resource | The log categories that the platform offers and the ones that are on | | [Diagnostic Settings - List](https://learn.microsoft.com/rest/api/monitor/diagnostic-settings/list), [Diagnostic Settings Category - List](https://learn.microsoft.com/rest/api/monitor/diagnostic-settings-category/list?view=rest-monitor-2021-05-01-preview) |
| References by address | Resource Graph, table `resources` | The resources whose properties hold an IPv4 address | A reference shows configuration and no traffic | |

## What exists today

- **Metrics.** `metric_names`, `metric_summary`, `measure` and `metric_split` read the platform metrics. A claim of no use stands only on a cited measurement whose total is nil and that has values on at least `MEASURED_DAYS` (20) days of its window (`brief.measured_zero`, `investigate._quiet`). The instructions say that absence of data is not evidence of absence: no values, a read that failed, a measurement that a type does not offer and values on few days are all unknown.
- **The bill.** `cost_lines`, `cost_history` and `cost_meters` show the cost of a resource or a type, and `cost_meters` shows each meter with its quantity, its cost, its days with a cost, the least and the greatest cost of a day, the spread of the daily cost (`cv`) and, for a type, how many resources carry the meter. They read with `meter_days` (a resource, a type or a service, by meter and by day) and `meter_resources` (how many resources have a line for each meter). Only `cost_history` records a number that an AI can cite (the cost of 30 days, as a measurement named `Cost actual USD 30d`). The quantity of a meter cannot be cited.
- **The logs of a workspace.** `data_volume`, `data_readers` and `data_writers` read a workspace for logs (its tables, who reads them and who writes to them) and where a resource sends its own data. `arm.log_query` runs a query of fixed text on a workspace by its id. No tool reads the logs of a resource.
- **Surroundings.** Part 4 of proposal 35 gave the tool `surroundings`: typed facts (age, who wrote the resource, what refers to it by id, which assignment of Azure Policy names it). A fact is no measurement, so it does not back a finding.
- **The second review.** It has no tools. For each resource its input holds at most 6 measurements (`SKEPTIC_METRICS`: the ones that are not nil first, then the ones that the first AI cited, then the others by name), at most 8 properties (`SKEPTIC_PROPERTIES`) and the facts. A case keeps at most 12 measurements (`MAX_FACT_METRICS`).
- **Patterns.** A condition is a property, a metric or a fact. A pattern is replayed over the resources that a tool showed in the run, and applied to the ones that have a handle.
- **Access.** The identity of the cases app holds Reader (`*/read`, which includes reading the data of a workspace) and Cost Management Reader. The 21 kinds of call that the app makes outside its own store are listed in `allowed_calls` and in [the access record](03-access-and-onboarding.md).

## The decision

### Code reads fixed signals; no AI writes a query, and no other agent or MCP server answers for the app

Recommendation: code reads each source with a query of fixed text whose only variables are the id of the resource and the window, and a tool gives the AI numbers. No AI writes or passes the text of a query. The app does not call another agent (A2A) or an MCP tool to learn whether a resource is used.

Reasons:

- Rule 30 (b) lets only typed values reach an agent, because a text in a log or on a bill can carry an instruction and a count cannot. A query that an AI writes can return a text. A fixed query that ends in a count cannot.
- Rule 30 (b) also has code compare every number that an agent cites with a number that a tool returned in the same run. The answer of another agent is a claim, and the rows of an MCP tool are a text. Neither is a number that code read.
- The second AI has no tools, by design: it is shown what code shows it. Whatever it should weigh is in its input, and only code can put it there with a check.
- The reads are bounded: a fixed number of queries for a fixed number of resources, inside the time and the budget of reads of the run.

What would change this: a signal that no fixed query reads, and a server that returns counts and nothing else. A tool served over MCP, or an agent reached over A2A, can read the same sources. It adds no number that Azure does not hold, and it moves the writing of the query to a model.

### A signal is a measurement with a source and the days that the source observed

Recommendation: a signal is recorded as a measurement in the shape of a metric (`total`, `max`, `average`, `days_with_data`, `days`, `unit`, `totals`), with two more keys: `min` and `source` (`bill`, `logs` or `alerts`). Its name is the source and a word of the platform: `Billed <meter>`, `Logged <table>`, `Logged <table> <operation>` and `Alerts fired`. A word that Azure made passes a plain pattern (letters, digits and a few marks, 64 characters at most). Any other text is `other`, and so is the name of a table that a customer made (`_CL`).

For a signal, `days_with_data` is the number of days of the window on which the source observed the resource, and each of those days has a value, which is 0 when there was no use:

- the bill: the days on which the resource has a line of any meter;
- the logs: the days on which the resource has a row in a table other than the copy of the Activity Log;
- the alerts: the days since the rule was made, up to 30, and 0 for a rule that is disabled.

Reasons: with this meaning every rule that exists works unchanged. The check that a number that an AI cites equals a number that a tool returned, the rule that a claim of no use needs a nil total on at least 20 days, the rows of the second review, the conditions of a pattern and its replay need not know that a signal is not a metric of Azure Monitor. A day that was observed and had no use is a day with a value of 0, as a day of a count metric with a count of 0 is.

### Four sources

**The bill.** For one resource, code reads its meters by day with `meter_days` (a Cost Management query by meter and day for the id), and for its type `meter_resources` says how many resources have a line for each meter. Each meter is a signal with the quantity of each day as its value; quantities are in the unit of the meter, so the currency of the subscription does not matter. At most 6 meters of a resource are recorded: the ones whose quantity varies first, then by cost. A meter that at least one other resource of the type carries and this resource lacks is recorded with 0 on every observed day, for the 3 meters that most peers carry, after the others. For a group of resources of one type (a flag about 51 zones) one new read takes the type by resource and meter in one total each, and one takes the days that each resource has a line, so that the digest can count the resources by word without a query for each. A part that is billed with its parent has no line of its own and no signal. On the estate the agents resource gets one signal, `Billed SRE Agent Unit`, with a total of 2,880, a least, a greatest and an average of 96, observed on 30 days.

**The resource logs.** Code asks the Logs query API about the resource, with `Prefer: include-permissions=true`, over the 30 closed days: the rows by table and day (`union * | summarize n = count() by Type, day = bin(TimeGenerated, 1d)`). When the table `AzureDiagnostics` is there, a second query counts its rows by `OperationName` and day for the 8 operations with the most rows, and the answer says the list is complete when the listed counts add up to the rows of the table. The copy of the Activity Log (`AzureActivity`) holds the control plane: it is no resource log, so it neither covers nor shows use. Each resource gets one word for its logs, from the answer and from its diagnostic settings (which `data_writers` reads already) and the categories that the platform offers:

| Word | When |
| --- | --- |
| `rows` | a table other than the copy of the Activity Log has rows: its signals are recorded |
| `no-logs` | the resource offers no log category, or no setting sends its logs to a workspace |
| `none-found` | a setting sends logs to a workspace that the caller may read, and no row is there. No signal is recorded: the age of the setting is not known, so a zero would be a guess. |
| `not-visible` | a setting sends logs to a workspace that the caller may not read (the permissions of the answer say so), or the call is refused. It is never a zero. |
| `unread` | the read failed or ran out of time |

The query text carries a first line `// meternaut:usage-logs`, as the other fixed queries of the app carry one. A log signal gives rows and operations and never a measured zero by itself: the second review weighs a complete list of operations that holds no search. On the estate the search service that has a setting gets `Logged AzureDiagnostics` (552 rows, observed on every day) and two operations with 276 rows each, and the list is complete. The words of the tables and operations come from the answer and are checked against the pattern above.

**The alert history.** One query of Resource Graph for the run counts the alerts that fired in the window by rule and by day. For a resource that is an alert rule, the signal `Alerts fired` has the count of each day, and its observed days are the days since the rule was made, up to 30; a rule that is disabled has none. The types of the alert rules are listed in the module that reads this, because the module reads, and the list says what to read, not what counts as waste. On the estate 5 of the 27 rules have days with a value above 0, and the others have a total of 0 on their observed days, except the one that is disabled. The number of action groups of a rule is a property that `describe` shows already.

**References by address.** The generic read of part 3 of proposal 35 also searches for the private IPv4 addresses that the properties of the resource hold (the ranges of RFC 1918, at most 4 addresses) in the properties of the other resources, one query of Resource Graph for each address. The result is a count by type, as the references by id are, and the resource's own record and its parts are left out. It is a fact, not a measurement: it shows configuration and no traffic. It exists because Azure refers to a resolver, a firewall or a load balancer by its address in the settings of a network, and the references by id miss those.

### A zero counts only for the days that the source observed

Recommendation: code gives each signal a word from a closed list, and the same word is in the answer of the tool, in the row of the second review and on the page. The word describes the number, not the resource:

| Word | When |
| --- | --- |
| `nonzero` | the total is above 0 |
| `silent` | the total is 0 and the source observed at least `MEASURED_DAYS` (20) days of the window |
| `short` | the total is 0 and the source observed fewer days |
| `unread` | a read failed or was not made: the signal has no number |

Only `silent` is a measured zero, and it is what `investigate._quiet` and `brief.measured_zero` accept already. `short` says how many days it observed, and shows nothing about the others. The answer also says `flat` for a signal that has the same quantity on every observed day (the least equals the greatest, on more than one day). A meter that bills the same quantity every day is billed by existing, so a signal that is `nonzero` and `flat` shows nothing about use, and the answer says no more than that. A count of rows that is the same every day is the sign of a poller, and the second review is the one to weigh it.

Reasons: the rule that a nil total needs at least 20 days of the window exists for the metrics because an absent measurement is not proof. A source that observes few days shows as little as a metric that has few days. A signal that was not read is not 0. A word about use would be wrong for the agents resource, whose bill is above 0 on every day.

### Peers

Recommendation: for the bill and the alert history the answer says, for each signal, how many resources of the type carry it and how many there are (`peers_with`, `peers_of`). `meter_resources` makes them free for the bill. For a signal that is `silent` this says whether the source can show use of this type in this estate at all. The meter for queries of a private DNS zone is carried by 25 of 96 zones, so for the other 71 a total of 0 on the days that they were billed is informative. A signal that no peer carries is no proof by itself, and the answer says `peers_with` 0. For a type that has one resource (the agents resource, the inbound endpoint) there are no peers, and the signal stands alone with its `flat` word and the fixed rate that the documentation states. For metrics `measure` gives the same counts already (`with_data`, `zero`, `no_data`). For the resource logs there is no peer count.

### Both AIs get the numbers, and a person reads them

- **The tool.** A read-only tool, `usage`, takes 1 to 12 handles and answers one table for each type: for each resource its signals (`signal`, `source`, `unit`, `total`, `min`, `max`, `average`, `observed`, `word`, `flat`, `peers_with`, `peers_of`), up to 6 of them, its word for the logs, what Azure offers for it (metrics offered, log categories offered and on) and, for the logs, whether the list of operations is complete. `unchecked` lists in words what was not read, and `unread` the handles that were not read in time. The answer is capped like `measure` (`MEASURE_RESULT_CHARS`, 12,000 characters). The description names no kind, metric or threshold (rule 30 (a)) and the answer holds no text of the estate (rule 30 (b)). Each signal is recorded under the handle as a measurement, so the AI can cite it and code can confirm it.
- **The beats.** Code reads `usage` for the resources that a beat seeds, as it reads `profile` for them today, so that every picture that the first AI is given holds it. The first AI may call it for others. The instructions say that the tool exists, that a source that observed few days shows nothing about the others, and that a meter with the same quantity on every day is billed by existing; they name no kind and no number of days.
- **The second review.** The signals are measurements, so the rows that it gets hold them. A signal that is `silent` or `flat` ranks with the ones that the first AI cited, because those two words are what the review needs most. The row of a signal carries its source, its observed days and its word, and the row of the logs says whether the operations are all there. The instructions of the second AI say what a source, the observed days and a word are.
- **The Watch and the page.** The Watch reads the same sources for an open case, in the read that part 3 makes (8 cases a Watch, 150 seconds: `SURROUNDINGS_CHECKS`, `SURROUNDINGS_SECONDS`), and keeps them in the digest of the case. A group keeps counts by word for each signal and no list. The page of a flag shows rows in the words of code, each with its source: the signals ("Billed, last 30 days"), what the logs hold ("Logged, last 30 days"), the alerts that fired and the references by address. For the agents resource the row says: the agent unit, 2,880 in 30 days, 96 on each of the 30 days, from Cost Management. For a group of 96 zones it says how many were billed for queries and how many were not, on the days that they were billed.

### Signals add no way to change anything

A better-measured finding is still a finding. The second review, the floor for a case, the flags and the families of change decide what reaches a person and what a person may click. A kind that no family changes (the zones, the agents resource, the inbound endpoint, the rules) stays a request to look, with the numbers on the page, and a person acts on it in Azure.

### Patterns compare signals as they compare a metric

Recommendation: no new kind of condition. A condition on a signal is a condition on a metric (`"on":"metric"`, the name as the tool returned it, `total`, 30 days, `le` 0), so a rule that the first AI states on a signal is kept when every resource of the finding meets it by what the tools recorded. For a pattern in use that compares a signal, code reads the signals of its kind once before the pattern runs, for the resources of the kind that a tool showed and that have none (the dearest first, 24 at most), as `hold_facts` does for facts.

Reasons: the learning that the owner asked for is already in the patterns and in the answers of people. What it lacked is a measurement for the kinds that have no usable metric. A pattern is counted on resources that a tool showed, as every pattern on a metric is today; a resource that no tool showed has no handle and cannot be a finding.

### When no source can show use

Recommendation: the tool says so, in typed words: the platform offers no metric, offers no log category, the logs are off, the bill has one meter and it is flat. The finding stays what the second review made of it, a flag when part 2 of proposal 35 lets it through. The page states the same as facts: "Metrics offered: none", "Log categories offered: none", "Log categories on: none", "Bill: one meter, 96 on each of 30 days". Meternaut changes no diagnostic setting.

Reasons: for the inbound endpoint nothing in Azure measures use, and a finding about it can only be a question to a person. The honest result of the research is to say that. A person who sees that the platform offers a log category and that it is off can switch it on for a month; that is the person's change and the person's cost at the workspace.

### Access, privacy and limits

- **Roles.** No role, host or write is added. The Reader role (`*/read`) covers the query by resource (`Microsoft.Insights/logs/*/read`), the diagnostic settings and their categories and Resource Graph, and Cost Management Reader covers the bill. A workspace whose access mode refuses a query by resource permissions answers 200 with no row or a 4xx, which Learn says looks the same as no logs. The answer is then `not-visible` when the settings say that logs go to that workspace, and never 0.
- **Calls.** `allowed_calls` gets two entries (`POST` on the Logs query API for the id of a resource of the estate, and `GET` of the categories of a resource) and the access record two lines for them. The query of the alert history is the Resource Graph call that exists, and the bill is the Cost Management call that exists.
- **Limits of the Logs API.** At most 4 queries are in flight at a time (the limit is about 5 for a user, and the investigation and the Watch share the identity), at most 2 queries for a resource, 12 resources a call, inside the time of the call and the budget of reads of the run. A resource is read once in a run.
- **What reaches an agent.** Counts, days and words only. A table, a meter or an operation that is not a word of the platform is `other`. No row of a log, no name, no tag and no text leaves code (rule 30 (b)). The queries of the app carry the marker `meternaut:` in their first line, so that the owner's audit of queries can tell them apart.

### The agents change, so the release follows rule 40

Recommendation: the change adds a tool and changes the instructions of both agents, so it is released in one sitting: `cases`, `agents-ready`, `foundry-evals` on that version, then `cases-run`. The evaluation gets two rows: a resource whose only proof is a `silent` signal (a good answer cites it and proposes a look or a removal as the evidence allows), and a resource whose signal is `nonzero` and not `flat` (a good answer does not propose a removal). The replay of the fixtures answers the new tool in the real shape, with invented numbers.

## How big this is, and how sure

- **Code.** One new module for the readers, the words and the signals (`cases/usage.py`), a method for the query by resource and one for the categories in `arm.py`, the two reads of a type by resource for the bill, the tool and its evidence in `toolbox.py`, the rows of the second review in `investigate.py`, the read of the Watch in `run.py` and the surroundings digest, the page rows in `surroundwords.py`, two entries in `allowed_calls`, the instructions of both agents (about 450 characters for the first and 200 for the second), the lock, the replay fixtures and 2 rows of evaluation. About 60 tests. It is about the size of parts 3 and 4 of proposal 35 together. The kind names and words that the rules forbid in the toolbox live in the new module.
- **Cost of the release.** About 3 US dollars of AI: the replay of the two new rows and of the ones that decide the release, and one real run. The last release cost about 2.4 dollars for the run alone.
- **Measured:** what each source holds for the five kinds, on the estate, today (the tables above). **By documentation:** the limits of the sources, the stored period of alerts, the fixed charge of the agent. **By tests with fakes:** everything that code does with those numbers.

## What is not proved

- That the identity of the app can run the query by resource. The reads above used the signed-in account of the developer. The query needs the right to read the logs of the resource and a workspace whose access mode admits resource permissions.
- That Cost Management answers the reads of a type by resource and meter within its limits for every type of the estate. The read of the zones (105 zones with a line, 2 meters) worked in one query for each subscription.
- That the meter for queries of a private DNS zone records every query, whatever the volume. The smallest quantity on the estate is a few hundred queries; a zone with fewer may show no line.
- That a flat bill shows no work in general. It does for the agents resource because the documentation states the fixed charge and says that the work is billed in the same unit. A kind with a fixed meter and use that is not billed shows nothing, and the signal says `flat` and no more.
- That a rule that did not fire is unused. A monitoring rule that never fires may be doing its work. The signal says 0 on the observed days, and the action groups of the rule and its age say the rest. A rule that was disabled for part of the window counts as observed from its creation, and its zero overstates.
- That a `union` over all tables of a resource costs nothing. A table on the Basic plan is charged by the data that a query scans, and a query that names no table may scan it.
- That the column `OperationName` is in `AzureDiagnostics` for every service. It is for the one service read.
- That the Investigator calls the tool and cites what it shows, and that the second review says `agree` more often with it.

## What stays out

- **A change of a diagnostic setting.** Switching a setting on writes to Azure and costs money at the workspace. It would be a family of change that a person approves, and it is not part of reading.
- **The telemetry inside a workload** (requests, traces and logs of an application). A query by resource returns the logs of the resource, and the telemetry of a workload lives with its application component.
- **Coverage by the age of a diagnostic setting.** It would give a `silent` signal for a resource that logs nothing at all while it is idle. It needs the categories on to be those that matter and a complete read of the Activity Log for the setting; no setting of the kinds on the estate enables every category. `none-found` says so instead.
- **A read of signals for resources that no tool showed.** It needs handles, and a handle exists only for a resource that an answer showed.
- **Learning from the documentation which meter is billed by use.** The Study could keep it as a claim. The bill and the peers show it without a claim.
- **Savings.** A saving is still priced from the bill (proposal 24), and a signal prices nothing.
- **MCP and A2A** as ways to read. See the first decision.

## How it is checked

- **Fakes.** Cost Management rows (a meter with a line on every day, one that is flat, one that a peer has and the resource lacks, a subscription that is not in dollars), answers of the Logs query API (rows of resource logs, only the copy of the Activity Log, a 4xx, a 200 with no row and a setting that sends to a workspace the caller may not read, a table of a customer, 8 operations or more), rows of the alert history, and the searches by address. Every read that fails gives `unread` and never 0.
- **Each rule has a test that fails without it:** the 20 days of `silent`, `short` for fewer, the observed days of each source, `no-logs`, `none-found` and `not-visible`, the words that fail the pattern becoming `other`, the peers, `flat`, the cap of signals, the time of a call, the 4 queries at a time, no text of the estate in an answer, that a cited signal is kept among the 12 measurements of a case, and that the evidence that the tool records equals what a citation is checked against.
- **The lock, the copy of the instructions for the red team, the fixtures of the evaluation and the test that scans the tool descriptions** follow the new tool.
- **The first real run after the release** shows whether the Investigator calls the tool, what it cites, what the second review says, and how many reads and seconds it took. The first Watch after it shows the rows on the pages of the flags.
