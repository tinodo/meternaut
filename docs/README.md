# Documents

The index of the documents in this repository. [The status page](https://tinodo.github.io/meternaut/status.html) says what runs today. The idea, the design, the experience design and the build plan describe the target system. The decision records say what was decided and built, and what was checked.

## Start here

| If you want to | Start with |
|---|---|
| Understand the idea | [01 The north star](01-north-star.md), then [how it works](https://tinodo.github.io/meternaut/how-it-works.html) |
| Decide on a request, as an approver | [An example request](https://tinodo.github.io/meternaut/example.html) and the [UI style guide](ui/style-guide.html) |
| Run Meternaut | [Operate](https://tinodo.github.io/meternaut/operate.html): the four switches and what to do when something goes wrong |
| Install it | [Install](https://tinodo.github.io/meternaut/install.html), [Access and onboarding](proposals/03-access-and-onboarding.md) and [the bootstrap page](../environment/BOOTSTRAP.md) |
| Check what is proved | [The status page](https://tinodo.github.io/meternaut/status.html) and [the changelog](../CHANGELOG.md) |
| Change the code or the documents | [The README](../README.md), [the rules of the repository](../AGENTS.md) and [the design](design/README.md) |
| Learn from an incident | [The weekly letter that repeated](history/2026-12-16-the-weekly-letter-that-repeated.md) |

## The idea

| Document | What it covers |
|---|---|
| [01 The north star](01-north-star.md) | The whole idea: five kinds of work (study, survey, test, act, grow) around one shared memory. Start here |
| [02 Studying Azure](02-learning-azure.md) | How the AI learns how Azure services charge: read, decode, check against the bill, keep fresh |
| [03 The estate and the investigation](03-estate-and-investigation.md) | How the AI understands one customer's estate and finds what is wrong |
| [04 Finding out without spending](04-finding-out-without-spending.md) | How it learns what it cannot read: ask, look, replay, follow, pool, trial |
| [05 Recommend, act, verify](05-recommend-act-verify.md) | How a finding becomes a change that sticks |
| [06 People and conversation](06-people-and-conversation.md) | How the AI talks to people in Teams, e-mail, text, voice and meetings, and learns from what they know |
| [07 Getting smarter](07-getting-smarter.md) | Predictions scored against reality, evaluation on sealed test cases, and the shared Commons |
| [08 The outer rims](08-outer-rims.md) | "What if?" ideas beyond the first version |
| [09 The learning contract](09-the-learning-contract.md) | What changes when the system learns: six things, how each is updated, relied on and tested |
| [10 The press release from the future](10-press-release-from-the-future.md) | A fictional announcement and the hard questions about it |

## The design, the experience and the build plan

| Folder | What it covers |
|---|---|
| [Design](design/README.md) | What the system is and how it is built: architecture, agents and workflows, security and governance, safeguards and drift controls, testing, delivery, cost, decisions and roadmap, agreements and access |
| [Experience design](experience/README.md) | What people see, receive and decide: personas and journeys, Teams cards, letters, web pages, dashboards, attention and trust, accessibility and testing |
| [Build plan](build-plan/README.md) | What is built first and how each step is shown to work: the slices of phases 0 and 1a, what the adopting organisation provides, first checks, cost and risks |
| [UI style guide](ui/style-guide.html) | The parts, tokens and writing rules of every page. The stylesheet is [meternaut-ui.css](ui/meternaut-ui.css) |

## Decision records

Each record states one decision, what it changed and what is not proved.

| Record | What it decides or describes |
|---|---|
| [01 The first environment](proposals/01-first-environment.md) | The network, the base and the budget that are deployed first, and the order of the steps |
| [02 The first cases](proposals/02-first-cases.md) | The first piece of Meternaut's own work: a read-only Watch that lists waste leads, two model roles that judge them, and a History of every step |
| [03 Access and onboarding](proposals/03-access-and-onboarding.md) | What Meternaut needs granted outside its own resource group, who grants it, and the installer that checks it |
| [04 The loop](proposals/04-the-loop.md) | How a case becomes a request, an approval, a change and a check |
| [05 Run as the approver](proposals/05-run-as-the-approver.md) | Meternaut holds no right to change Azure: a change runs as the person who approves it, with that person's own rights |
| [06 Foundry agents](proposals/06-foundry-agents.md) | The Watch finds waste with two agents in Microsoft Foundry and generic read-only tools |
| [07 Private by default](proposals/07-private-by-default.md) | The Operator that publishes code and runs scripts from inside the network, and the closing of public endpoints |
| [08 An AI Gateway for the agents](proposals/08-ai-gateway.md) | Every model call goes through the AI Gateway of Azure |
| [09 The decision brief](proposals/09-the-decision-brief.md) | One object behind every page, letter and card, and how advice without a change gets an answer |
| [10 AI security and governance](proposals/10-ai-security-and-governance.md) | The controls of the AI security and the drift check that reads them |
| [11 The agent harness, the drift check and the evaluations](proposals/11-agent-harness-and-evaluation.md) | What surrounds the agents: the harness, the drift check of the agents and the evaluations |
| [12 The investigation toolbox](proposals/12-investigation-toolbox.md) | The read-only tools of the Investigator and what each tool does not tell |
| [13 Teams and Outlook](proposals/13-teams-and-outlook.md) | A card in Teams and a letter in Outlook for every request |
| [14 Families of change](proposals/14-families-of-change.md) | What an approval can change in Azure, and the gates that every change passes |
| [15 Learning](proposals/15-learning.md) | What Meternaut learns from the outcomes of closed requests, and what it does not |
| [16 The Hub on the owner's machine](proposals/16-the-hub-on-the-owners-machine.md) | Superseded: a deploy tool that ran on one machine. The Hub is a GitHub workflow again |
| [17 Reservations: instructions only](proposals/17-reservations-instructions-only.md) | Meternaut buys no reservations. A recommendation is advice, and the record says how a person buys one |
| [18 Making the repository public](proposals/18-making-the-repository-public.md) | What was checked before the repository went public, what was found, and how it is guarded |
| [19 Teams cards through Power Automate](proposals/19-teams-cards-through-power-automate.md) | The default way: a card goes on a private queue and a Power Automate flow posts it, with no bot |
| [20 Teams cards through a bot](proposals/20-teams-cards-through-a-bot.md) | A second way to deliver a card, off by default |
| [21 Savings found](proposals/21-savings-found.md) | The page that adds up every saving by what became of it |
| [22 Advisor first class](proposals/22-advisor-first-class.md) | Every cost recommendation of Azure Advisor is shown, and each decision is counted once |
| [23 What the AI looked at](proposals/23-what-the-ai-looked-at.md) | A record of each investigation and the page that shows it |
| [24 Priced findings](proposals/24-priced-findings.md) | Code works out a saving from the bill lines that a finding names |
| [25 Beats](proposals/25-beats.md) | The investigation looks at the estate in parts, by what each part costs |
| [27 The package without comments](proposals/27-package-without-comments.md) | How the sources reach the Operator, and why they carry their comments |
| [28 Alternative prices](proposals/28-alternative-prices.md) | A tool that shows what another tier or size would cost, from Azure's public price list |
| [29 Held findings](proposals/29-held-findings.md) | A guard holds back the request, not the finding |
| [30 Escalation](proposals/30-escalation.md) | A request to a person never times out and never becomes invisible |
| [31 What a finding proposes](proposals/31-proposals.md) | The settings to lower and the other ways to save on the same resource |
| [32 Real changes](proposals/32-real-changes.md) | A family of change that lowers a number of a real resource, behind the owner's line |
| [33 Real deletes](proposals/33-real-deletes.md) | A family of change that deletes what nothing uses, behind the owner's second line |
| [34 The Playbook](proposals/34-playbook.md) | What an AI found, kept as a pattern that code checks and the owner decides, and the page that shows what was learned |
| [35 Research per finding](proposals/35-research-per-finding.md) | Meternaut reads the surroundings of a resource before it speaks, and a finding that asks for a look reaches a person |
| [36 Usage evidence](proposals/36-usage-evidence.md) | Meternaut reads what shows that a resource is used (the bill, the resource logs, the alert history and the references by address) and gives both AIs the numbers |

## Research, reviews and history

| Document | What it covers |
|---|---|
| [The landscape through the lens of learning](research/landscape.md) | What exists around cost optimisation and how it learns |
| [Inspirations: how agents learn](research/inspirations.md) | Ideas from other agent systems |
| [The cost-trap bank](research/cost-trap-bank.md) | 145 sourced cost traps |
| [The review record](reviews/README.md) | What independent reviewers said about each version, verbatim, and what was done about it |
| [Commit ids before 2026-11-10](history/commit-ids-before-2026-11-10.md) | The documents and the changelog quote commits by the short ids of the private history before the repository went public. This table gives the new ids |
| [The weekly letter that repeated](history/2026-12-16-the-weekly-letter-that-repeated.md) | One incident, 16 to 22 December 2026: what happened, the cause, what was changed, what was measured and what is open |
