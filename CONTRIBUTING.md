# Contributing

Meternaut is open source under the MIT licence ([LICENSE](LICENSE)). A change comes in as a pull request against `main`.

## Before you start

- Read [AGENTS.md](AGENTS.md). It holds the rules for code, documents and wording, and the reason for each.
- Every sentence that a person reads in a page, a letter or a card states a fact (rule 43). The pages follow the [style guide](docs/ui/style-guide.html).
- This repository is public (rule 37). Never put a credential, an identifier of an Azure estate (a subscription id, a tenant id, an object id, the suffix of a deployed name) or the name of another project in a file, a commit message or a pull request.

## Run the checks

Python 3.13 runs every check. Run them before you open a pull request:

```
python tools/check-docs.py --strict
python tools/workflow-lint.py
python tools/build-site.py
python -m unittest discover -s tools/tests
pip install --require-hashes -r src/case-functions/requirements.txt
python -m unittest discover -s src/case-functions/tests
```

## Open the pull request

- Branch from `main`. A change of the code of the app comes with its tests.
- Say what changed, what was checked and what was not, in [CHANGELOG.md](CHANGELOG.md).
- The check `checks` runs the same steps and has to pass before a merge. A run from a fork waits for the owner's approval.
- A change to `.github/`, `tools/`, `environment/`, the tests or the rules is read in full before it is merged.
- Nothing in this repository changes Azure by itself. A change to the Azure resources of the project goes through the Hub, a GitHub Actions workflow that the owner starts (rule 18). A change that saves money is made by the running app, after a person approves it, with that person's own rights.

## Report a vulnerability

Privately, as [SECURITY.md](SECURITY.md) says. Do not open an issue for it.

## Where things are

- [README.md](README.md): what Meternaut is, how to install it and what each folder holds.
- [docs/README.md](docs/README.md): the index of the documents, by what you want to do.
- [The site](https://tinodo.github.io/meternaut/): how it works, how to operate it and what is proved.
