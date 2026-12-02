"""How to make a deleted resource again: a Bicep file of the resource as Azure showed it (proposal 33, "How to undo it").

A person who is asked to delete a resource is shown a file that makes the resource again. It is the resource as it was read, with what Azure sets by itself taken out (its state, its etag, its guid,
the interfaces that Azure made for it). The file makes the RESOURCE again: it does not bring back the data of a disk (a disk is made again empty), the approval of somebody else (a private endpoint
has to be approved again by the owner of its service) or what hung on the resource (the DNS records of a private endpoint belong to its zone group, which is not part of the file). Each of
those is said in a note, in the file and beside it.

Pure: nothing is read or written here. The Watch reads the row that Azure Resource Graph holds for each resource that a person is asked to delete (`READ`), gives it to `restore_of` and keeps the answer in
the facts of the case under `KEY`, where the page reads it (`kept` checks it again before anything shows it). Only what a kind lists below goes into the file (an allow list, so that a property that
Azure adds later never makes the file fail), and a kind that is not listed has no file.
"""
from __future__ import annotations

import datetime as dt
import math
import re
import unicodedata
from typing import Sequence

KEY = "restore"  # where a case keeps the file, in its facts
VERSION = 1  # the version of the file that the builder makes: the Watch reads a file of an older version again
AGE_DAYS = 7  # a file that is older is read again
MAX_CHARS = 6_000  # a file that is longer is not kept: a case is one record of the store, which holds 30,000 characters at the most, and a person reads a file of this size, not a longer one
MAX_RECORD = 26_000  # the length of a whole case, as the store keeps it, that the file must leave room for
MAX_NAME = 60
SYMBOL = "restored"
IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
FILE_CHARS = re.compile(r"[^A-Za-z0-9._-]+")
FILE = re.compile(r"restore-[A-Za-z0-9._-]{1,60}\.bicep")
DAY = re.compile(r"\d{4}-\d{2}-\d{2}")
GROUP_NAME = re.compile(r"[\w.()-]{1,90}")
# The id of a resource at the top level of a resource group, with no character that could leave the string of the query that reads it.
TOP = re.compile(r"/subscriptions/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/resourceGroups/[A-Za-z0-9._()-]{1,90}/providers/[A-Za-z0-9.]{1,64}/[A-Za-z0-9]{1,64}/[A-Za-z0-9._()-]{1,80}",
                 re.IGNORECASE)
