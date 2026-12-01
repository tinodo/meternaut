"""The settings of the loop that follows a case: the store, the resource groups where a change may be made, the sign-in to Azure, the people, the function app and the Teams cards.
They are optional as a whole.

When `STORE_ACCOUNT_NAME` is not set the app is the Watch alone (a run is written to the History and to nothing else), which is what it was before the loop.
When it is set, everything that the loop needs has to be set and valid, and the app refuses to start the loop with a part missing. The three settings of the
sign-in to Azure are set together or not at all: without them the loop works, but nobody can approve a change (the app says so). `MAIL_SENDER` is the shared mailbox that the
letters go from, and `TEAMS_CARDS_QUEUE` the name of the Storage queue, in the same storage account, that the Teams cards are put on (cases/teamsqueue.py): each is optional, and without
it that way of telling a person is off. `TEAMS_DELIVERY` (`queue`, the default, or `bot`: cases/teamsbot.py) says how a card goes to Teams; a bot way whose settings are not complete is off, and that
never stops the loop.

`CHANGE_SCOPES` is the list of Meternaut's OWN resource groups in which a change may be made: `<subscription id>/<resource group>`, separated by commas. The template gives it exactly the
one group where Meternaut plants waste of its own. Reading more does not widen it (AGENTS.md rule 29), and nothing here lets a change reach a resource that Meternaut did not plant:
cases/families/gates.py holds that second gate. An app that was deployed before the list existed has the two older settings `CHANGE_RESOURCE_GROUP` and `CHANGE_SUBSCRIPTION_ID`, which
name the same one group: they are read only when `CHANGE_SCOPES` is not set. `REAL_CHANGE_SCOPES` is a list of its own, empty by default, of the groups of the owner's real resources in which the families
`change-setting` (it may lower a number) and `delete-unused-resource` (it may delete what nothing uses) may act, each once its own owner's line in cases/families/gates.py is on; a group in both lists is refused.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Mapping

from .families.gates import ChangeScope, Gates, parse_scopes

STORE_ACCOUNT_NAME = "STORE_ACCOUNT_NAME"
CHANGE_SCOPES = "CHANGE_SCOPES"
# The groups of the owner's REAL resources, in which the families `change-setting` (it may lower a number of a resource) and `delete-unused-resource` (it may delete what nothing uses) may act once he has switched
# the matching line on in cases/families/gates.py (the lines are his alone): the same syntax as CHANGE_SCOPES and a list of its own, empty by default. A group is in one of the two lists and never in both.
REAL_CHANGE_SCOPES = "REAL_CHANGE_SCOPES"
CHANGE_RESOURCE_GROUP = "CHANGE_RESOURCE_GROUP"
CHANGE_SUBSCRIPTION_ID = "CHANGE_SUBSCRIPTION_ID"
SIGNIN_TENANT_ID = "SIGNIN_TENANT_ID"
SIGNIN_CLIENT_ID = "SIGNIN_CLIENT_ID"
# The setting that the platform's own sign-in reads, too: the client id of the managed identity that presents the federated assertion of the app registration.
SIGNIN_ASSERTION_CLIENT_ID = "OVERRIDE_USE_MI_FIC_ASSERTION_CLIENTID"
CONSOLE_HOST = "CONSOLE_HOST"
MAIL_SENDER = "MAIL_SENDER"
# The name of the Storage queue (in the same storage account as the records) that a flow of Power Automate reads to post the Teams cards (cases/teamsqueue.py). Not set: no card is sent.
TEAMS_CARDS_QUEUE = "TEAMS_CARDS_QUEUE"
# The way that a card goes to Teams: `queue` (the default) or `bot` (cases/teamsbot.py: the app's own identity, no person). The bot way needs the three settings after it and the tenant of the sign-in;
# when one is missing or wrong the way is off, which is no card at all and the letters instead, and the Operations page says why (a half-set bot way never stops the loop).
TEAMS_DELIVERY = "TEAMS_DELIVERY"
TEAMS_BOT_APP_ID = "TEAMS_BOT_APP_ID"
TEAMS_BOT_IDENTITY_CLIENT_ID = "TEAMS_BOT_IDENTITY_CLIENT_ID"
TEAMS_SERVICE_URL = "TEAMS_SERVICE_URL"
PLANTED_TAG = "PLANTED_TAG"
RECHECK_DAYS = "RECHECK_DAYS"
# The ladder of a request that waits (cases/escalation.py, AGENTS.md rule 38). A request never expires, so there is no setting for how long it waits. ESCALATE_TO says whom the ladder asks after the
# people that the request was made for: `contacts` (the escalation contacts: the default) or `managers` (the manager that Microsoft Entra names first, which needs the Graph permission
# User.Read.All, then the contacts); `off` is refused. The days of the first four steps, the days between the weekly steps after them, the name of the escalation tag, the addresses that are
# never written to, and how often and for how long a person may put a request off.
ESCALATE_TO = "ESCALATE_TO"
ESCALATION_DAYS = "ESCALATION_DAYS"
ESCALATION_REPEAT_DAYS = "ESCALATION_REPEAT_DAYS"
ESCALATION_TAG = "ESCALATION_TAG"
ESCALATION_DENY = "ESCALATION_DENY"
ESCALATION_SNOOZES = "ESCALATION_SNOOZES"
ESCALATION_SNOOZE_DAYS = "ESCALATION_SNOOZE_DAYS"

GUID = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
ACCOUNT = re.compile(r"^[a-z0-9]{3,24}$")
# The name of a queue: 3 to 63 lowercase letters, digits and hyphens, beginning and ending with a letter or a digit, with no two hyphens in a row.
QUEUE = re.compile(r"^(?=.{3,63}$)[a-z0-9]+(?:-[a-z0-9]+)*$")
GROUP = re.compile(r"^[A-Za-z0-9._()-]{1,90}$")
HOST = re.compile(r"^[a-z0-9]([a-z0-9.-]{0,200}[a-z0-9])?$")
# The sender's address goes into a web address: only what mail.py accepts there.
SENDER_ADDRESS = re.compile(r"^[A-Za-z0-9._-]{1,64}@[A-Za-z0-9.-]{1,200}\.[A-Za-z]{2,24}$")
TAG = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
REQUIRED = (STORE_ACCOUNT_NAME, CONSOLE_HOST)
SIGNIN = (SIGNIN_TENANT_ID, SIGNIN_CLIENT_ID, SIGNIN_ASSERTION_CLIENT_ID)


class LoopConfigError(Exception):
    """One or more settings of the loop are missing or wrong; the text lists every one."""


# The one address that the app sends to: the Bot Connector of the public cloud, whose token request this app makes. GCC, GCC High and DoD have other addresses and are not served. The setting
# TEAMS_SERVICE_URL is empty or this address (a missing closing slash is added): any other value turns the way off, so that the token of the bot never goes to another host.
DEFAULT_SERVICE_URL = "https://smba.trafficmanager.net/teams/"


@dataclass(frozen=True)
class TeamsWay:
    """How the Teams cards go. `way` is `queue`, `bot` or `off`; `why` is the one plain sentence that says why it is off (a bot way whose settings are missing or wrong fails closed)."""

    way: str = "queue"
    why: str = ""
    app_id: str = ""
    identity_client_id: str = ""
    tenant_id: str = ""
    service_url: str = DEFAULT_SERVICE_URL


def _teams(env: Mapping[str, str], tenant: str | None) -> TeamsWay:
    way = (env.get(TEAMS_DELIVERY) or "").strip().lower() or "queue"
    if way == "queue":
        return TeamsWay()
    given = {name: (env.get(name) or "").strip() for name in (TEAMS_BOT_APP_ID, TEAMS_BOT_IDENTITY_CLIENT_ID, TEAMS_SERVICE_URL)}
    url = given[TEAMS_SERVICE_URL].lower()
    wrong = [f"{TEAMS_DELIVERY} is neither queue nor bot"] if way != "bot" else [f"{name} is not set" if not value else f"{name} is not a client id"
                                                                                  for name, value in given.items() if name != TEAMS_SERVICE_URL and not GUID.match(value)]
    if way == "bot":
        wrong += ([] if tenant else [f"{SIGNIN_TENANT_ID} is not set"]) + ([] if not url or (url if url.endswith("/") else url + "/") == DEFAULT_SERVICE_URL else [f"{TEAMS_SERVICE_URL} is not the Bot Connector's address"])
    if wrong:
        return TeamsWay("off", f"No Teams card is tried and the letters go instead: {', '.join(wrong)}.")
    return TeamsWay("bot", "", given[TEAMS_BOT_APP_ID].lower(), given[TEAMS_BOT_IDENTITY_CLIENT_ID].lower(), tenant or "", DEFAULT_SERVICE_URL)


def bot_way(env: Mapping[str, str], tenant: str | None) -> TeamsWay:
    """The bot way by the bot's own settings, whatever TEAMS_DELIVERY says: `bot`, or `off` with the reason. The test card (cases/offers.card_test) proves the way with it before the owner switches the delivery
    to `bot`; the rules are the ones of `_teams`, which the loop uses, so that the test proves what the loop will do."""
    return _teams({**env, TEAMS_DELIVERY: "bot"}, tenant)


@dataclass(frozen=True)
class EscalationSettings:
    """The settings of the ladder, as `escalation_of` reads them: whom it asks (`to`), the age in days of the first four steps and the days between the later ones, the tag, the addresses that are
    never written to, and the put-offs that a request may have (how many, and how many days each holds the next step back)."""

    to: str = "contacts"
    days: tuple[int, ...] = (3, 7, 14, 21)
    repeat_days: int = 7
    tag: str = "escalation"
    deny: tuple[str, ...] = ()
    snoozes: int = 3
    snooze_days: int = 7

    @property
    def managers(self) -> bool:
        return self.to == "managers"


def escalation_of(env: Mapping[str, str], problems: list[str]) -> EscalationSettings:
    """The ladder's settings: a value that is wrong is a problem, and the default is used. `off` is refused in plain words: a request that waits is never left alone."""
    to = (env.get(ESCALATE_TO) or "").strip().lower() or "contacts"
    if to == "off":
        problems.append(f"{ESCALATE_TO} cannot be off: a request that nobody answers is always passed on (AGENTS.md rule 38), so use contacts or managers")
    elif to not in ("contacts", "managers"):
        problems.append(f"{ESCALATE_TO} is neither contacts nor managers")
    raw_days, days = (env.get(ESCALATION_DAYS) or "").strip(), EscalationSettings.days
    if raw_days:
        try:
            days = tuple(int(part) for part in raw_days.split(","))
        except ValueError:
            problems.append(f"{ESCALATION_DAYS} is four whole numbers of days, such as 3,7,14,21")
        else:
            if len(days) != 4 or any(d < 1 or d > 365 for d in days) or list(days) != sorted(set(days)):
                problems.append(f"{ESCALATION_DAYS} is four days, from 1 to 365, each later than the one before")
                days = EscalationSettings.days
    tag = (env.get(ESCALATION_TAG) or "").strip() or "escalation"
    if not TAG.match(tag):
        problems.append(f"{ESCALATION_TAG} is not a tag name")
    return EscalationSettings(
        to if to in ("contacts", "managers") else "contacts", days, _integer(env, ESCALATION_REPEAT_DAYS, 1, 90, 7, problems), tag,
        tuple(item.strip().lower() for item in (env.get(ESCALATION_DENY) or "").split(",") if item.strip()),
        _integer(env, ESCALATION_SNOOZES, 0, 10, 3, problems), _integer(env, ESCALATION_SNOOZE_DAYS, 1, 30, 7, problems))


