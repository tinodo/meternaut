# The Playbook: what an AI found, kept as a pattern that code checks and the owner decides — a decision record

**Status: decided on 2026-12-07. Part 1 is built, deployed and was read on the live pages that day: the records, the page "What Meternaut has learned" and Azure Advisor's list against Meternaut's findings. Part 2 was released the same day and ran twice on the real estate: with the first form (Investigator version 19) the AI stated no rule; with the form that shows the rule (version 20) it stated 7, and code kept 3 as patterns (see "Part 2: what the second real run showed"). With the wording of the field `on` changed (version 21) no rule was dropped as invalid and code kept 3, so five patterns exist (see "Part 2: what the third real run showed"). None is in use. Part 3b, which applies a pattern that the owner put in use, is built and tested against fakes; no pattern has been put in use yet.**

## What was asked

On 2026-12-07 the owner asked whether the AI really learns where to save money, what it has learned and where he can see it, and pointed at Azure Advisor's list, which names items that Meternaut had not found. The same question went to four models, each answering without seeing the others. They agreed on the shape below, and the owner ordered it built ("yes. do it al.... now"). This record is that shape, decided.

## What was measured

Read from the telemetry and the records on 2026-12-07, before any change.

| What | Measured |
| --- | --- |
| Tool calls of the Investigator in 27 runs over 35 days | 422 |
| Of them: `recall_knowledge`, `recall_lessons` and `recall_open_questions` | 21, 0 and 0 |
| Findings since 20 November 2026 | 132 |
| What the second review said of them: agree, unsure, disagree, no verdict | 3, 78, 13 and 38 |
| Findings that change a setting, and how many of them the second review agreed with | 14 and 0 |
| Saving that Cost Management confirmed | about $86 a year |
| What the learning of [proposal 15](15-learning.md) does | It lowers the confidence of a finding after enough declines. It cannot raise it or add a finding. Its hold (`LEARNING_HOLD`) is off, because the check of the hold missed 2 of 5 thresholds. |

What this shows: nothing that an AI found is kept in a form that the next run or the owner can use. The memory tools were called 21 times in 422 calls, the learning only lowers, and a second review that is not sure in 78 of 132 does not say what it would need to be sure.

## The decision

### What a pattern is

A pattern is what an AI found about one resource, stated as conditions that code can check on every other resource of the same kind. It holds typed values only: never a name, a tag, an id or a text of the estate.

| Field | Holds |
| --- | --- |
| `kind` | The type of the resource, as Azure names it, in lower case. |
| `basis`, `proposal` | One word of each closed list of a finding: why it is waste, and delete, change or investigate. |
| `when` | 1 to 4 conditions. Each names `on` (a `property` or a `metric`), `name` exactly as a tool showed it, `op` (below, at most, above, at least, equals, does not equal) and `value` (a number, a flag or one short word). A metric also names `stat` (total, max, average or days with data) and `days`, 1 to 30. |
| `pattern_id` | The first 12 hex characters of the SHA-256 of kind, proposal and conditions, so that the same pattern stated again is the same record. |
| `status` | `proposed`, `shadow` (shown as "Checked on the estate"), `active` ("In use") or `retired` ("Stopped"). |
| Counts | The resources that code read and how many fit (`replayed`, `hits`), the planted resources of the kind that it met and fitted, what confirmed it, the requests that it led to and what became of them, and the saving that Cost Management showed. |

A pattern is kept whole or not at all: one condition that does not parse, a name that is not a plain name or a number that is not finite drops the pattern. Up to 6 patterns of a kind are kept that are not stopped, and one run keeps at most 3. A stopped pattern that is stated again stays stopped.

### How a pattern becomes learned