READ = "// meternaut:restore-read\nresources\n| where id in~ ({ids})\n| project id, name, type, location, tags, sku, zones, properties"
HIDDEN = ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp")  # control, format (direction and zero-width), surrogate, private-use, unassigned, line and paragraph separators
ESCAPES = {"\\": "\\\\", "'": "\\'", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
STAMP = "%Y-%m-%d"

ID = {"id": True}  # a reference to another resource
PE_CONNECTION = {"name": True, "properties": {"privateLinkServiceId": True, "groupIds": True, "requestMessage": True}}
KINDS = {
    "microsoft.network/privateendpoints": {
        "type": "Microsoft.Network/privateEndpoints", "api": "2024-05-01", "noun": "private endpoint", "top": ("location", "tags"),
        "properties": {"subnet": ID, "customNetworkInterfaceName": True, "privateLinkServiceConnections": PE_CONNECTION, "manualPrivateLinkServiceConnections": PE_CONNECTION,
                       "ipConfigurations": {"name": True, "properties": {"groupId": True, "memberName": True, "privateIPAddress": True}}, "applicationSecurityGroups": ID},
        "notes": ("The owner of the service has to approve the connection again.", "The DNS zone group of the endpoint is not part of this file, so its DNS records are not made again."),
    },
    "microsoft.network/publicipaddresses": {
        "type": "Microsoft.Network/publicIPAddresses", "api": "2024-05-01", "noun": "public IP address", "top": ("location", "tags", "sku", "zones"),
        "properties": {"publicIPAllocationMethod": True, "publicIPAddressVersion": True, "idleTimeoutInMinutes": True, "deleteOption": True, "publicIPPrefix": ID,
                       "dnsSettings": {"domainNameLabel": True, "domainNameLabelScope": True, "reverseFqdn": True},
                       "ddosSettings": {"protectionMode": True, "ddosProtectionPlan": ID}, "ipTags": {"ipTagType": True, "tag": True}},
        "sku": {"name": True, "tier": True},
        "notes": ("The address that was released may not be given again, so the new one can differ.",),
    },
    "microsoft.network/networkinterfaces": {
        "type": "Microsoft.Network/networkInterfaces", "api": "2024-05-01", "noun": "network interface", "top": ("location", "tags"),
        "properties": {"networkSecurityGroup": ID, "enableAcceleratedNetworking": True, "enableIPForwarding": True, "disableTcpStateTracking": True, "nicType": True,
                       "dnsSettings": {"dnsServers": True, "internalDnsNameLabel": True},
                       "ipConfigurations": {"name": True, "properties": {"primary": True, "privateIPAllocationMethod": True, "privateIPAddress": True, "privateIPAddressVersion": True, "subnet": ID,
                                                                         "publicIPAddress": ID, "applicationSecurityGroups": ID, "loadBalancerBackendAddressPools": ID,
                                                                         "loadBalancerInboundNatRules": ID}}},
        "notes": ("A private address that Azure gave out by itself can differ.",),
    },
    "microsoft.network/natgateways": {
        "type": "Microsoft.Network/natGateways", "api": "2024-05-01", "noun": "NAT gateway", "top": ("location", "tags", "sku", "zones"),
        "properties": {"idleTimeoutInMinutes": True, "publicIpAddresses": ID, "publicIpPrefixes": ID},
        "sku": {"name": True},
        "notes": ("The subnets that used it are not changed by this file.",),
    },
    "microsoft.network/loadbalancers": {
        "type": "Microsoft.Network/loadBalancers", "api": "2024-05-01", "noun": "load balancer", "top": ("location", "tags", "sku"),
        "properties": {"backendAddressPools": {"name": True},
                       "frontendIPConfigurations": {"name": True, "zones": True, "properties": {"privateIPAllocationMethod": True, "privateIPAddress": True, "privateIPAddressVersion": True,
                                                                                                "subnet": ID, "publicIPAddress": ID, "publicIPPrefix": ID}},
                       "probes": {"name": True, "properties": {"protocol": True, "port": True, "intervalInSeconds": True, "numberOfProbes": True, "probeThreshold": True, "requestPath": True}}},
        "sku": {"name": True, "tier": True},
        "notes": ("What sent traffic to it is not changed by this file.",),
    },
    "microsoft.compute/disks": {
        "type": "Microsoft.Compute/disks", "api": "2024-03-02", "noun": "disk", "top": ("location", "tags", "sku", "zones"),
        "properties": {"diskSizeGB": True, "tier": True, "networkAccessPolicy": True, "publicNetworkAccess": True, "maxShares": True, "burstingEnabled": True, "supportsHibernation": True,
                       "diskIOPSReadWrite": True, "diskMBpsReadWrite": True, "encryption": {"type": True, "diskEncryptionSetId": True}},
        "sku": {"name": True},
        "notes": ("The disk is made again empty: its data is not part of this file.",), "data": True,
    },
}


def has_file(rtype: object) -> bool:
    """Whether a resource of this type has a file that makes it again."""
    return isinstance(rtype, str) and rtype.strip().lower() in KINDS


def read_query(ids: Sequence[str]) -> str:
    """The query of Azure Resource Graph that reads the rows of resources, for ids that are each the id of one resource of the top level of a group. Raises ValueError for any other id."""
    if not ids or any(TOP.fullmatch(item) is None for item in ids):
        raise ValueError("an id that is not the id of a resource of the top level of a resource group")
    return READ.format(ids=", ".join(f"'{item}'" for item in ids))


def _empty(value: object) -> bool:
    return value is None or value == "" or value == [] or value == {}


def _pick(value: object, shape: object) -> object:
    """The part of `value` that `shape` lists: a dict of the keys to keep (each with the shape of its value), or True for a value that is kept as it is. A list is picked element by element, and what comes
    out empty is left out."""
    if shape is True:
        return value
    if isinstance(value, list):
        return [item for item in (_pick(element, shape) for element in value) if not _empty(item)]
    if not isinstance(value, dict) or not isinstance(shape, dict):
        return None
    picked = {key: sub for key, sub in ((key, _pick(value[key], inner)) for key, inner in shape.items() if key in value and not _empty(value[key])) if not _empty(sub)}
    return picked


def _hidden(char: str) -> bool:
    return ord(char) < 32 or ord(char) == 127 or unicodedata.category(char) in HIDDEN


def _text(value: str) -> str:
    """A string of Bicep. A character that hides or reorders text is written as its escape, so that the file reads as it runs."""
    out = []
    for char in value:
        if char in ESCAPES:
            out.append(ESCAPES[char])
        elif _hidden(char):
            out.append(f"\\u{{{ord(char):x}}}")
        else:
            out.append(char)
    return "'" + "".join(out).replace("${", "\\${") + "'"


def _line(value: str) -> str:
    """One line of a comment: runs of white space become one space, and a character that hides or reorders text is dropped."""
    return " ".join("".join(char for char in value if char.isspace() or not _hidden(char)).split())


def _key(name: str) -> str:
    return name if IDENTIFIER.fullmatch(name) else _text(name)


def _render(value: object, depth: int = 0) -> str:
    """A value as Bicep writes it: an object, an array, a string, a number or a bool. A value of any other kind is left to the caller (it never gets here: `_pick` keeps what a file may hold)."""
    pad, inner = "  " * depth, "  " * (depth + 1)
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float) and math.isfinite(value):
        return f"{value:g}"
    if isinstance(value, str):
        return _text(value)
    if isinstance(value, dict):
        lines = [f"{inner}{_key(str(key))}: {_render(item, depth + 1)}" for key, item in value.items() if not _empty(item)]
        return "{\n" + "\n".join(lines) + f"\n{pad}}}" if lines else "{}"
    if isinstance(value, list):
        lines = [f"{inner}{_render(item, depth + 1)}" for item in value]
        return "[\n" + "\n".join(lines) + f"\n{pad}]" if lines else "[]"
    raise ValueError("a value that a Bicep file cannot hold")