@dataclass(frozen=True)
class LoopSettings:
    store_account: str
    change_scopes: tuple[ChangeScope, ...]
    console_host: str
    mail_sender: str | None
    planted_tag: str
    recheck_days: int
    signin_tenant_id: str | None = None
    signin_client_id: str | None = None
    signin_assertion_client_id: str | None = None
    cards_queue: str | None = None  # the queue that the Teams cards are put on; None: no card is sent
    teams: TeamsWay = TeamsWay()  # how the cards go to Teams (TEAMS_DELIVERY): the queue, the bot, or off with the reason
    escalation: EscalationSettings = EscalationSettings()  # the ladder of a request that waits
    real_change_scopes: tuple[ChangeScope, ...] = ()  # the groups of real resources in which `change-setting` and `delete-unused-resource` may act, when the owner's lines allow it (REAL_CHANGE_SCOPES)

    @property
    def base_url(self) -> str:
        return f"https://{self.console_host}"

    @property
    def gates(self) -> Gates:
        return Gates(self.change_scopes, self.planted_tag, self.real_change_scopes)


def _integer(env: Mapping[str, str], name: str, low: int, high: int, default: int, problems: list[str]) -> int:
    raw = (env.get(name) or "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        problems.append(f"{name} is not a whole number")
        return default
    if not low <= value <= high:
        problems.append(f"{name} is not between {low} and {high}")
    return value


def _scopes(env: Mapping[str, str], problems: list[str]) -> tuple[ChangeScope, ...]:
    """The scopes of a change: CHANGE_SCOPES, or, when it is not set, the one group that the two older settings name. A problem is added to `problems`, never raised."""
    listed = (env.get(CHANGE_SCOPES) or "").strip()
    if listed:
        scopes, found = parse_scopes(listed)
        problems += [f"{CHANGE_SCOPES}: {problem}" for problem in found]
        return scopes
    group, subscription = (env.get(CHANGE_RESOURCE_GROUP) or "").strip(), (env.get(CHANGE_SUBSCRIPTION_ID) or "").strip()
    if not group and not subscription:
        problems.append(f"{CHANGE_SCOPES} is not set")
        return ()
    for name, value, pattern, what in ((CHANGE_RESOURCE_GROUP, group, GROUP, "a resource group name"), (CHANGE_SUBSCRIPTION_ID, subscription, GUID, "a subscription id")):
        if not value:
            problems.append(f"{name} is not set")
        elif not pattern.match(value):
            problems.append(f"{name} is not {what}")
    return (ChangeScope(subscription.lower(), group),) if group and subscription and GROUP.match(group) and GUID.match(subscription) else ()


def _real_scopes(env: Mapping[str, str], own: tuple[ChangeScope, ...], problems: list[str]) -> tuple[ChangeScope, ...]:
    """The groups of REAL_CHANGE_SCOPES: empty when it is not set (the default: nothing real can be changed). A group that is also one of Meternaut's own (CHANGE_SCOPES) is a problem: the rules of asking
    leave a case alone in a group of its own, so a real group must never be listed there."""
    listed = (env.get(REAL_CHANGE_SCOPES) or "").strip()
    if not listed:
        return ()
    scopes, found = parse_scopes(listed)
    problems += [f"{REAL_CHANGE_SCOPES}: {problem}" for problem in found]
    both = [scope for scope in scopes if scope.key in {own_scope.key for own_scope in own}]
    problems += [f"{REAL_CHANGE_SCOPES}: a group is also in {CHANGE_SCOPES}, which lists Meternaut's own groups" for _ in both[:1]]
    return tuple(scope for scope in scopes if scope not in both)


def load(env: Mapping[str, str]) -> LoopSettings | None:
    """None when the loop is not configured at all; the settings when it is; LoopConfigError when it is half configured."""
    if not (env.get(STORE_ACCOUNT_NAME) or "").strip():
        return None
    problems = [f"{name} is not set" for name in REQUIRED if not (env.get(name) or "").strip()]
    values = {name: (env.get(name) or "").strip() for name in (*REQUIRED, *SIGNIN, MAIL_SENDER, TEAMS_CARDS_QUEUE, PLANTED_TAG)}
    values[CONSOLE_HOST] = values[CONSOLE_HOST].lower()
    for name, pattern, what in ((STORE_ACCOUNT_NAME, ACCOUNT, "a storage account name"), (CONSOLE_HOST, HOST, "a host name"), (TEAMS_CARDS_QUEUE, QUEUE, "a queue name"),
                                (SIGNIN_TENANT_ID, GUID, "a tenant id"), (SIGNIN_CLIENT_ID, GUID, "a client id"), (SIGNIN_ASSERTION_CLIENT_ID, GUID, "a client id")):
        if values[name] and not pattern.match(values[name]):
            problems.append(f"{name} is not {what}")
    scopes = _scopes(env, problems)
    real = _real_scopes(env, scopes, problems)
    given = [name for name in SIGNIN if values[name]]
    if given and len(given) != len(SIGNIN):
        problems.append(f"{', '.join(SIGNIN)} are set together or not at all")
    if values[MAIL_SENDER] and not SENDER_ADDRESS.match(values[MAIL_SENDER]):
        problems.append(f"{MAIL_SENDER} is not an address")
    if values[PLANTED_TAG] and not TAG.match(values[PLANTED_TAG]):
        problems.append(f"{PLANTED_TAG} is not a tag name")
    recheck = _integer(env, RECHECK_DAYS, 1, 90, 7, problems)
    escalation = escalation_of(env, problems)
    if problems:
        raise LoopConfigError("; ".join(problems))
    return LoopSettings(
        store_account=values[STORE_ACCOUNT_NAME], change_scopes=scopes, console_host=values[CONSOLE_HOST].lower(), mail_sender=values[MAIL_SENDER] or None,
        planted_tag=values[PLANTED_TAG] or "meternaut-planted", recheck_days=recheck, signin_tenant_id=values[SIGNIN_TENANT_ID].lower() or None,
        signin_client_id=values[SIGNIN_CLIENT_ID].lower() or None, signin_assertion_client_id=values[SIGNIN_ASSERTION_CLIENT_ID].lower() or None,
        cards_queue=values[TEAMS_CARDS_QUEUE] or None, teams=_teams(env, values[SIGNIN_TENANT_ID].lower() or None), escalation=escalation, real_change_scopes=real)