1. **An AI states it** with a finding (part 2). Code checks that every resource of the finding fits the conditions, as the tools showed it in the same run, and that the resources are of one kind. A rule that they do not fit is dropped, with the reason in a note of the run.
2. **Code replays it** over the resources of its kind that the run holds, which are the ones that its beats listed, or the ones of one query of Resource Graph for a kind that no beat listed, and counts the resources that had every value that the conditions compare and the ones that fit. A property is read for every listed resource; a measurement only for the resources that the run measured, and only over the window that the condition names. The counts are those of the latest replay: the same resource is never counted twice. The pattern is now "Checked on the estate".
3. **Independent checks confirm it.** There are four: a planted resource of its kind that fits it (planted waste has a known answer), an Azure Advisor item for a resource that fits it, a saving that Cost Management showed after a change that the pattern led to, and a change that somebody made by hand on a resource that fits it. Each is counted once.
4. **Only the owner says that it runs.** The button "Use this pattern" sets it in use. In use, code runs it in every investigation over its kind (part 3).
5. **It goes back to the owner** as "Checked on the estate", with the reason, when two changes that it led to were undone; when people declined three of its requests as wrong and none was approved; or when, 180 days after it was in use, at least two changes were approved and none showed a saving.
6. **It expires** when it was not in use and nothing changed for 90 days.

A pattern counts as *learned* when an AI stated it, it is in use, and it fits at least 80 percent of the planted resources of its kind that it met (`BAR_FIXTURE_RECALL`). The 80 percent was written before any pattern was measured. A pattern that met no planted resource is shown with no recall figure. What the app was given (the six detectors that a person wrote for planted waste) is listed apart and never counted as learned.

### What the owner prefers

The decline reason "It is not our policy" is new. It says something about the owner and nothing about the finding, so it counts against no pattern and lowers no confidence (`learning.WRONG_REASONS` stays "still needed" and "the figure is wrong"). Part 3 keeps it as a preference for the scope that it was said about (a detector or a resource type), which the owner can delete on the page.

### What stays out

Azure Advisor's list is a check, never an input ([rule 30](../../AGENTS.md)). No instruction, tool or document names a kind, a metric or a threshold, and nothing of Advisor's list reaches an AI. A pattern is the exception that the owner ordered: it is what an AI found, kept, and it runs only after the owner says so (part 3 amends rule 30 (c) to say it).

## Part 1: what is built

