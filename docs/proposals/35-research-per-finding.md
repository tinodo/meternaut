# Research per finding: Meternaut reads the surroundings of a resource before it speaks, and a flag reaches a person

**Status: decided on 2026-12-09 (the owner said go). Parts 1 to 4 are built and tested against fakes: see "Part 1: what is built" to "Part 4: what is built". Part 4 (the tool for the AI, the facts for the second review and facts as conditions of a pattern) changes the agents, so it is released in one sitting with the lock, the evaluation and a real run (rule 40).** Each decision below has a recommendation and the reasons for it. The first kind that it covers is the private DNS zone.

A finding names a resource and says that it costs money for nothing. Today it says little more, and when no saving was priced it says it to nobody. This proposal makes Meternaut read what is around the resource first (what made it, what uses it, what depends on it, what changing it does), show what it read as facts that code collected, and put the finding to a person even when no saving can be priced.

## What was asked

On 2026-12-09 the owner looked at the private DNS zones that a pattern of the Playbook ([proposal 34](34-playbook.md)) had found, and said:

- The zones are deployed by automation, and an Azure Policy registers private endpoints in them, so deleting them from Meternaut may be wrong.
- They are not used and they cost money, so "we do need to flag it".
- A zone could be deleted when no requests reach it, or when no valid endpoint or host is registered in it (stale records).
- Meternaut should research more and say what the finding is.
- Understanding the environment around a resource is "the north star". He was not sure that it can be built, and asked for research and review before anything is built.

## What was measured

Read on 2026-12-09 from the telemetry of the third real run of 2026-12-07 (21:23 to 21:48 local time) and from the code.

| What | Measured |
| --- | --- |
| Cases that the run opened | 10 |
| Of them with a saving that code priced from the bill | 2: a virtual network gateway ($151.20 in 30 days, saving $14.40) and a storage account ($14.98, saving $14.68) |
| Of them with no priced saving, so that nobody was asked (`why_not_ask` says `unpriced`) | 8 |
| What those 8 are | a group of 51 private DNS zones ($5.31 in 30 days), five scheduled query rules (about $2.83 each), one `microsoft.app/agents` resource ($316.80) and one DNS private resolver inbound endpoint ($178.84) |
| What the 8 cost together in 30 days | about $515 |
| What a person saw of them | A count on the start page. No request was made, not even a held one (`Approvals.settle` skips a finding that `why_not_ask` holds), so there is no card and no letter. |
| What the pattern for private DNS zones says | The number of days with data of the metric for query volume over 30 days is 0. It fits 98 of the 98 zones that the replay after the second run measured, so it separates no zone from another ([proposal 34](34-playbook.md)). The group of the third run holds 51 zones, the ones left after the guards and the cap of cases. |
| The floor for a case | A finding whose resources together cost less than `CASE_MIN_USD` (a setting, $5 by default) opens no case. The group of 51 zones cost $5.31 and passed it by $0.31. |

What this shows: the zones are one of eight findings that no person was asked about, and the two dearest of the eight cost $316.80 and $178.84. A finding with no priced saving is held back whatever its resource costs. The pattern for zones fits every zone that was measured, so it cannot say which zone is used.

## What exists today

- **A check of the surroundings for one kind.** [`impact.py`](../../src/case-functions/cases/impact.py) reads what depends on a private endpoint (Resource Graph, the lists of Azure Resource Manager that the allowed calls name, the Activity Log, Azure Monitor) and derives a verdict from rules in code. No model makes, explains or sees it. A read that fails is never "none", and the verdict is never "safe" then. An investigation runs it after the Skeptic, for a finding about one resource whose kind has a check, at most 6 a run (`MAX_IMPACTS`). The Watch runs it again for open requests, at most 8 a Watch (`IMPACT_CHECKS`), and a digest younger than 7 days is kept. A finding about several resources, such as the group of 51 zones, has no check today.
- **Who writes a resource.** `ownership.writer_of` tells a person from an application and from Meternaut's own identity, and names the Azure Policy and its effect when the Activity Log shows one. A resource that something that runs by itself changed in the last 14 days (`AUTOMATION_DAYS`) gets a request of advice with a warning (`automation_note`). A held request that was made for such a resource is turned into an ordinary request, at most 5 a Watch (`PROMOTE_NEW`).
- **Requests of advice.** An advise request asks a person whether a finding is worth acting on, and changes nothing in Azure. The person may answer "worth acting on" or decline with a reason: still needed, the figure is wrong, handled, not our policy, other.
- **What the answers teach** ([proposal 15](15-learning.md), [proposal 34](34-playbook.md)). "Still needed" and "the figure is wrong" count as the finding being wrong, and three of them with no approval send a pattern back to the owner (`FLAG_WRONG`). "Handled" and "other" say nothing about the finding. "Not our policy" is kept as a preference for the scope of the request, which for a finding of the investigation is the type of the resource, and the investigation holds back that scope until the owner deletes the preference.
- **What a request states.** A request states a saving that code priced from the bill ([proposal 24](24-priced-findings.md)). `_figure` already orders a list by the saving, else by what the resource costs in 30 days.
- **Deleting.** Meternaut deletes only a kind on the closed list of [proposal 33](33-real-deletes.md), only in a group that the owner listed, after a person approved it with that person's own rights. When a person answers a look "worth acting on" and the kind is on the list, `reoffer` makes the request of the delete if the reader of the family finds that nothing uses the resource. A private DNS zone is not on the list.

