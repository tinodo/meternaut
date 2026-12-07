# Meternaut

Meternaut explores the meters of an Azure bill. It finds the spend that nothing uses, asks the person who owns it, and makes the change only after that person approves.

AI agents on Microsoft Foundry find the waste. Code works out the saving from your bill and checks every figure that the agents cite. A person decides. Open source, MIT licence.

**Site:** [tinodo.github.io/meternaut](https://tinodo.github.io/meternaut/) · **Status:** [what runs and what does not](https://tinodo.github.io/meternaut/status.html) · **Report a vulnerability:** [SECURITY.md](SECURITY.md)

## How it works

1. **Read.** The Watch reads every subscription that its identity can read: resources, bills, metrics, locks and the cost recommendations of Azure Advisor.
2. **Find.** Two agents, an Investigator and a Skeptic, look for waste with read-only tools. Nobody tells them what to look for.
3. **Ask.** The person who owns the resource gets one request as a web page, an e-mail and a Teams card, with the evidence and the way to undo the change.
4. **Change.** After the person approves, the change is made with that person's own Azure rights. Meternaut's own roles on the estate are read roles.
5. **Measure.** Code checks the result and reads the saving back from the bill.

More: [how it works](https://tinodo.github.io/meternaut/how-it-works.html), [what it does](https://tinodo.github.io/meternaut/features.html) and [an example request](https://tinodo.github.io/meternaut/example.html).

## Status

On 7 December 2026 Meternaut runs against a real Azure estate of 10 subscriptions. The agents found waste there on their own, among it six disconnected private endpoints. The owner approved the delete of one on 3 December, and the bill confirmed a saving of $7.20 a month ($86 a year). Five requests to delete a disconnected private endpoint wait for a decision. Every other change so far was made on waste that Meternaut planted in its own resource group.

The [status page](https://tinodo.github.io/meternaut/status.html) lists each part as runs in Azure, built and not run, or not built, and says what is not proved.

## Install

Every change to Azure goes through one GitHub Actions workflow, the Hub, which signs in with OpenID Connect and holds no stored credential. A person creates the deploy identity once. After that each step is a run of the Hub with one action.

- [Install guide](https://tinodo.github.io/meternaut/install.html): prerequisites, the order of the actions and how to check each step.
- [environment/BOOTSTRAP.md](environment/BOOTSTRAP.md): the exact commands of the one manual step.
- [docs/proposals/03-access-and-onboarding.md](docs/proposals/03-access-and-onboarding.md): the access that Meternaut needs and who grants it.

## Documentation

- [docs/README.md](docs/README.md): the index of the documents: the idea, the design, the experience design, the build plan and the decision records.
- [CHANGELOG.md](CHANGELOG.md): what changed and when, with what was checked and what was not.
- [AGENTS.md](AGENTS.md): the rules for anyone, human or agent, who works in this repository.

## Repository

| Folder | What is in it |
|---|---|
| `src/case-functions/` | The function app in Python: the Watch, the agents, the approvals, the web pages, the letters and the Teams cards |
| `environment/` | Bicep templates for the Azure resources, and the bootstrap page |
| `.github/workflows/` | `deploy-hub.yml` (the Hub), `checks.yml`, `drift.yml` and `pages.yml` (the site) |
| `tools/` | Installers for access, the sign-in app, the shared mailbox and Teams, and the checks that CI runs |
| `operator/` | Scripts that run in a container group inside the network |
| `powerplatform/` | The Power Automate solution that posts the Teams cards |
| `evaluation/` | Test cases, thresholds and red-team prompts for the agents |
| `docs/` | The documents |
| `site/` | The sources of the public site |

## Develop

Python 3.13. Run these before a pull request:

```
python tools/check-docs.py --strict
python tools/workflow-lint.py
python -m unittest discover -s tools/tests
pip install --require-hashes -r src/case-functions/requirements.txt
python -m unittest discover -s src/case-functions/tests
```

The workflow `checks` runs the same steps on every pull request and has to pass before a merge to `main`. Pull requests from forks wait for the owner's approval before their workflows run. [AGENTS.md](AGENTS.md) has the rules for code, documents and wording.

## Principles

Microsoft technology for the product, with open standards and repository tooling as the exceptions. Aligned with the Cloud Adoption Framework and the Well-Architected Framework. Open source. Agents do the investigation, and a person approves every change.

## Licence

MIT: [LICENSE](LICENSE). The files named `prices-snapshot.json` are Microsoft's data and are not covered ([NOTICE](NOTICE)). Azure, Microsoft Foundry, Microsoft Agent Framework, Microsoft Teams and Microsoft 365 are trademarks of the Microsoft group of companies, named here to say what Meternaut is built on and works with.