- **Three records**, each with a table of its own, `mnpatterns`, `mnpolicy` and `mnobservations`: [`PatternRecord`, `PolicyRecord` and `ObservationRecord`](../../src/case-functions/cases/models.py) with the two stores. A record from before a field existed still reads.
- **The pure rules** in [`cases/playbook.py`](../../src/case-functions/cases/playbook.py): how conditions are parsed and compared (a value that is not known is never a value that fails), the ids, the steps from proposed to stopped, what sends a pattern back, the follow-ups and the scoreboard. It imports the standard library and `models` only, so that the console can load it.
- **The page** [What Meternaut has learned](../../src/case-functions/cases/web/learned.py), `/ops/learned`, for the roles ops and owner. It shows four tiles (learned patterns; Advisor items that Meternaut's own checks found, as n of m; what the second review said; what an investigation costs, estimated from its tokens at $5 for a million), every pattern with what became of it, what Advisor names that Meternaut did not find by kind of resource, the preferences and what the app was given. Only the owner has buttons: "Use this pattern", "Stop using this pattern", "Delete this pattern" (solid red) and "Delete this preference" (solid red). One token covers a page view, and each button is refused with a token that was used.
- **Azure Advisor's list against Meternaut's findings**, in counts and money, on the page [Savings found](21-savings-found.md): the resources that Advisor's cost recommendations name (a purchase names no resource), and how many of them a finding that Meternaut made itself is about as well. The Savings page shows no kind of resource, so the kinds are on the page of what was learned. Both pages use one function (`web/common.py advisor_coverage`), so the two numbers cannot differ.
- **The decline reason `policy`**, "It is not our policy", on the page of a request, the letter and the ledger.

## Part 2: what is built

Built and tested against fakes; the instructions and the lock changed, so it was released in one sitting ([rule 40](../../AGENTS.md)) on 2026-12-07: the Hub actions `cases`, `agents-ready` (Investigator version 19, Skeptic version 10), `foundry-evals` on the two bastion rows (17 model calls, 167,725 tokens) and `cases-run`.

- **The Investigator may state a rule** with a finding: an optional `rule`, 1 to 4 conditions in the form of the table above. The form of the answer shows the key, and the instructions say what the entry is (the test that the finding rests on, written so that code can run it on the other resources of the kind), that it is left out or empty when there is none, and how code treats it. They name no kind, metric or threshold. A rule that is left out, null or empty is no rule and no fault. Code keeps the rule only when the resources of the finding are of one kind, every measurement that it names was shown by the tools of the run (under the name that the tools recorded, whatever the case that the AI wrote) and every resource of the finding meets every condition by what the tools showed ([`_rule_fits`](../../src/case-functions/cases/investigate.py)). It becomes a pattern only when the finding survived and the second review did not disagree: 3 patterns a run at most, 6 of a kind that are not stopped. A rule that is dropped says why in a note of the run, and the finding is as it was.
- **Each beat is given what is known**: the patterns of its kinds that are checked or in use (the ones in use and the ones that more resources fit first, 3 for a kind), with how many resources of the kind each fitted and what confirmed it, and the follow-ups: the handles of the listed resources that a second review was not sure of, with the words of what it was missing. Both come from code, as typed values, each in at most 1,500 characters of the input of a beat. The Investigator is not asked to remember: `recall_lessons` and `recall_open_questions`, which were called 0 times in 422 calls, are removed, and `recall_knowledge` stays.
- **The order of the beats** puts first the kinds where a change may be made ([proposal 25](25-beats.md)), then the kinds with a follow-up (2 beats at most, and none when the plan has room for no more than two beats), then the rest by what a read is expected to find: the cost of the kind times (found + 1) / (assessed + 2), where *assessed* counts the resources that investigations of the last 90 days concluded something about and *found* those that led to a request, a question to a person or a held finding. A kind that nobody assessed counts as one half, and with no record at all the order is the one by cost. Which kinds are named at all is still decided by cost. The seed of a follow-up beat lists the resources with a follow-up first.
- **The second review says what it is missing** when it is not sure or disagrees: `missing`, at most 4 words of a closed list (a longer window of a measurement, a finer grain, another measurement, what depends on the resource, history, a price, an alternative, documentation). Code keeps the words of the list, once each, and none when the second review agrees. A resource with such a word, whose case needed a person or was held back when the run ended, is a follow-up for 21 days from that run; a person's later answer does not end it before.
- **Every assessed resource is recorded** as an observation, at most 150 a run, the dearest first: the resources of the findings, with what the first review claimed, what the second said and what became of the case (a request, a question to a person, a held finding, dropped, or guarded), and the resources whose picture was read and that no finding names, as looked at with nothing found. A resource that led to a request, a question or a held finding keeps that record until a run opens a case for it again: a run that cites it and has no case for it (it was judged lately) or only looks at it reaches no conclusion that replaces it. Only the short hash of the resource is kept, never its name or id. A run reads the observations of the last 90 days, which the table service filters by their time.
- **A replay runs at the end of the investigation** for at most 12 patterns that are not stopped, those whose kind the run holds first and then the ones tried longest ago. A pattern that no resource could be counted for keeps its counts and gets the day of the attempt, so that it does not keep the others out. It reads at most 3 kinds that no beat listed, with one query of Resource Graph each through the toolbox (`Toolbox.hold`), one for each kind and only for a pattern that compares a property: a measurement is known only for a resource that a tool showed. That is no call of a tool: it is not in the log, takes none of the allowance of the tool calls, and does not make the record of the run say that the kind was looked at. The planted resources are the ones that the rule of the app for planted waste names (`approvals.is_fixture`: a group of the app, the tag with a value, a name as the planting gives it), not the ones with the tag alone. It starts with at least 60 seconds left. The day on which a beat was given a pattern is kept.
- **A fault of the Playbook never fails an investigation.** The three steps (keeping the rules, recording what the run concluded, replaying) each say in a note when they stopped, and the cases are as they were. A stored pattern whose conditions are no longer valid is given to no beat and replayed by no run.

### Part 2: what the first real run showed

The run started at 17:39 UTC on 2026-12-07 (`cases-run`, about $1 to $2). It read 8 beats with 18 tool calls and 424,332 tokens in 914 seconds, made 8 findings, kept 1, opened 1 case and made no request. It recorded 150 resources as observations, told every beat that no pattern exists, replayed none and kept none. Two causes were read from its events:

1. **No finding stated a rule.** No note of the run says that a rule was dropped, so none was written. The form of the answer did not show `rule`, and the paragraph that explains it came last, after the long text on the change and its settings. The answer is a JSON object in the form that the instructions give, and a key that the form does not show is rarely written. The form shows it now, and a replay of chosen rows prints a `- rule:` line for each finding (its conditions, or `none stated`), so that the next replay says whether the AI wrote one.
2. **One group of resources that asks for a look took every place of the cap, and 7 findings got none.** The one kept finding was 60 resources with the basis other, the proposal investigate and a confidence of 0.45. A run opens at most 60 cases (`MAX_CASES`), and the places were taken in the order of the answers, so a change at 0.55, a look at 0.72 and five more findings were dropped with "beyond the cap of cases for one run". A finding with no case cannot become a pattern either. The places are now taken in this order: a deletion or a change first, then findings to investigate with at most `GROUP_MIN` (5) resources, then the groups, each in the order of the answers ([`_place_order`](../../src/case-functions/cases/investigate.py)). A group still takes what is left, and its case says how many more the limit left out.

Neither change was run on the estate when this was written.

### Part 2: what the second real run showed

After the release of the form with `rule` in it (Investigator version 20; `cases-run` on 2026-12-07, 20:02 to 20:29 local time, about $1.8 by the estimate of the page), the run read 8 beats with 18 tool calls and 367,884 tokens, made 8 findings, kept 6 and opened 10 cases, where the first run kept 1 and opened 1. Seven of the ten cases made no request because no saving was priced from the bill, and one because the second review did not agree that the switch can be made. It recorded 142 resources as observations.

The AI stated 7 rules. Code kept 3 as patterns and dropped 4 as "not a list of 1 to 4 valid conditions": the replay of the release that came before had shown the cause, a property written by its name in the field `on` where the word `property` belongs. The form now says `"on":"<the word property or the word metric>"`. The three patterns, as the page What Meternaut has learned shows them and each checked on the estate by the replay:

| Kind | When | Proposal | Fits |
| --- | --- | --- | --- |
| SQL database | the total of the metric for successful connections over 30 days is at most 105, the highest value of the CPU percentage is at most 1 and the highest value of the storage percentage is at most 2 | change | 1 of the 2 resources that it was checked on |
| Private DNS zone | the number of days with data of the metric for query volume over 30 days is 0 | a person looks | 98 of the 98 |
| Search service | the totals of the metrics for documents processed and for compute consumption over 30 days are 0 | a person looks | 3 of the 3 |

None is confirmed by an independent check, and none is in use. The rule for private DNS zones fits every zone that was measured, so it separates no zone from another: it says that the metric has no data, which no tool presents as proof of no use. It is for the owner to decide ("Delete this pattern"); code does not judge what a pattern is worth.

The cap of 60 places: 6 findings opened cases. One of them is a group of 60 resources that only asks for a look, of which 51 were left after the guards and 9 more were beyond the cap; a second such group, of 48 resources, got no place. The findings of a few resources and the one with a change took theirs first (`_place_order`).

### Part 2: what the third real run showed

After the release with the wording `"on":"<the word property or the word metric>"` (Investigator version 21; the Skeptic stayed at version 10), the replay of the two planted cases (`foundry-evals`) wrote `metric sessions total over 30 days eq 0` for the idle one and `property scaleUnits gt 1; metric sessions max over 30 days le 3` for the other: the property is written under the word `property`. The real run (`cases-run` on 2026-12-07, 21:23 to 21:48 local time, about $1.8 by the estimate of the page) took 785 seconds in the investigation: 8 parts, 16 tool calls and 366,290 tokens, 12 findings, 6 kept and 10 cases opened. Part 4 got no answer (the service answered HTTP 500) and part 6 had no resource of its kinds listed; the other parts went on. Eight of the ten cases made no request because no saving was priced from the bill, and one because the second review did not agree. No rule was dropped as invalid. Code kept 3 patterns, one that it knew already and two new, replayed 4 patterns and recorded 148 resources that the run assessed. The log of the run holds only the resource group and the region of the names and ids that were checked for.

The two new patterns are the first with a condition on a property, and each was checked on the estate by the replay:

| Kind | When | Proposal | Fits |
| --- | --- | --- | --- |
| Virtual network gateway | the highest value of the bandwidth metric over 30 days is at most 2,285,807 and the tier of its SKU is VpnGw1AZ | a person looks | 1 of the 1 |
| `microsoft.app/agents` | the number of managed resources in its knowledge graph configuration is above 0 and its power state is Running | a person looks | 1 of the 1 |

Five patterns exist (these two and the three above). None is confirmed by an independent check or in use. Five leads about resources that Azure Advisor also names were held by Advisor's case, which says that both found them.

## Part 3a: what is built

Code only: no instruction, tool or lock changed, so no agent has a new version.

- **What became of the requests that a pattern led to is counted from the lessons.** A lesson names the pattern that the case of its request was kept as (`LessonRecord.pattern`, from the case's `learned["pattern"]`). The sweep of the timer that writes the lessons (`learning.sync`, every 5 minutes) counts for each pattern that led to a request: approvals, declines by their reason, changes that were undone, and for the changes of which Cost Management showed the saving, how many, what was predicted and what was measured ([`playbook.outcomes`](../../src/case-functions/cases/playbook.py)). The counts are those of the lessons that stand, so a sweep that counts again counts the same, and a lesson that a later answer about the same resource contradicts is left out. The same sweep sends back to the owner an active pattern that has gone wrong (`review`: it is "Checked on the estate" again, with the reason) and stops one that nobody used for 90 days (`expired`).
- **Three of the four confirmations are counted.** A planted resource of its kind that the pattern fits (from the replay), a saving that Cost Management showed after a change that the pattern led to, and, from part 3b, an Azure Advisor cost item for a resource that the pattern fits. A change that somebody made by hand is not counted yet, so a pattern has three confirmations at most.
- **A decline with the reason `policy` is kept as a preference.** The scope is the detector of the case when a detector of the app made it, and the type of the resource when the investigation did ([`playbook.scope_of`](../../src/case-functions/cases/playbook.py)); each answer is counted, and the page lists it with "Delete this preference". The investigation holds back the resources of a type that has a preference with the guard `preference`, so nobody is asked about them again until the owner deletes it. It lowers no pattern.
- **Rule 30 (c) is amended** with the owner's words of 2026-12-07 ("yes. do it al.... now"): beside the detectors for planted waste, a pattern that an AI stated and the owner said may run is run as code ([AGENTS.md](../../AGENTS.md)). Part 3b builds what the amendment allows.
- **What went**: the calibration and the hold of [proposal 15](15-learning.md) (`calibrated_confidence`, `hold`; `cases/learning.py` was no longer part of the agent lock, so no release was needed), the setting `LEARNING_HOLD`, the check `tools/learning-check.py` with its thresholds and its replay set, and the download of the answers on the Operations page. The claim that they improve proposals was not shown (the first run of the check missed two thresholds), and what is not shown to help is not kept. The lessons stay: they feed the counts above.

## Part 3b: what is built

Code only: no instruction, tool or lock changed, so no agent has a new version. The code that applies a pattern is [`cases/patternrun.py`](../../src/case-functions/cases/patternrun.py). The module that makes the changes that people approved is `cases/runner.py`, and it is not this one.

- **A pattern that is in use is applied in each investigation**, after the beats and before the checks of the findings. The patterns are read from the store at that moment, so a pattern that the owner stopped while the beats ran is not applied. A run applies 6 at most: the ones that more independent checks confirmed first, then the ones that more resources fitted. A pattern whose stored conditions are not valid (the record was edited) is not applied.
- **What it is applied to.** The resources of its kind that the run holds, that a tool showed (they have a handle) and for which the run has every value that the conditions compare: a property as the toolbox holds it, a measurement as the tools recorded it over exactly the window of the condition. These are the values that the replay counts. A resource with a value that is not known is neither a hit nor a miss, and the sentence of the finding says how many resources had every value. Nothing is read for it: no tool is called and no query is made, so a pattern finds nothing in a kind that the beats did not measure.
- **What it makes.** One finding for each pattern that has a hit, in the form of an answer of the Investigator: the basis and the proposal of the pattern, the hits with the dearest first (60 at most), the totals that the tools recorded for the measurements of the conditions, a confidence of 0, and a sentence that code wrote from the conditions. The code that reads every finding reads it: the totals are checked, a proposal to delete stays one only for a measured zero of a resource that others do not share, a resource that a finding of the AI has is left to that finding, and the recheck, the guards, the preference of the owner, the pricing and the places of the cap of cases apply.
- **No AI judges it.** The Skeptic is not asked about it. Its case has the step `pattern`, no model, the mark `found: pattern` and the id of the pattern. With no second review it is never proposed as a change: its status is "needs a person", and a request is made only as for any finding of that status, when a saving was priced. A proposal to delete is priced from the bill lines of the resource. A proposal to look states no saving, so nobody is asked about its cases and they stay in the list. A proposal to change has a saving only when a tool showed Azure Advisor's own figure for the resource.
- **What a person reads.** The page, the card, the letter and the ledger say that a pattern that the owner put in use found it and that no AI looked at it in this run. The page quotes the sentence of code under "Why" and no review. The record of the run lists the finding with the part "Pattern" and the second AI "Not asked".
- **What counts it.** The id of the pattern is on the case, so that a request that the case led to is counted for the pattern, and what became of it by the sweep of the lessons (part 3a). The pattern keeps how many resources it found in the latest run that applied it, and the day; the page shows both.
- **What stops it.** The owner's "Stop using this pattern" takes effect when a run next reads the patterns to apply them: a pattern that is stopped by then is not applied. A pattern that goes wrong goes back to the owner by the rules of part 3a (`review`).
- **An Azure Advisor cost item confirms a pattern.** When the replay of a run meets a resource that the pattern fits and for which a tool showed an Azure Advisor cost item that is no purchase of a commitment (no term and no reserved type), the pattern has the confirmation `advisor`, kept once ([`replay.advised`](../../src/case-functions/cases/replay.py)). A purchase of a commitment is about what the subscription buys and says nothing of whether the resource is waste. The page says "an Azure Advisor cost item for a resource that fits it". Advisor's list is still no input of the AIs: it is read by a tool in the run and counted here, and nothing of it is given to a beat.
- **What is not done.** A pattern is not applied to a kind that the run did not measure: reading it for the pattern (one call of the tool `measure` for the type, 80 resources a page) would take time in every run. The fourth confirmation, a change that somebody made by hand on a resource that fits a pattern, is not counted.

## What is built, and what is not

| Part | State |
| --- | --- |
| 1. The records, the page and Azure Advisor's list against Meternaut | Built, tested against fakes and deployed. The pages were read live on 2026-12-07. |
| 2. What the AI states, and what each run is given | Released on 2026-12-07 and run three times. With the rule in the form of the answer the second run stated 7 rules, and code kept 3 as patterns (the other 4 were not valid conditions; the form was changed for that). The third run, with the changed form, dropped none as invalid and kept 3, so five patterns exist. |
| 3a. What became of the requests, the preference, rule 30 (c) and what went | Built and deployed on 2026-12-07; the third run ran with it. No pattern is in use and no request that led from a pattern has been answered, so no count of outcomes, no preference and no guard of this part has been shown on the estate. |
| 3b. Applying a pattern that is in use, and the Azure Advisor confirmation | Built and tested against fakes. Not run on the estate: no pattern is in use. A change by hand is not counted as a confirmation. |

## What is not proved

- That an AI states a pattern that code can check. The second run, with the form that shows the rule, stated 7 and code kept 3. After the wording of `on` changed, the third run dropped none as invalid and kept 3, two of them new. Three runs are too few to say how often a rule is valid.
- That the second review states `missing` words, and that they point at what would settle a finding.
- That a pattern that fits the resource that it came from fits other resources of the kind. That is what the replay counts: 1 of 2, 98 of 98 and 3 of 3 for the first three patterns and 1 of 1 for each of the two that came later, which says how many resources it was checked on and not whether they are waste. A replay reads a measurement only for the resources that its run measured, so a pattern with a measurement in it is counted on a part of the kind and says how many.
- That what a pattern in use finds is worth a person's time. It is applied to what the run measured, with no second review, and what people answer to the requests that it leads to is what counts it. No pattern has been in use.
- That a replay fits the time of a real run: it adds one query of Resource Graph for each kind that no beat listed, and it starts only with 60 seconds left.
- That 80 percent of the planted resources is the right bar. It was written before any measurement, and nothing was measured.
- That the cost of an investigation is $5 for a million tokens. The price is an estimate, and the page says so.
- That the 1,000 newest cases that the pages read hold every Advisor item.