## What Azure shows about a private DNS zone

| Fact | Where it is read | Source |
| --- | --- | --- |
| Queries served | The metric `QueryVolume` (total of a count) | [Supported metrics](https://learn.microsoft.com/azure/azure-monitor/reference/supported-metrics/microsoft-network-privatednszones-metrics) |
| Record sets and linked networks | The metrics `RecordSetCount` and `VirtualNetworkLinkCount`; Resource Graph `dnsresources` for the record sets (with the address of each A record) and `resources` for the links (type `microsoft.network/privatednszones/virtualnetworklinks`) | [Private DNS information in Azure Resource Graph](https://learn.microsoft.com/azure/dns/private-dns-arg) |
| Which Azure resource holds an address | Resource Graph `resources`: network interfaces, private endpoints, load balancer frontends. This is a new lookup of the addresses of the A records. The search of `impact.py` returns counts by type and leaves out network interfaces, so it is not this lookup. | |
| Which endpoint registers in which zone | The zone groups of the endpoint (a list of Azure Resource Manager that is allowed already) | |
| What makes the zone | The Activity Log (90 days) for the writer | |
| What registers records in the zone | Resource Graph `policyresources`, type `microsoft.authorization/policyassignments`: the effect, the scope and the parameters of an assignment, which hold the ids of the zones. A query returns the assignments above its scope only with the option `authorizationScopeFilter`, and only those that the reader may read. | [Supported tables](https://learn.microsoft.com/azure/governance/resource-graph/reference/supported-tables-resources), [AuthorizationScopeFilter](https://learn.microsoft.com/dotnet/api/microsoft.azure.management.resourcegraph.models.queryrequestoptions.authorizationscopefilter) |
| Price | $0.50 a zone a month for the first 25 zones, $0.10 for each zone after that, $0.40 per million queries. At these prices 98 zones cost $19.80 a month. The bill of the 51 zones of the group shows $5.31 in 30 days. | Azure retail prices, read on 2026-12-09 |

Why the owner's remark about automation matters: in the pattern that the Cloud Adoption Framework describes ([Private Link and DNS at scale](https://learn.microsoft.com/azure/cloud-adoption-framework/ready/azure-best-practices/private-link-and-dns-integration-at-scale)), the zones are hosted centrally, and a policy that deploys what is missing registers each new private endpoint in them. A zone that is deleted is made again by the automation that deploys the zones, on its next run, or the registration of the next endpoint in it fails and its name does not resolve. The policy deploys the zone group of an endpoint, which puts the records in a zone that exists. It does not make the zone.

## The decision

### Code reads; the AI states and weighs the facts; code withdraws no finding by a rule of its own

Recommendation: code reads the surroundings of a finding and writes the words of what it read. The AI states the finding and its rule as it does today, may cite what code read (checked the way every number of a finding is checked, rule 30 (b)), and the Skeptic weighs the same facts. Code never drops or closes a finding because of what it read. A finding is weakened by the Skeptic, by a claim of its own that a typed fact contradicts, or by a person. When the facts split a group (9 of 51 zones hold records of live endpoints), the digest lists the parts and the request is about the group as it stands, with the parts shown.

Reasons: one run makes 16 to 18 tool calls, and 98 zones need hundreds of reads of records and links, which Resource Graph answers in a few queries. A read made by code is the same each time, costs no tokens and can be tested. `impact.py` works this way for one kind. A rule in code that says that a zone with live records is used and so is not asked about would be a rule of what counts as waste, which rule 30 (a) leaves to the AI and the patterns, and hiding it from the agent would not change that. Facts, the Skeptic and a person keep the judgment where it is. The safety rules for an action stay in code, as rule 42 has them: they say whether a change may be made, not whether something is waste.

### Research is a step of its own, with one module for each kind and one shared set of readers

Recommendation: research happens at two moments. During a beat, the tool that gives the AI the facts (see "The AI gets the facts through one read-only tool") runs the bulk read on demand and records the facts under the handles, the way a measurement is recorded, so that a fact that the AI cites or conditions on is checked against what the tool returned in the same run. After the findings are placed and before the Skeptic, the research step completes the digest of each case from those facts and from what it still has to read, for a group as well as for one resource, so that the digest reaches the Skeptic and the case. `impact.py` becomes its registry: `CHECKS` becomes modules for kinds, each module takes the handles of a whole group and answers with one digest (a single resource is a group of one), and the check of a private endpoint is the first module. The digest keeps the shape that `impact.py` has (rows with their sources, what happens if it is removed, how to undo it, what was not read, when it was read) and adds typed facts and a route. The checks that run after the Skeptic today are the same step, moved. Its limits (`MAX_IMPACTS`, `IMPACT_CHECKS` and the 80 reads of `MAX_READS`) become limits of reads, with a bulk query counted as one read. A group of 98 zones then costs about ten queries, and the metrics that the run recorded are reused before any is read again.

A shared set of readers serves every kind: who writes the resource, which policy assignments name it or manage its kind, locks, do-not-touch marks, tags as typed facts (has an owner, has the marker of an infrastructure-as-code tool), age, and whether the resource is in a subscription that Meternaut reads in full.

Reasons: the modules name kinds and relations, as `impact.py` does. Rule 30 (a) holds, because what it forbids is telling an agent what to find: a module sits outside what an agent sees (instructions, tool descriptions), runs after a finding exists and says only what it read. Reading in bulk (a few queries for the records, the links and the policy assignments of all the zones, one read of the Activity Log for their resource group) keeps the reads few. A kind without a module still gets the shared readers, so that its flag is not empty. Moving the step before the Skeptic is what lets the Skeptic see the facts.

### The digest states facts and a route, and an unread fact never makes it safe

Recommendation: for each resource the digest has typed facts, a state and a route. For a private DNS zone:

| State | Facts that give it |
| --- | --- |
| `unlinked` | no virtual network link: no network can resolve through it |
| `empty` | linked, and no record set other than the ones that Azure makes |
| `unmatched` | records exist, and none points at an address that an Azure resource holds |
| `live` | a record points at an address that an Azure resource holds, or the metric counted any queries |
| `unknown` | a read failed or was not allowed |

A record that points at no Azure resource is not called stale: it may point at a host outside Azure, and a record is not a query. The metric follows the rule that `impact.py` already has (`_traffic`): a positive count shows use, a reading of nil on at least 20 days (`MEASURED_DAYS`) shows that no queries were counted, and no data shows nothing, so the digest says that the use of that zone is unknown by the metric. The data of another zone turns no missing reading into a zero. The pattern for zones fits 98 of 98 zones, which may mean that the metric reports nothing for this kind in this estate. Then only the structure (links and records) separates the zones, and the first real read tells.

The route says who can act, decided by rules in code from the facts:

| Route | When |
| --- | --- |
| `where-defined` | an automation writes the resource (a write in the 90 days of the log by an application), or a policy assignment names it in a parameter: the change is made where it is defined |
| `delete` | the kind is on the closed list of rule 42, the resource is in a group that the owner listed, nothing manages it, and every read worked, the policy read included: the request of a delete follows, with the gates and the approver's own rights that rule 42 holds |
| `look` | everything else, including every case with an unread fact |

The route is kept in the request, and that is not enough: a request can wait for days. The reader of any family that deletes a kind with a research module evaluates the route of the resource again on every path that makes a plan (`reoffer` included) and right before the delete, with a fresh read of the policy assignments and of the writer, and an unknown fact blocks the delete. Research adds evidence. It lifts no guard: the gates of rule 42 and the reader at the plan stay as they are.

Policy coverage is a fact of its own. The query asks for the assignments above and below the scope (`authorizationScopeFilter`), and a query that succeeds can still return only the assignments that the Reader role may read. An assignment also does not establish the effective policy: its definition, its enforcement mode and the exemptions at every scope decide that (rule 19 asks for the exemptions as well as the policies). The digest therefore says "names" for what it read, and "Not read: policy assignments above the subscription" when it cannot show that it read them all, and the route stays `look`.

Reasons: the route is who acts, and that is not a judgment of what counts as waste. For the owner's zones it gives `where-defined` whenever a policy assignment that was read names them, even for zones that nobody wrote in 90 days, where the Activity Log is silent. A zone that nothing manages, with every read complete, is the one that could be deleted, which is what the owner described. Whether a zone is on the closed list is the owner's decision, with its reader, its restore file and its tests.

### A flag is a request: a finding that asks for a look is asked about when it has a digest, and its stake is shown as a cost

Recommendation:

- `why_not_ask` stops holding an investigation finding for lack of a priced saving when the finding asks for a look and has a digest. Without a digest it is held as now. `UNCONFIRMED` stays as it is. `UNMEASURED` does not hold a flag (see "Part 2: what is built": every one of the eight findings of 7 December also carried "no measurement backs this finding", so with the rule in place no flag would have reached a person). So does the floor for a case (`CASE_MIN_USD`), which holds back a finding whose resources all have a cost from bill lines and together cost less than the floor. A finding with a resource of unknown cost passes it. The owner may lower the floor.
- Rule 30 (c) says that a case that a pattern opens is put to a person only when code priced a saving for it. A flag for such a case needs that sentence changed. It is the owner's rule, so the change is his to make with this proposal. A case that a pattern opens gets the digest and no review of an AI, as the rule says.
- The request is a request of advice. Its stake is what the resource costs in 30 days, kept in a field of its own in the request (`stake`), and never in `saving_usd_month` or in `costAtAsk`, which is the baseline that `verify.py` holds the bill against. It shows the word cost and the line "No saving was priced", and never says "saves". The cards and letters keep their rule that a money figure has its basis, and the lint of the cards learns the second form.
- Flags have their own places, 5 open at a time (`FLAG_OPEN_MAX`), apart from the 30 of `ADVICE_OPEN_MAX`. `places_full` ranks savings, so a flag needs its own check, ranked by `_figure`. The others wait as held requests with the reason `waiting`, and `settle` turns them into requests as places free up, the dearest first, as it does today. `PROMOTE_NEW` (5 a Watch) is shared today by the held requests of automations and the ones that wait for a place, so flags get an allowance of their own and neither starves the other.
- A flag follows the quiet days after an answer (`ADVICE_QUIET_DAYS`, 30), for the resource or for the group that it was about.
- `_asked_on_less` takes back an open request that states no saving when `why_not_ask` says `unpriced`. It follows `why_not_ask`, so a flag that `why_not_ask` lets through is not taken back, and `ASKING_RULES` (now 2) goes up by one, and `_asked_on_less` and `_keep_asked` compare the value of the marker with it, where they test only that a marker is there today, so that requests made under the old rules are judged again.
- The answers are the ones that exist. "Worth acting on" counts as an approval in the record of the pattern that led to the flag. The rule of `playbook.review` that sends a pattern back when two or more approved requests showed no saving after 180 days reads `measured == 0`, which means that no measurement exists, not that no saving was shown. Priced advice has no measurement either. The rule counts only changes that Meternaut made and that nobody measured, and the record keeps three outcomes apart: a change made and measured, a change made and not measured yet, and advice that a person called worth acting on. Without that every pattern of flags would be sent back after 180 days.

Reasons: eight findings of the run cost about $515 in 30 days and nobody was asked. A saving can be priced only for a change that Meternaut can describe, and a look has none. Priced requests and flags are not comparable (a cost is an upper bound of a saving), so a shared set of places would let one displace the other. The existing ranking by cost (`_figure`) and the promotion of held requests already do the rest.

### What a person reads of a flag

Recommendation: the page of a flag shows what the digest holds, in code's words and in this order: what it costs, what the resource is and how old, who made it and who writes it, what uses it, what depends on it, what changing it does, where it can be changed, and what could not be read. The sentences state facts and no sentence says what Meternaut does or does not do (rule 43). No sentence of an AI is quoted as a fact. The AI's own summary, where there is one, stays labelled as the AI's.

An example, with invented numbers:

> **Private DNS zones: 98 zones, costing $19.80 in 30 days. No saving was priced.**
> Of the 98: 61 are linked to a network and hold no record; 22 hold records that point at no address that an Azure resource holds; 9 hold records that point at live endpoints; 6 are linked to no network.
> Made by an application 41 days ago, the same one for 97 of them; no person wrote any. An Azure Policy assignment at a management group names 63 of them as the place where private endpoints register (effect: deploys what is missing).
> If one of the 63 is deleted, the next private endpoint of its service cannot register its record there, and its name does not resolve. The application that made the zones may make it again.
> Where to change it: the list of zones in the automation that makes them.
> Not read: the Activity Log has no write of 52 of them in 90 days. Queries: no zone of the 98 shows data of `QueryVolume`, so the metric does not separate them.

Reasons: the owner asked for insights into what the finding is, and for pages without filler. Every line is a fact with a source, or a fact about what was not read.

### The AI gets the facts through one read-only tool, and the Skeptic gets them too

Recommendation: a tool with a generic name (for example `surroundings`) returns the digest facts of a handle or of a group, typed: counts, booleans and words from a closed list, never a name, a tag or a record that somebody wrote (rule 30 (b)). It runs the bulk read when it is called, inside the read budget of the run, and records what it returned under the handle, so that a fact that the AI cites is checked against it. Its description names no kind, metric or limit (rule 30 (a)). The Skeptic receives the same facts in its input, except for a case that a pattern opened, which no AI judges. A change of the tools and of the instructions is released in one sitting with the lock, the evaluation and a real run (rule 40).

Reasons: an AI that sees that a zone has live records is unlikely to state a rule that includes it, and a rule that it states can use facts that tell zones apart (see "Facts become conditions of a pattern"). A text that somebody wrote (a zone name, a tag, a record name) stays out of an agent's input, because a text can carry an instruction.

### Facts become conditions of a pattern

Recommendation: the grammar of a pattern gets a third kind of condition besides a property and a metric: a fact of the digest (`"on":"fact"`). It needs a new word in `ONS` and its parsing and text in `playbook.py`, a new case in `replay.value_of`, a loader that runs the research read of the kind for the replay (as `load` reads a kind for a property today), the application in `patternrun.py`, the checks of the Investigator's answer (`_verify`, `_stated` and the `backed` test of a finding), and the form of the answer in its instructions. The facts must be there before the AI states its rule, which is why the tool runs the read on demand during the beat. Code replays such a pattern over the facts that the bulk read gave for the whole kind, so that it counts every zone of the estate and not only the ones that the run measured. A digest fact that a finding cites counts as a measurement for `UNMEASURED`, the way `metric_evidence` does.

Reasons: a pattern that fits 98 of 98 resources says nothing. A pattern that says "linked networks 0 and record sets 0" separates the zones, and code can check it on every zone at the cost of a few queries. This also lifts the limit that a pattern applies only to the resources that a run measured. It touches the instructions, so rule 40 applies.

### Intent is learned from answers, and no fact of Azure states it

Recommendation: the digest never says that a resource is "by design" or "on purpose". The answers of people say so, in the ways that exist today (see "What exists today"). One change: for a flag the scope of a preference is the type and the route (for example private DNS zones that an automation or a policy manages), not the type alone. The guard `preference` of the investigation reads the scope with the route, and the preferences that exist keep their meaning: a preference with the type only holds back every route of that type.

Reasons: Azure does not state why a zone exists. A zone that nobody uses may be the platform team's list of zones for services that are not deployed yet. Only a person can say that, and the owner's order of 2026-12-09 is that learning is the key. Today the scope of an investigation's request is the type of the resource (`playbook.scope_of`), so "not our policy" about the zones that a policy registers endpoints in would also silence a zone that nothing manages and that is abandoned. With the route in the scope the preference says what the owner said: what an automation makes is left to the automation.

### Access and honesty

Recommendation: every read uses the reader identity with the Reader role that it holds. No role, host or write is added. Resource Graph covers the records, the links, the addresses and the policy assignments through the call that is allowed, with the option `authorizationScopeFilter` in the body. What the Reader role does not show (an assignment at a management group, a subscription that Meternaut does not read, an Activity Log older than 90 days) is a line in "not read", and the route stays `look`.

Reasons: rule 29 (no right that writes) and rule 24 (reads only). A fact that is not known is shown as not known, as `impact.py` does.

## How big this is, and how sure

| Layer | What Meternaut knows | How sure it can be built |
| --- | --- | --- |
| Relations that Azure states | links, records, endpoints, addresses, policy assignments, locks, tags | Likely, and not proved: Resource Graph answers each in a query, and `impact.py` shows the shape for one kind, but the policy coverage and the lookup of addresses have not been read on the estate. |
| Who makes and writes a resource | the writer from the Activity Log and the policy assignments that name it | Medium. The log keeps 90 days, so a zone that nobody wrote since is not attributed by it, and the assignment is the evidence then. A pipeline or a template is named only when the log or a tag says so. |
| What the environment is for | whether a zone is kept on purpose, and who calls it | Low from facts: Azure metadata cannot show every caller, every owner or the intent. It is learned from the answers of people, and it is never assumed. |

The set of kinds is open. Each module is a unit of its own, and the build plan orders them. The shared readers and the flags serve every kind.

## What is not proved

- That `QueryVolume` reports at all for zones in this estate. All 96 zones showed no data, including 34 whose records belong to endpoints that exist, and no zone has been shown to be queried. DNS query logs, where the customer has them, would answer it.
- That a flag reaches a person on the real estate. The sentence of rule 30 (c) says that a case which a pattern opens is asked about as a flag, and the tests pass with fakes, but no Watch has made a flag yet: the first Watch after the deploy of part 2 shows it, in its notes and in the requests that are open.
- That the effect of a policy assignment is what the digest says it is: the policy deploys the zone group of an endpoint, not the zone, and its effective state depends on its definition, its enforcement mode and its exemptions.
- That the identity of the app, which holds the Reader role on the subscriptions, sees the policy assignments above them. The account that ran the first read did, with the option `authorizationScopeFilter`. For the app, the digest says "policy assignments above the subscriptions (none was returned)" when none is, and then the route stays `look` for a zone that nothing else names.
- That the owner's zones are written by an automation that the Activity Log can name. The log named an application for 66 of 96 in 90 days, and the other 30 may be older than that.
- That a lookup of the addresses of A records against network interfaces and load balancers stays within the limits of Resource Graph for zones with thousands of records. It read 14 addresses in two queries here. The module reads at most 300 addresses and says so when it stops.
- That 5 open flags are the right number for a person. The answers show it: a flag that is often declined as "not worth it" says that the places are too many.
- That the Skeptic, with the facts in its input, weighs a group that is partly live better than it does now.
- That the facts-based patterns, once they exist, are confirmed by an independent check. No planted zone can be made (see below), so only the answers of people and Advisor confirm them.

## What stays out

- Meternaut does not plant zones or links to zones. Rule 19: in a landing zone no private DNS zone, no link to one and no zone group is created, because the central zones and a policy register the records.
- A private DNS zone is deleted only after the owner puts the kind on the closed list of rule 42, with its reader, its restore file and its tests.
- No role, host or write is added, and nothing is inferred about intent.
- Text that somebody wrote (a zone name, a tag, a record name) is shown on a page as data, escaped, and is never put in an agent's input.
- DNS query logs are used only where the customer already switched them on, as one more fact, and are never switched on by Meternaut.

## How it is checked

- Tests with fakes for each state of a zone and for each route, including a read that fails, a policy that names a zone, a policy that cannot be read in full, a record that points outside Azure and a kind whose metric shows no data anywhere.
- A first real read, read-only, whose digest the owner compares with what he knows of the zones. No request is made of a person before that read has been looked at.
- Tests that a delete is never requested for a digest whose route is not `delete`, that a flag states no saving, and that a pattern of flags is not sent back by the rule of 180 days.
- One test takes a fake of the group of 7 December (51 zones, $5.31, no priced saving, a metric with no data) through the whole path, from the finding to an open flag with the digest on its page. The build is not done until it passes. The most likely failure of the design is that this group is still not asked about, because a hold stays: the sentence of rule 30 (c), the floor, `UNMEASURED` or an empty digest.
- The cards and letters that show a flag pass the lint of the cards, and the facts-only wording test covers the page.

## Part 1: what is built

The step that reads what is around the resources of a finding, for the private DNS zone, and the digest on the page of a case. It asks nobody and drops nothing. It is in [`surroundings.py`](../../src/case-functions/cases/surroundings.py), because `research.py` is the module of another job.

- **Where it runs.** In the investigation after the guards and before the Skeptic, for a group as well as for one resource (`_surroundings`), and in the Watch for an open case of a kind that has a module (`_check_surroundings`): one case in a Watch, and a digest younger than 7 days is kept. The existing case of 51 zones gets its digest at the first Watch, with no run of an AI.
- **What it reads, with the reader identity and the calls that are allowed already.** The zones themselves (their counts of record sets and of linked networks are properties of the zone), their records, the private endpoints (the tag that an endpoint writes on the records that it registers holds its guid, and every endpoint has that guid in Resource Graph), the addresses of the records that no endpoint made (network interfaces and load balancer frontends), the policy assignments that name a zone (with `authorizationScopeFilter`, which the version 2022-10-01 of the API takes and 2021-03-01 refuses), the Activity Log of the resource groups and the metric of queries, 8 reads at a time. A group of 96 zones takes 109 reads and about a minute.
- **What it keeps.** One digest in the facts of the case, under `surroundings`: counts by state and by route, the sentences and rows of the page, what was not read, and the facts of each resource only when there are 12 or fewer, because a record of the store holds 30,000 characters. The digest of the 96 zones is 1.1 KB. The investigation says it in one note (`run.note`) with counts only.
- **What it does not do.** The check of a private endpoint stays in `impact.py`: the delete path of rule 42 depends on it, and moving it adds risk. A kind without a module gets no digest, and the shared readers for such a kind are not built. The Skeptic does not see the digest. No flag is made, and no setting, rule or instruction changes.
- **What differs from the decisions above.** The metric of queries follows the rule of the impact check and nothing more: the idea of a zone with data as a control was dropped. Records that a private endpoint made are checked by the guid of the endpoint, and addresses are looked up only for the records that no endpoint made.

What the read showed on 2026-12-09, run with the module over the 96 private DNS zones that the signed-in account of the developer can read (not with the identity of the app, whose view of the policy assignments above the subscriptions the first Watch shows):

| What | Read |
| --- | --- |
| Zones, and how many are linked to a network | 96, all linked |
| Hold no record besides the start-of-authority record | 62 |
| Hold records | 34, with 124 record sets in all: 110 made by a private endpoint that exists (none by one that is not there), and 14 made by none that point at an address that a network interface or a load balancer holds |
| In use by a record or by queries | 34 |
| Named by a policy assignment | 80, by 5 assignments above the subscription. 60 of the 62 empty zones are among them |
| Written by an application in the last 90 days | 66 |
| Named by a policy or written by an application (the route where it is defined) | 94. Two are named by none: one empty zone and one that holds records |
| Queries counted in the last 30 days | no data for any of the 96, including the 34 whose records belong to endpoints that exist |

So the zones are what the owner said they are: pre-made, linked and empty, and named by the policy that registers endpoints in them. The metric of queries does not separate a used zone from an unused one in this estate. Without the option `authorizationScopeFilter` the policy query returns none of the 133 assignments above the three subscriptions that hold zones.

## Part 2: what is built

A flag is asked about. A finding of the investigation that asks for a look, that no saving was priced for and that has a digest is a flag (`brief.is_flag`), and `why_not_ask` lets it through. It reaches a person in the Watch, with no run of an AI.

- **The rule.** `is_flag` needs a finding of the investigation with no stated saving, a recommendation that is a look (`proposal_of`: a kind that others share is never asked to be deleted, so a delete of a private DNS zone is a look too) and a digest of the current version. A flag passes `UNPRICED` and `UNMEASURED`. `UNCONFIRMED` is for a switch of price, and a flag states no price. A finding that lacks any of the three is judged as before.
- **What differs from the decision above.** The telemetry of 7 December shows that all eight findings with no priced saving also carried "no measurement backs this finding". The hold of `UNMEASURED` would have kept every flag back, which is the failure that "How it is checked" names as the most likely. The page of a flag says so ("Its use was not measured, so what depends on it is not known"), shows the objections of the second review, and gives what code read around the resources to decide with.
- **The request.** An ordinary request of advice. It states no saving (`saving_usd_month` is empty) and no cost of waiting. What the finding costs in 30 days is kept in its preconditions under `stake`, to order the flags. It is not a field of the plan, because a new field changes the digest that every plan is sealed with, and it is not `costAtAsk`. The check of the bill (`verify.py`) judges only a request that states a saving, so it keeps no baseline for a flag and closes none because a cost fell. The page, the card and the letter say "It costs $5.31 a month, about $64 a year. No saving has been worked out." with the code that exists for a cost with no saving (`stake.py`), so no new words were needed there.
- **The places.** 5 flags are open at once (`FLAG_OPEN_MAX`). From there only a flag that costs more than the least of them is asked about, up to 8 (`FLAG_OPEN_HARD`). The proposal named 5 and no ceiling; the ceiling keeps a dearer flag from waiting for ever behind cheaper ones that nobody answers, as the 30 and 45 of the priced requests do. The places of the flags and of the priced requests are counted apart. A flag beyond its places waits as a held request with the reason `waiting`, in words of its own, and a Watch turns one of them into a request (`FLAG_PROMOTE_NEW`), apart from the 5 of the other held requests.
- **The Watch.** `_ask_flags` follows `_check_surroundings`. It asks about each flag that has no request, the dearest first, at most 2 requests in a Watch (`FLAG_ASKS`), by the rules of asking (the places, the quiet days after an answer, the guards). The existing case of 51 zones is asked about at the first Watch after its digest is kept. An investigation asks at once for a flag that it judges.
- **The patterns.** The rule of `playbook.review` that sends a pattern back when no saving showed 180 days after it was activated counted `approved`, and an answer "worth acting on" to advice is an approval. It counts `changed` now, the approved requests of a change (`PatternRecord.changed`, from the family of the lesson). A pattern whose approvals are advice is not sent back for showing no saving.
- **What is not built.** The scope of a preference stays the type of the resource. The route is a fact of each resource, and the group of the real estate is mixed (94 zones where it is defined, 2 where it is not), so one route cannot describe the answer to one request. A split of a group by route comes first. `ASKING_RULES` stays at 2: the rule is looser, and a request made under the old one needs no new judgment. The shared readers (who writes a resource, the policy assignments that name it, locks, tags) for a kind without a module are not built in part 2: part 3 builds them.
- **Rule 30 (c).** The sentence of `AGENTS.md` that put a case opened by a pattern to a person only when code priced a saving for it says that it is put to a person as a flag when none was priced.

Checked with fakes: the finding of 7 December (a group of zones, a cost, no saving, no measurement) goes through the investigation to one open request with its stake and its page; each part of the rule has a test that fails without it (`test_flags.py`, `test_surroundings.py`, `test_playbook.py`).

## Part 3: what is built

The same read for a kind that has no module of its own, so that the findings of 7 December that no digest covered can be flags. It is [`surroundings.py`](../../src/case-functions/cases/surroundings.py) (`_any`), and like part 1 it asks nobody and drops nothing.

- **Where it runs.** In the Watch only (`_check_surroundings`), for each open case of any kind: the Watch that ends the run in which the investigation judged a finding reads it and asks about the flag in the same run. The investigation reads the zones as before and nothing else, because its time is for the AIs. A kind that [`impact.py`](../../src/case-functions/cases/impact.py) checks (the private endpoint) is not read here: its findings are asked about on the digest of that check and by the older detectors, and they stay so.
- **What it reads, with the reads that are allowed already.** For each resource: one query of Resource Graph for its age (`systemData`, or a creation time among its properties), its tags and whether another resource manages it; one query for what refers to it (another resource whose properties name its id, or a part whose id starts with it), for the first 24 resources of a group; one query for the policy assignments that name it, with the option `authorizationScopeFilter`; and the Activity Log of its resource group, once. Four queries and one log read for one resource. The age and the history are those of `ownership.history`, which the tool `changes` of the AIs uses.
- **What it keeps.** The digest of part 1, with typed values for each resource: its age in days, the kind of identity that made it and last wrote it (person, application, managed identity, never the identity), the days since the last write, how many resources refer to it and the types of the first three, how many parts it has, how many assignments name it, whether an application wrote it in 90 days, whether one of the tags that name a person or a team is there (the text of no tag is kept) and whether another resource manages it. A resource is referenced, unreferenced (only when the search worked and found nothing) or unknown (Resource Graph did not return it, or the search of what refers to it failed or was not made). Its route is where defined when a policy names it or an application wrote it in the last 90 days, and look otherwise.
- **Which findings are flags now.** `is_flag` needs a digest in which some resource was read: a digest of resources that are all unknown is no read (`brief.read_around`). A digest in which nothing was read is read again after a day, any other after 7 days. The Watch reads at most 8 cases, the flags first and the dearest first, and starts none after 150 seconds.
- **What the first read of the real estate showed** (2026-12-09, the signed-in account of the developer, read only, counts and words only):

| Resource | Age | Made by | Last written | Referred to by | Named by a policy | Written by an application in 90 days |
| --- | --- | --- | --- | --- | --- | --- |
| The agents resource | 188 days | a person | today, by an application | no resource that was read | no | yes |
| The inbound endpoint of the DNS resolver | 210 days | an application | today, by an application | no resource that was read | no | yes |
| A scheduled query rule (27 of them) | 127 days for the first one | 18 by an application and 9 by a person | all 27 in the last 14 days | none of the 24 searched | none of the 27 | 27 of 27 |

So the facts say what the owner suspected of the zones, and say it of these: an automation writes them, nothing refers to them, no policy names them. The route is where defined, and a person decides what that means. Eight of the 27 rules carry a tag that names an owner.

- **What is not built.** Locks and the marks that a person put on a resource are read by the guards already and are not read again here. Policy exemptions and what a policy does are named in "Not read". An AI that reads these facts, and a condition of a pattern on a fact, are part 4.
- **Not proved.** That the app's own identity sees what the signed-in account saw. The first Watch shows it in its notes: a read that is not allowed says "not visible with this access" in the digest, and the state of the resource is unknown.

## Part 4: what is built

The tool for the AIs, the facts for the second review and the facts as conditions of a pattern. Unlike parts 1 to 3 it changes the instructions, the tools and the lock of the agents.

- **The tool `surroundings`.** It takes 1 to 24 handles and answers one table for each resource type: the first column is the handle, the others are facts, each a number, a flag or a word of a closed list (`ZONE_FACTS` for a private DNS zone, `ANY_FACTS` for any other kind), and `unchecked` says in words what was not read. It runs the research of parts 1 and 3 (`surroundings.analyse`) with one reader and one budget of reads for the run (`Toolbox._around_context`), inside the time of a measurement, and reads no metric. The facts are kept under the handle (`evidence[handle]["facts"]`), and the toolbox holds them among the typed properties of the resource under the key `fact:<name>` (`Toolbox.held`). Its description names no kind, metric or limit (rule 30 (a)), and its answer holds no name, tag or text (rule 30 (b)).
- **A fact that was not read is left out, and is never zero or false** (`Result.facts_for`). The facts that rest on the policy assignments are left out when the read failed and when none above the subscriptions was returned, because the assignments that name most resources are there and a count of none would only say that this access does not see them. The facts that rest on the Activity Log are left out when its read failed or a page of it was not read. The counts of the records of a zone are left out when the read of its records, of the private endpoints or of the addresses failed. The age of a resource is a number when a source gives it. A resource that no source dates and that a log read to its end does not show is `olderThanLog`, and one that the log shows no write to is `notWrittenInLog`; no number stands for either.
- **The second review.** Each evidence row of the Skeptic carries the facts of its resource when code has them (`facts`): the ones that the Investigator's call of the tool recorded, and the ones that code read for the zones of the finding before the review (`_surroundings`). The Skeptic's instructions say what a fact is and that one which is not there was not read.
- **Facts as conditions of a pattern.** A condition is `{"on":"fact","name":"referredBy","op":"eq","value":0}`, named as the column of the tool names it and compared with a number, a flag or a word (`playbook._condition`). A rule that the Investigator states with one is kept only when every resource of the finding meets it by the facts that the tools showed (`_stated`, `_rule_fits`). The replay of a pattern and the application of a pattern in use read the facts of its kind once (`Toolbox.hold_facts`: the resources that a tool showed first, then the dearest, 24 at most, with reads only and no call of a tool): the replay for 3 kinds, the application for 2 and only while a minute of the run is left. A resource that has no fact is left out of both counts, as one that has no measurement is.
- **What differs from the decision above.** A digest fact does not count as a measurement for `UNMEASURED`: a finding that no measurement backs stays a flag when code read its surroundings (part 2), and a cited fact would add a second way to be called measured. A resource's age is not a threshold fact: `ageDays >= 30` does not fit a resource that is older than the log shows, and `olderThanLog` does.
- **What is not built.** The investigation reads the surroundings of a finding itself only for the zones, as before. For any other kind the facts reach the second review when the Investigator calls the tool, and reach a flag in the Watch (part 3). Whether the Investigator calls it is the first thing that a real run shows.
- **Checked on this machine:** 40 new tests (`test_surroundings_facts.py`): the facts of a resource of any kind and of a zone, each way that a read can fail or be cut short, the tool (its table, its evidence, its time, its arguments, no metric read), `held` and `hold_facts`, the condition (parse, words, value, replay, application, rule of a finding) and the rows of the second review; eleven changes of the code, each caught by a test. The lock, the evaluation copy of the Investigator's instructions and the fixtures of the evaluation (`tools/foundry-evals.py`) follow the new tool.
- **Not proved.** That the Investigator calls the tool and cites what it shows; that the second review says `agree` more often with the facts than without; that the identity of the app reads what the signed-in account read.