def _tidy(kind: str, shown: dict, properties: dict) -> dict:
    """What a kind needs that a plain pick cannot say: a dynamic private address is Azure's to give, the numbers of operations of a disk are the owner's only for the two kinds that take them, and a disk
    is made empty."""
    if kind == "microsoft.network/networkinterfaces":
        for config in properties.get("ipConfigurations", []):
            inside = config.get("properties", {})
            if str(inside.get("privateIPAllocationMethod", "")).lower() == "dynamic":
                inside.pop("privateIPAddress", None)
    if kind == "microsoft.network/loadbalancers":
        for config in properties.get("frontendIPConfigurations", []):
            inside = config.get("properties", {})
            if str(inside.get("privateIPAllocationMethod", "")).lower() == "dynamic":
                inside.pop("privateIPAddress", None)
    if kind == "microsoft.compute/disks":
        name = str(shown.get("sku", {}).get("name", "")).lower()
        if name not in ("ultrassd_lrs", "premiumv2_lrs"):
            properties.pop("diskIOPSReadWrite", None)
            properties.pop("diskMBpsReadWrite", None)
        properties["creationData"] = {"createOption": "Empty"}
    return properties


def file_name(name: str) -> str:
    """The name of the file of a resource: `restore-` and its name, with every character that a file name may not hold made a hyphen."""
    return f"restore-{FILE_CHARS.sub('-', name).strip('-')[:MAX_NAME] or 'resource'}.bicep"


def restore_of(row: object, now: dt.datetime) -> dict | None:
    """The file that makes the resource of one row of Azure Resource Graph again (`id`, `name`, `type`, `location`, `tags`, `sku`, `zones`, `properties`): {"file", "bicep", "notes", "readAt"}, or
    None for a row that is no resource of a listed kind, that has no name or no location, or whose file would be longer than MAX_CHARS. It never raises."""
    try:
        if not isinstance(row, dict):
            return None
        kind = str(row.get("type") or "").strip().lower()
        known = KINDS.get(kind)
        name, location, resource_id = str(row.get("name") or "").strip(), str(row.get("location") or "").strip(), str(row.get("id") or "")
        if known is None or not name or not location:
            return None
        body: dict = {"name": name, "location": location}
        for key in known["top"]:
            if key == "location" or _empty(row.get(key)):
                continue
            body[key] = _pick(row[key], known.get("sku", True)) if key == "sku" else row[key]
        properties = _pick(row.get("properties"), known["properties"]) if isinstance(row.get("properties"), dict) else {}
        properties = _tidy(kind, body, properties if isinstance(properties, dict) else {})
        if properties:
            body["properties"] = properties
        group = re.search(r"/resourceGroups/([^/]+)/", resource_id, re.IGNORECASE)
        group_name = group.group(1) if group is not None and GROUP_NAME.fullmatch(group.group(1)) else ""
        day = (now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)).astimezone(dt.timezone.utc).strftime(STAMP)
        notes = tuple(known["notes"])
        where = f"the resource group {group_name}" if group_name else "its resource group"
        file = file_name(name)
        head = [f"// Makes the {known['noun']} {_line(name)} again, as it was read on {day}.",
                f"// Deploy it to {where}: az deployment group create --resource-group \"{group_name or '<resource group>'}\" --template-file {file}",
                *(f"// {note}" for note in notes)]
        text = "\n".join(head) + f"\n\nresource {SYMBOL} {_text(known['type'] + '@' + known['api'])} = {_render(body)}\n"
        return ({"file": file, "bicep": text, "notes": list(notes), "readAt": day, "data": bool(known.get("data")), "v": VERSION} if len(text) <= MAX_CHARS else None)
    except (ValueError, TypeError, AttributeError):
        return None


def kept(found: object) -> dict | None:
    """The file that a case keeps (`KEY` in its facts), checked again before anything shows it: the name of the file, the text (it must hold the one resource that the builder writes), the notes, the day it
    was read and whether the data of the resource is lost. None for anything else."""
    if not isinstance(found, dict):
        return None
    file, text, notes, read = found.get("file"), found.get("bicep"), found.get("notes"), found.get("readAt")
    if not (isinstance(file, str) and FILE.fullmatch(file) and isinstance(text, str) and 0 < len(text) <= MAX_CHARS and f"\nresource {SYMBOL} '" in text
            and isinstance(notes, list) and all(isinstance(note, str) for note in notes) and isinstance(read, str) and DAY.fullmatch(read) and found.get("v") == VERSION):
        return None
    return {"file": file, "bicep": text, "notes": [note[:240] for note in notes[:4]], "readAt": read, "data": found.get("data") is True, "v": VERSION}


def due(found: object, now: dt.datetime) -> bool:
    """Whether the file that a case keeps has to be read again: there is none that `kept` accepts, or it was read AGE_DAYS ago or more."""
    held = kept(found)
    if held is None:
        return True
    try:
        read = dt.datetime.strptime(held["readAt"], STAMP).replace(tzinfo=dt.timezone.utc)
    except ValueError:
        return True
    return (now if now.tzinfo else now.replace(tzinfo=dt.timezone.utc)) - read >= dt.timedelta(days=AGE_DAYS)
