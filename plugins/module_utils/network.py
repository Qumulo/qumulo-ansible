# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The network area: name resolution, time, the cluster's network document, and its authoritative DNS server."""

from __future__ import annotations

import ipaddress
import re
from typing import ClassVar, NamedTuple

from ansible.module_utils.parsing.convert_bool import boolean
from ansible_collections.qumulo.cluster.plugins.module_utils import continuity
from ansible_collections.qumulo.cluster.plugins.module_utils.client import (
    READ_ONLY_WHY,
    QumuloApiError,
    QumuloError,
    QumuloMaybeApplied,
    Route,
    after_writes,
    reading_back,
)
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import NOT_OFFERED_STATUS, _read, _require_configured, get_offered
from ansible_collections.qumulo.cluster.plugins.module_utils.common import SubsetUnavailable
from ansible_collections.qumulo.cluster.plugins.module_utils.continuity import Unavailable, require_continuity
from ansible_collections.qumulo.cluster.plugins.module_utils.identity import Pending
from ansible_collections.qumulo.cluster.plugins.module_utils.resource import Action, Field, Settings
from ansible_collections.qumulo.cluster.plugins.module_utils.version import require, supports

DNS = Route("/v1/dns/configs/system", ("GET", "PATCH"))
TIME = Route("/v2/time/settings", ("GET", "PATCH"))
NTP, HYPERVISOR = "API_TIME_SOURCE_NTP", "API_TIME_SOURCE_HYPERVISOR"


def canonical_ip(text):
    """The canonical text of an IP address, such as 2001:db8::1 for 2001:DB8::0001; ValueError when it is not one."""
    return str(ipaddress.ip_address(text.strip()))


def literal_address(host):
    """api_host's IP address, canonical, when it is one, an IPv6 address in a URL's brackets included; else None."""
    text = host.strip()
    if text.startswith("[") and text.endswith("]"):
        text = text[1:-1]
    try:
        return canonical_ip(text)
    except ValueError:
        return None


def _unmapped(text):
    """An IPv4-mapped IPv6 address as its IPv4 address, as the cluster stores it; any other text as given."""
    try:
        mapped = getattr(ipaddress.ip_address(text.strip()), "ipv4_mapped", None)
    except ValueError:
        return text
    return str(mapped) if mapped else text


def _canonical_servers(servers):
    """Server addresses the cluster stored as sent, in canonical form; text that does not parse is kept, so it shows as a change."""
    out = []
    for server in servers:
        try:
            out.append(canonical_ip(server))
        except ValueError:
            out.append(server)
    return out


class DnsSettings(Settings):
    RETURN_KEY = "dns_settings"
    ROUTE = DNS
    FIELDS: ClassVar[dict[str, Field]] = {
        "servers": Field("dns_servers", read=_canonical_servers),
        "search_domains": Field("dns_search_domains"),
    }

    def __init__(self, module, client):
        super().__init__(module, client)
        # Checked before any request: the cluster refuses a name with ip_address_parse_error only after the read.
        self.servers = None if self.params.get("servers") is None else [self._server(server) for server in self.params["servers"]]

    def desired(self, before):
        after = super().desired(before)
        if self.servers is not None:
            after["servers"] = self.servers
        return after

    @staticmethod
    def _server(server):
        try:
            return canonical_ip(server)
        except ValueError:
            raise QumuloError(f"servers: '{server}' is not an IP address; the cluster accepts DNS servers only as IP addresses") from None


LOOKUP_OVERRIDES = Route("/v1/dns/lookup-override-config", ("GET", "PUT"))
ALIAS = re.compile(r"^[A-Za-z][A-Za-z0-9.-]*[A-Za-z0-9]$")  # the cluster's own rule, from its refusal of other names


def _address_key(text):
    """Sorts addresses as the cluster's own lists do: IPv4 before IPv6, each by value; text that does not parse last."""
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        return (7, 0, text)
    return (address.version, int(address), text)


def _override_address(entry):
    return _canonical_servers([_unmapped(entry["ip_address"])])[0]


def canonical_overrides(entries):
    """Lookup overrides sorted by address, each address canonical and its names in order, which is part of the setting.

    The cluster keeps an address sent in several entries; they read as one, the names in table order without repeats.
    """
    merged = {}
    for entry in entries:
        aliases = merged.setdefault(_override_address(entry), [])
        aliases.extend(alias for alias in entry["aliases"] if alias not in aliases)
    return [{"ip_address": address, "aliases": merged[address]} for address in sorted(merged, key=_address_key)]


def duplicated_addresses(entries):
    """The canonical addresses the cluster's table lists in more than one entry, sorted."""
    seen, twice = set(), set()
    for entry in entries:
        address = _override_address(entry)
        (twice if address in seen else seen).add(address)
    return sorted(twice, key=_address_key)


class DnsLookupOverrides(Settings):
    """The whole lookup override table, PUT only when it differs."""

    RETURN_KEY = "dns_lookup_overrides"
    ROUTE = LOOKUP_OVERRIDES
    WRITE = "PUT"
    FIELDS: ClassVar[dict[str, Field]] = {"overrides": Field("lookup_overrides", read=canonical_overrides)}

    def __init__(self, module, client):
        super().__init__(module, client)
        # Checked before any request, so that a refusal names the entry rather than the server's error.
        seen = set()
        for index, entry in enumerate(self.params["overrides"]):
            where = f"overrides[{index}]"
            try:
                address = canonical_ip(_unmapped(entry["ip_address"]))
            except ValueError:
                raise QumuloError(f"{where}.ip_address: '{entry['ip_address']}' is not an IP address") from None
            if address in seen:
                raise QumuloError(f"overrides: {address} is listed twice; give all of its names in one entry")
            seen.add(address)
            for alias in entry["aliases"]:
                if not ALIAS.match(alias):
                    raise QumuloError(
                        f"{where}.aliases: '{alias}' is not a name the cluster takes; a name starts with a letter, ends with a "
                        "letter or digit, holds only letters, digits, - and ., and is at least two characters long"
                    )
        self.overrides = canonical_overrides(self.params["overrides"])

    def desired(self, before):
        return {**before, "overrides": self.overrides}


CLEAR_DNS_CACHE = Route(
    "/v1/dns/clear-dns-cache",
    ("POST",),
    replay=frozenset({"POST"}),
    why="clearing a cache twice does no harm, so a clear lost to a 5xx or a dropped connection is sent again",
)


class DnsCacheClear(Action):
    """dns_cache_clear: nothing about the cache can be read back, so every run clears it (G-ACTIONS)."""

    RETURN_KEY = "dns_cache_clear"

    def __init__(self, module, client):
        super().__init__(module, client)
        self.caches = sorted(set(self.params["caches"]))
        if not self.caches:
            raise QumuloError("caches is empty, so there is nothing to clear; leave it unset to clear both")

    def plan(self):
        return {"caches": self.caches}

    def perform(self, plan):
        self.client.post(CLEAR_DNS_CACHE, body={"skip_forward_cache": "forward" not in plan["caches"], "skip_reverse_cache": "reverse" not in plan["caches"]})


class TimeSettings(Settings):
    RETURN_KEY = "time_settings"
    ROUTE = TIME
    FIELDS: ClassVar[dict[str, Field]] = {
        "source": Field("source"),
        "ntp_servers": Field("ntp_servers"),
        "use_ad_for_primary": Field("use_ad_for_primary"),
    }

    def __init__(self, module, client):
        super().__init__(module, client)
        for server in self.params.get("ntp_servers") or []:
            if not server or server != server.strip():
                raise QumuloError(f"ntp_servers: {server!r} is empty or has leading or trailing spaces, which the cluster refuses")

    def desired(self, before):
        after = super().desired(before)
        if after.get("source") == NTP and not after.get("ntp_servers"):
            raise QumuloError(f"{NTP} needs at least one entry in ntp_servers")
        if after.get("source") == HYPERVISOR and (after.get("ntp_servers") or after.get("use_ad_for_primary")):
            raise QumuloError(f"{HYPERVISOR} needs ntp_servers: [] and use_ad_for_primary: false; the cluster refuses it with either set")
        return after

    def update(self, current, after, keys):
        try:
            super().update(current, after, keys)
        except QumuloApiError as e:
            # Observed class name unverified on a live Qumulo-managed cluster; matched without its suffix.
            if "time_configuration_disabled" in e.error_class:
                raise QumuloError(
                    f"this cluster's time is managed by Qumulo, so it refuses time settings ({e.error_class}); "
                    "remove the time settings from this cluster's baseline",
                    **e.details,
                ) from None
            raise


NETWORK = Route("/v3/network", ("GET", "PUT"), etag="drift", why="the ETag hashes the nodes' addresses, which change as they are allocated")
NETWORK_VALIDATE = Route(
    "/v3/network/validate",
    ("PUT",),
    etag="omit",
    replay=frozenset({"PUT"}),
    why="validation writes nothing, so the drifting ETag of /v3/network would only fail it with spurious 412s",
)
NETWORK_STATUS = Route("/v3/network/status", ("GET",))
PARTS = ("interfaces", "networks", "floating_ips")
ADDRESS_KEYS = {"STATIC": "static_addresses", "DHCP": "dhcp_addresses", "HOST": "host_addresses"}
NETWORK_FIELDS = ("name", "type", "tenant", "netmask", "default_gateway", "ip_ranges")
# network_config's options for one frontend network, which tenancy_plan takes for the networks of an inventory too.
NETWORK_OPTIONS = {
    "id": {"type": "int", "required": True},
    "name": {"type": "str"},
    "type": {"type": "str", "choices": ["DHCP", "STATIC", "HOST"]},
    "tenant": {"type": "str"},
    "netmask": {"type": "str"},
    "default_gateway": {"type": "str"},
    "ip_ranges": {"type": "list", "elements": "str"},
    "floating_ip_ranges": {"type": "list", "elements": "str"},
}


def _interval(text, strip_ends):
    """(version, first, last) of a single address, a first-last range (last may give only its trailing parts), or a CIDR block."""
    text = text.strip()
    if "/" in text:
        block = ipaddress.ip_network(text, strict=False)
        first, last = int(block.network_address), int(block.broadcast_address)
        if strip_ends and block.version == 4 and block.num_addresses > 2:
            first, last = first + 1, last - 1  # a static network never uses a block's network and broadcast addresses
        return block.version, first, last
    start, dash, end = text.partition("-")
    first = ipaddress.ip_address(start)
    if not dash:
        return first.version, int(first), int(first)
    try:
        # A whole last address, which an IPv6 one compressed with :: writes in fewer than eight groups.
        last = ipaddress.ip_address(end)
    except ValueError:
        sep = "." if first.version == 4 else ":"
        full = first.exploded.split(sep)
        tail = end.split(sep)
        if len(tail) >= len(full):
            raise
        last = ipaddress.ip_address(sep.join(full[: len(full) - len(tail)] + tail))
    if last.version != first.version or int(last) < int(first):
        raise ValueError(text)
    return first.version, int(first), int(last)


def _merge(intervals):
    merged = []
    for version, first, last in sorted(intervals):
        if merged and merged[-1][0] == version and first <= merged[-1][2] + 1:
            merged[-1][2] = max(merged[-1][2], last)
        else:
            merged.append([version, first, last])
    return merged


def _render(version, first, last, concise):
    a, b = ipaddress.ip_address(first), ipaddress.ip_address(last)
    if first == last:
        return str(a)
    if concise and version == 4:
        start, end = str(a).split("."), str(b).split(".")
        same = next(i for i in range(4) if start[i] != end[i])
        return f"{a}-{'.'.join(end[same:])}"  # the server's own form: 10.1.1.20-21
    return f"{a}-{b}"


def canonical_ranges(ranges, strip_ends=False, concise=False):
    """Address ranges merged and sorted, written first-last, or as the server writes them with concise."""
    return [_render(*interval, concise) for interval in _merge(_interval(text, strip_ends) for text in ranges or [])]


def canonical_netmask(text):
    if text in (None, ""):
        return None
    text = str(text).strip().lstrip("/")
    if text.isdigit() and int(text) <= 32:
        return str(ipaddress.IPv4Network(f"0.0.0.0/{text}").netmask)
    if "/" in text:
        block = ipaddress.ip_network(text, strict=False)
        return str(block.netmask) if block.version == 4 else str(block)
    return str(ipaddress.IPv4Network(f"0.0.0.0/{text}").netmask)


def _flatten(network):
    """A wire network in the option shape, canonical, so that two documents the server treats alike compare equal."""
    kind = network["addresses"]["type"]
    block = network["addresses"].get(ADDRESS_KEYS[kind]) or {}
    return {
        "id": network["id"],
        "name": network["name"],
        "type": kind,
        "tenant_id": network.get("tenant_id"),
        "netmask": canonical_netmask(block.get("netmask")),
        "default_gateway": block.get("default_gateway") or None,
        "ip_ranges": canonical_ranges(block.get("ip_ranges")),
        "floating_ip_ranges": canonical_ranges(block.get("floating_ip_ranges")),
    }


def _wire(network):
    """A flattened network as the server takes it."""
    block = {"floating_ip_ranges": canonical_ranges(network["floating_ip_ranges"], concise=True), "netmask": network["netmask"]}
    if network["type"] == "STATIC":
        # The decoder refuses a null gateway (qumulo-findings item 36); "" is a network without one, as the read takes it.
        block = {"default_gateway": network["default_gateway"] or "", "ip_ranges": canonical_ranges(network["ip_ranges"], concise=True), **block}
    wire = {"id": network["id"], "name": network["name"], "addresses": {"type": network["type"], ADDRESS_KEYS[network["type"]]: block}}
    if network["tenant_id"] is not None:
        wire["tenant_id"] = network["tenant_id"]
    return wire


def sendable(document):
    """A wire document as it is sent: a network whose tenant is Pending goes without tenant_id (spec 014, FR-014).

    A Pending tenant is one a check run predicts an earlier task creates, so it has no id yet. It stays in the
    document the task compares, where it differs from every tenant the cluster has.
    """
    networks = [{k: v for k, v in network.items() if not (k == "tenant_id" and isinstance(v, Pending))} for network in document["frontend_networks"]]
    return {**document, "frontend_networks": networks}


BONDS = ("frontend_bond_config", "backend_bond_config")


def _set_keys(entry):
    """A key whose value is null compares equal to one that is left out."""
    return {key: value for key, value in entry.items() if value is not None}


def _canonical_interfaces(interfaces):
    if interfaces is None:
        return None
    out = _set_keys(interfaces)
    for key in BONDS:
        if out.get(key):
            out[key] = _set_keys({**out[key], "networks": sorted(out[key].get("networks") or [])})
    out["frontend_vlans"] = sorted((_set_keys(vlan) for vlan in out.get("frontend_vlans") or []), key=lambda vlan: vlan["vlan_id"])
    return out


def overlay_interfaces(given, live):
    """The task's interfaces over the cluster's: a key the task leaves out keeps the cluster's value.

    Bonds merge key by key. VLANs match by vlan_id, each merging over the cluster's VLAN of that id, and the task's
    list is the whole set of VLANs.
    """
    live = live or {}
    out = {**live, **given}
    for key in BONDS:
        if isinstance(given.get(key), dict) and isinstance(live.get(key), dict):
            out[key] = {**live[key], **given[key]}
    if given.get("frontend_vlans") is not None:
        current = {vlan["vlan_id"]: vlan for vlan in live.get("frontend_vlans") or []}
        out["frontend_vlans"] = [{**current.get(vlan["vlan_id"], {}), **vlan} for vlan in given["frontend_vlans"]]
    return out


def canonical_document(document):
    return {
        "frontend_networks": sorted((_flatten(network) for network in document.get("frontend_networks") or []), key=lambda network: network["id"]),
        "managed_interfaces": _canonical_interfaces(document.get("managed_interfaces")),
    }


def wire_document(document, tenants):
    """network_info's document subset back in the wire shape desired_document reads, each network's tenant given by
    id as identified_document finds it in tenants, the tenant list."""
    identified = identified_document(document, tenants)
    return {"managed_interfaces": identified["managed_interfaces"], "frontend_networks": [_wire(network) for network in identified["frontend_networks"]]}


def identified_document(document, tenants):
    """network_info's document subset, whose networks name their tenant, as a canonical document whose networks carry
    tenant_id instead.

    tenants is the tenant list, as tenant_info gives it. A network's tenant_id is the id of the tenant it names, else of
    the tenant whose networks list it, else None. The list shows a backend-bond network in the tenant the cluster put it
    in, which the subset's null tenant leaves out.
    """
    by_name = {tenant["name"]: tenant["id"] for tenant in tenants}
    holder = {network_id: tenant["id"] for tenant in tenants for network_id in tenant.get("networks") or ()}
    networks = []
    for network in document["frontend_networks"]:
        identified = {key: value for key, value in network.items() if key not in ("tenant", "tenant_id")}
        identified["tenant_id"] = by_name.get(network.get("tenant"), holder.get(network["id"]))
        networks.append(identified)
    return {**document, "frontend_networks": networks}


def same_document(want, have):
    """Equal, except that a tenant_id left to the server matches whatever tenant it chose."""
    if want["managed_interfaces"] != have["managed_interfaces"] or len(want["frontend_networks"]) != len(have["frontend_networks"]):
        return False
    for a, b in zip(want["frontend_networks"], have["frontend_networks"]):
        if {**a, "tenant_id": a["tenant_id"] if a["tenant_id"] is not None else b["tenant_id"]} != b:
            return False
    return True


def wanted_networks(networks, owned_parts, place=lambda index: f"frontend_networks[{index}]"):
    """The task's frontend networks with their ranges and netmasks canonical, or None when it gives none.

    Every field of a part outside owned_parts fails here, before any request. place words the network at an index for
    the messages.
    """
    if networks is None:
        return None
    if not owned_parts & {"networks", "floating_ips"}:
        raise QumuloError("frontend_networks needs networks or floating_ips in owned_parts")
    wanted = []
    for index, network in enumerate(networks):
        where = place(index)
        for field, part in [*((field, "networks") for field in NETWORK_FIELDS), ("floating_ip_ranges", "floating_ips")]:
            if network.get(field) is not None and part not in owned_parts:
                raise QumuloError(f"{where}.{field} is in {part}, which this task does not own; add it to owned_parts")
        if "networks" in owned_parts and not (network.get("name") and network.get("type")):
            raise QumuloError(f"{where} needs name and type, since networks is owned and the list is the whole set of networks")
        entry = dict(network)
        for field in ("ip_ranges", "floating_ip_ranges"):
            if entry.get(field) is not None:
                entry[field] = _checked_ranges(where, field, entry[field], strip_ends=network.get("type") == "STATIC")
        if entry.get("netmask") is not None:
            try:
                entry["netmask"] = canonical_netmask(entry["netmask"])
            except ValueError:
                raise QumuloError(f"{where}.netmask: '{network['netmask']}' is not a netmask") from None
        wanted.append(entry)
    return wanted


def _checked_ranges(where, field, ranges, strip_ends):
    for text in ranges:
        try:
            _interval(text, strip_ends)
        except ValueError:
            raise QumuloError(f"{where}.{field}: '{text}' is not an address range") from None
    return canonical_ranges(ranges, strip_ends)


def desired_document(live, wanted, interfaces, owned_parts, place=lambda index: f"frontend_networks[{index}]"):
    """The wire document a task asks for, built over the live one so that the parts it does not own are kept.

    wanted is wanted_networks' answer, or None when the task gives no frontend networks, and interfaces the task's
    managed_interfaces, or None when it gives none. place words the network at an index of wanted for the messages.
    """
    document = {"managed_interfaces": live.get("managed_interfaces"), "frontend_networks": list(live.get("frontend_networks") or [])}
    if "interfaces" in owned_parts and interfaces is not None:
        document["managed_interfaces"] = overlay_interfaces(interfaces, live.get("managed_interfaces"))
    if wanted is None:
        return document
    current = {network["id"]: _flatten(network) for network in document["frontend_networks"]}
    if "networks" in owned_parts:
        document["frontend_networks"] = [_wire(merge_network(entry, current.get(entry["id"]), owned_parts)) for entry in wanted]
        return document
    for index, entry in enumerate(wanted):
        if entry["id"] not in current:
            raise QumuloError(f"{place(index)}: network id {entry['id']} does not exist")
        if entry.get("floating_ip_ranges") is not None:
            current[entry["id"]]["floating_ip_ranges"] = entry["floating_ip_ranges"]
    document["frontend_networks"] = [_wire(current[network["id"]]) for network in document["frontend_networks"]]
    return document


def planned_document(live, wanted, interfaces, owned_parts, place=lambda index: f"frontend_networks[{index}]"):
    """desired_document, less the tenant of every network the backend bond lists.

    A backend-bond network never carries a tenant (spec 014, FR-013): with one tenant the cluster puts it in that
    tenant, and once there are two, a tenant network with no frontend interface aborts every node.
    """
    document = desired_document(live, wanted, interfaces, owned_parts, place)
    backend = backend_networks(document)
    for network in document["frontend_networks"]:
        if network["id"] in backend:
            network.pop("tenant_id", None)
    return document


def merge_network(entry, live_network, owned_parts):
    """A wanted network over the cluster's flattened one, or over nothing for a new network: a field left unset keeps the cluster's."""
    base = live_network or {
        "id": entry["id"],
        "name": None,
        "type": None,
        "tenant_id": None,
        "netmask": None,
        "default_gateway": None,
        "ip_ranges": [],
        "floating_ip_ranges": [],
    }
    merged = {key: base[key] if entry.get(key) is None else entry[key] for key in base}
    if "floating_ips" not in owned_parts:
        merged["floating_ip_ranges"] = base["floating_ip_ranges"]
    return merged


def holding(document, address):
    """The network of a canonical document whose node or floating ranges hold address, an IP address's text; else None.

    Only a STATIC network has node ranges, so a DHCP or HOST network holds only its floating addresses.
    """
    wanted = ipaddress.ip_address(address)
    for network in document["frontend_networks"]:
        for text in network["ip_ranges"] + network["floating_ip_ranges"]:
            version, first, last = _interval(text, False)
            if version == wanted.version and first <= int(wanted) <= last:
                return network
    return None


def read_status(client):
    """The /v3/network/status answer, read once per module run, or continuity.Unavailable with the reason.

    An HTTP 500, which the Qumulo Core container answers (G-NET-APPLY), and a status the cluster does not offer are
    unavailable; any other failure fails the module.
    """
    if "network_status" not in client.memo:
        try:
            client.memo["network_status"] = client.get(NETWORK_STATUS).data
        except QumuloApiError as e:
            if e.status != 500 and e.status not in NOT_OFFERED_STATUS:
                raise
            client.memo["network_status"] = Unavailable(str(e))
    return client.memo["network_status"]


def checked_status(status, name):
    """status, a /v3/network/status answer given as an option called name, once the parts the address checks read have
    the shapes network_info's status subset gives them; else QumuloError, rather than a traceback from those checks."""

    def items(value, where):
        """The items of value, a list or absent, each of them a dict."""
        if value is None:
            return []
        if not isinstance(value, list):
            raise QumuloError(f"{where} is not as network_info's status subset returns it: a list is expected")
        for index, item in enumerate(value):
            if not isinstance(item, dict):
                raise QumuloError(f"{where}[{index}] is not as network_info's status subset returns it: a dict is expected")
        return value

    for n, node in enumerate(items(status, name)):
        for d, device in enumerate(items(node.get("devices"), f"{name}[{n}].devices")):
            for key in ("network_details", "api_network_specific_fields"):
                where = f"{name}[{n}].devices[{d}].{key}"
                details = device.get(key)
                if details is not None and not isinstance(details, dict):
                    raise QumuloError(f"{where} is not as network_info's status subset returns it: a dict is expected")
                items((details or {}).get("qumulo_ip_addresses"), f"{where}.qumulo_ip_addresses")
    return status


def _status_address(text):
    """An address as status writes it, which may carry a prefix length; None for an empty or unparsable one."""
    try:
        return ipaddress.ip_interface(text.strip()).ip
    except (AttributeError, ValueError):
        return None


def _lists(texts, wanted):
    return any(_status_address(text) == wanted for text in texts)


FRONTEND_USES = frozenset({"FRONTEND", "FRONTEND_AND_BACKEND"})


def _frontend_details(status):
    """The details of each frontend device of each node in a /v3/network/status answer.

    7.11.0 answers a device's details under network_details, with use_for; its OpenAPI document names them
    api_network_specific_fields, with type, which is read for a build that answers so (qumulo-findings item 37). The
    first of the two that says the device's use is read, since /v1/network/status gives link statistics under
    network_details.
    """
    for node in status:
        for device in node.get("devices") or []:
            for key in ("network_details", "api_network_specific_fields"):
                details = device.get(key) or {}
                use = details.get("use_for") or details.get("type")
                if use:
                    if use in FRONTEND_USES:
                        yield details
                    break


def _shown_as(status, wanted):
    """How status shows wanted on a frontend device: the assigned_by of the qumulo_ip_addresses entry that lists it as
    its node or floating address, or HOST for one of the device's host_routable_ip_addresses; None when it shows nowhere.
    """
    for details in _frontend_details(status):
        for entry in details.get("qumulo_ip_addresses") or []:
            if _lists([entry.get("address") or "", *(entry.get("floating_addresses") or [])], wanted):
                return entry.get("assigned_by") or ""
        if _lists(details.get("host_routable_ip_addresses") or [], wanted):
            return "HOST"
    return None


def _of_kind(document, kind):
    """The ids of a canonical document's frontend networks of type kind, off the backend bond."""
    backend = backend_networks(document)
    return [network["id"] for network in document["frontend_networks"] if network["type"] == kind and network["id"] not in backend]


def host_networks(document):
    """The ids of a canonical document's HOST frontend networks, off the backend bond: those the network status chooses
    among for an address no range holds."""
    return _of_kind(document, "HOST")


def _only(document, kind):
    """The id of a canonical document's one frontend network of type kind, off the backend bond; None for none or two."""
    found = _of_kind(document, kind)
    return found[0] if len(found) == 1 else None


def carrying(status, document, address):
    """The id of the network of a canonical document that carries address, by a /v3/network/status answer; or None.

    Status must show address on a frontend device. The entry's network_id is never read, since it is not the
    network's id in the document on hardware (qumulo-findings item 37), so the document names the network: the one
    whose node or floating ranges hold address; else, for an address a DHCP entry lists, the document's one DHCP network
    off the backend bond; else, for an address a HOST entry lists or one of the device's host_routable_ip_addresses, its
    one HOST network off the backend bond. With none or two networks of that type, status cannot tell which carries
    address. Whether that HOST network serves is carries_host_network's question.
    """
    shown = _shown_as(status, ipaddress.ip_address(address))
    if shown is None:
        return None
    held = holding(document, address)
    if held is not None:
        return held["id"]
    return _only(document, shown) if shown in ("DHCP", "HOST") else None


def carries_host_network(status):
    """Whether a frontend device of any node carries a HOST network in a /v3/network/status answer.

    It does when it lists a qumulo_ip_addresses entry assigned by HOST, as the VM edge's interface did once its HOST
    network applied. The host's addresses under host_routable_ip_addresses show no HOST network: a host-managed node
    lists them with no HOST network at all. The entry's network_id is not read (qumulo-findings item 37), so status
    cannot show which HOST network serves, nor one off its interface while another serves.
    """
    return any(entry.get("assigned_by") == "HOST" for details in _frontend_details(status) for entry in details.get("qumulo_ip_addresses") or [])


def _untold(status, document, address):
    """For an address status shows on a frontend device that no range holds: (its assignment, the document's two or
    more networks of that type), when status cannot tell which carries it; else None.
    """
    shown = _shown_as(status, ipaddress.ip_address(address))
    if shown not in ("DHCP", "HOST") or holding(document, address) is not None:
        return None
    found = _of_kind(document, shown)
    return (shown, found) if len(found) > 1 else None


def backend_networks(document):
    """The ids of the networks a wire or canonical document's backend bond lists."""
    interfaces = document.get("managed_interfaces") or {}
    return set((interfaces.get("backend_bond_config") or {}).get("networks") or [])


def _tenant_in(document, network_id):
    """The tenant id a canonical document gives a network, or None when it gives none or lacks the network."""
    return next((network["tenant_id"] for network in document["frontend_networks"] if network["id"] == network_id), None)


def named_document(document, name_of):
    """A canonical document whose networks carry tenant, the name name_of gives their tenant_id, in its place.

    A backend-bond network's tenant is null: the cluster puts one in the only tenant, but the network takes no tenant,
    so a document read back can be given to network_config again (spec 014, FR-013).
    """
    backend = backend_networks(document)
    networks = []
    for network in document["frontend_networks"]:
        named = {}
        for key, value in network.items():
            if key == "tenant_id":
                named["tenant"] = None if network["id"] in backend else name_of(value)
            else:
                named[key] = value
        networks.append(named)
    return {**document, "frontend_networks": networks}


def bindings(document, tenants, name_of):
    """Network id to tenant name in a canonical document; a network left to the server goes to the only one of tenants."""
    only = next(iter(tenants)) if len(tenants) == 1 else None
    return {network["id"]: only if network["tenant_id"] is None else name_of(network["tenant_id"]) for network in document["frontend_networks"]}


def named_network(network_id, names):
    """A network id with its name from names, an id to name map, when it has one: 2 (finance)."""
    return f"{network_id} ({names[network_id]})" if network_id in names else str(network_id)


def interface_tenants(document, name_of):
    """Each frontend interface of a canonical document, as a name, to its tenants' names and their networks on it."""
    tenant_of = {network["id"]: network["tenant_id"] for network in document["frontend_networks"]}
    interfaces = document["managed_interfaces"] or {}
    bond = interfaces.get("frontend_bond_config") or {}
    checks = [(f"the frontend bond {bond.get('interface_name', '')}".rstrip(), bond.get("networks") or [])]
    checks += [(f"VLAN {vlan['vlan_id']}", [vlan.get("network_id"), vlan.get("secondary_network_id")]) for vlan in interfaces.get("frontend_vlans") or []]
    out = {}
    for interface, network_ids in checks:
        held = {}
        for network_id in network_ids:
            tenant = name_of(tenant_of.get(network_id))
            if network_id is not None and tenant is not None:
                held.setdefault(tenant, []).append(network_id)
        out[interface] = held
    return out


def check_interfaces(before, after, name_of, warnings):
    """Spec 014, FR-013: refuse a canonical document, after, that gives two tenants networks on one interface or VLAN.

    A conflict that before already holds, with the same tenants and networks, adds a warning to warnings instead.
    """
    names = {network["id"]: network["name"] for network in after["frontend_networks"]}
    held_after, held_before = interface_tenants(after, name_of), interface_tenants(before, name_of)
    for interface, held in held_after.items():
        if len(held) <= 1:
            continue
        each = continuity.listed(f"{named_network(ids[0], names)} in tenant '{tenant}'" for tenant, ids in sorted(held.items()))
        if held == held_before.get(interface):
            # Another writer put them there; a task that leaves that interface alone may still write.
            warnings.append(f"{interface} already carries {each}, but the networks of one interface or VLAN belong to one tenant")
            continue
        raise QumuloError(
            f"{interface} carries {each}, but the networks of one interface or VLAN belong to one tenant. Put each tenant's "
            "networks on an interface or VLAN of their own"
        )


def _gateway_networks(document):
    """IP version to the ids of the networks of a canonical document that carry a default gateway, in id order."""
    out = {}
    for item in document["frontend_networks"]:
        if item["type"] == "STATIC" and item["default_gateway"]:  # only a STATIC network has a gateway
            out.setdefault(6 if ":" in item["default_gateway"] else 4, []).append(item["id"])
    return out


def gateway_refusals(before, after, warnings):
    """(message, network ids) for each IP version of which two or more STATIC networks of a canonical document, after, carry a default gateway.

    The cluster takes one IPv4 and one IPv6 default gateway, and refuses a second on chassis nodes (qumulo-findings
    item 35). A client cannot tell a chassis cluster from a VM or cloud one, so the rule holds for every cluster;
    networking the host manages has no STATIC network. When before already gives each of those networks a gateway of
    that version, the cluster took them, so a warning goes to warnings instead: a task that does not own networks could
    not remove one.
    """
    names = {network["id"]: network["name"] for network in after["frontend_networks"]}
    held = _gateway_networks(before)
    refusals = []
    for version, ids in sorted(_gateway_networks(after).items()):
        if len(ids) < 2:
            continue
        each = continuity.listed(named_network(network_id, names) for network_id in ids)
        if set(ids) <= set(held.get(version, ())):
            warnings.append(
                f"Networks {each} each carry an IPv{version} default gateway, which a chassis cluster refuses; the cluster already "
                'holds them, so they are kept. To leave the gateway on one network, set default_gateway: "" on the others.'
            )
            continue
        message = (
            f"Networks {each} each carry an IPv{version} default gateway, but a cluster on chassis nodes takes one IPv{version} "
            "default gateway, and the module refuses a second on every cluster. Keep the gateway on one network and set "
            'default_gateway: "" on the others; a new network left without default_gateway has none.'
        )
        refusals.append((message, ids))
    return refusals


def _new_hosts(cluster, after):
    """The ids of the HOST networks of a canonical document, after, that cluster, the document on the cluster before
    after is written, does not hold as HOST networks: none is on a device until the host puts it there, so its floating
    range carries no address yet (P18)."""
    held = {network["id"] for network in cluster["frontend_networks"] if network["type"] == "HOST"}
    return {network["id"] for network in after["frontend_networks"] if network["type"] == "HOST" and network["id"] not in held}


def keeping(after, address, cluster):
    """The network of a canonical document, after, whose ranges hold address and that can carry it once after is
    written over cluster: any but a HOST network that after adds; else None."""
    network = holding(after, address)
    return None if network is None or network["id"] in _new_hosts(cluster, after) else network


def dropped(addresses, before, after, cluster=None):
    """The addresses, each an IP address's text, that the ranges of a canonical document, before, hold and that after
    does not keep: a client that connects to one is cut off once after is written. cluster is the document on the
    cluster before the write, which tells the HOST networks after adds; before when None."""
    cluster = before if cluster is None else cluster
    return [address for address in addresses if holding(before, address) is not None and keeping(after, address, cluster) is None]


def _gone(before, after, network_id):
    """Whether a canonical document, after, removes network network_id of before or changes its type."""
    kept = next((network for network in after["frontend_networks"] if network["id"] == network_id), None)
    was = next(network for network in before["frontend_networks"] if network["id"] == network_id)
    return kept is None or kept["type"] != was["type"]


def _status_placed(address, before, after):
    """Whether only the network status can tell if a canonical document, after, written over before, keeps address: no
    range of before holds it, and after keeps it in none, whichever network carried it."""
    return holding(before, address) is None and keeping(after, address, before) is None


def status_cut(status, before, after, addresses):
    """(cut, untold) for addresses no range of a canonical document, before, holds and after keeps in none (keeping), by
    status, a /v3/network/status answer: cut maps each address status places on a network of before to that network's
    id, where after removes the network or changes its type (_gone); untold lists (address, its assignment, the networks status cannot tell apart,
    those of them after removes or retypes) where status cannot tell which network carries it. Both are empty for an
    Unavailable or a NotRead status."""
    cut, untold = {}, []
    if not isinstance(status, list):
        return cut, untold
    for address in addresses:
        if not _status_placed(address, before, after):
            continue
        network_id = carrying(status, before, address)
        if network_id is not None:
            if _gone(before, after, network_id):
                cut[address] = network_id
            continue
        unsure = _untold(status, before, address)
        gone = [] if unsure is None else [i for i in unsure[1] if _gone(before, after, i)]
        if gone:
            untold.append((address, unsure[0], unsure[1], gone))
    return cut, untold


def _fresh(addresses, after, cluster):
    """Each of addresses that a canonical document, after, holds only in a HOST network it adds to cluster, the document
    on the cluster before the write, to that network's id."""
    new = _new_hosts(cluster, after)
    held = {address: holding(after, address) for address in addresses}
    return {address: network["id"] for address, network in held.items() if network is not None and network["id"] in new}


def _shown(host, addresses):
    """host for a refusal: alone where it is the one address given, as an IP address in any form; else with addresses."""
    literal = literal_address(host)
    return host if literal is not None and addresses == [literal] else f"{host} ({', '.join(addresses)})"


def _names(document):
    return {network["id"]: network["name"] for network in document["frontend_networks"]}


def _networks(ids, names):
    return ("networks " if len(ids) > 1 else "network ") + continuity.listed(named_network(i, names) for i in ids)


def _changes(ids, before, after):
    """(what after does to the networks ids of before, the remedy that undoes it): remove network 1 (Default) and keep
    network 1 (Default) in that document, or change network 2 (lab) from DHCP to STATIC and keep network 2 (lab) a DHCP
    network in that document."""
    names, was = _names(before), {network["id"]: network["type"] for network in before["frontend_networks"]}
    now = {network["id"]: network["type"] for network in after["frontend_networks"]}
    removed = [i for i in ids if i not in now]
    changes, keeps = [], []
    if removed:
        changes.append(f"remove {_networks(removed, names)}")
        keeps.append(f"keep {_networks(removed, names)} in that document")
    for i in (i for i in ids if i in now):
        changes.append(f"change network {named_network(i, names)} from {was[i]} to {now[i]}")
        keeps.append(f"keep network {named_network(i, names)} a {was[i]} network in that document")
    return " and ".join(changes), ", or ".join(keeps)


class _Words(NamedTuple):
    """How a refusal names the options and the write: in the cluster_baseline role's step 2, or in network_config."""

    after: str  # the option of the address the play moves to
    host: str  # the option of the address the play is on
    keeps: str  # what keeps an address, as in "leave it unset where step 3 keeps qumulo_api_host"
    flag: str  # how to turn allow_management_disruption on
    allow: str  # the flag and the move together, before "<after> to <address>"


ROLE_WORDS = _Words(
    "qumulo_api_host_after",
    "qumulo_api_host",
    "step 3 keeps",
    "-e qumulo_allow_management_disruption=true on a run limited to this cluster",
    "pass -e qumulo_allow_management_disruption=true on a run limited to this cluster and set",
)
TASK_WORDS = _Words("api_host_after", "api_host", "the document keeps", "allow_management_disruption: true", "set allow_management_disruption: true and set")


def _ways(words, first, unset, keep):
    """The remedies, lower case, joined with "or": set the option to first, leave it unset, keep; each given or not."""
    ways = [f"set {words.after} to {first}"] if first else []
    if unset:
        ways.append(f"leave {'it' if ways else words.after} unset where {words.keeps} {words.host}")
    if keep:
        ways.append(keep)
    return ", or ".join(ways)


def _sentence(text):
    return text[:1].upper() + text[1:] + "."


def _first_remedy(before, after):
    """The address a refusal asks the play to move to: one after keeps, on a network the cluster already has where after
    adds a HOST network, which carries no address yet; None where after keeps no network the cluster has."""
    new = _new_hosts(before, after)
    if all(network["id"] in new for network in after["frontend_networks"]):
        return None
    return "an address that document keeps on a network the cluster already has" if new else "an address that document keeps"


def _host_kept(api_host, before, after, status):
    """Whether after keeps every address of api_host, by before's ranges and by status: only then does leaving the
    after option unset keep the play's connection."""
    addresses = continuity.api_host_addresses(api_host)
    return not dropped(addresses, before, after) and not status_cut(status, before, after, addresses)[0]


def _warn_untold(untold, host, when, before, after, words, warn):
    """warn, where given, of each address of host whose network status cannot tell among networks after removes or
    retypes: the run passes, since a refusal would stop runs that keep their connection (the maintainer's ruling on
    #640: what the run cannot tell passes with a warning)."""
    names = _names(before)
    for address, kind, ids, gone in untold if warn else ():
        _change, keep = _changes(gone, before, after)
        shown = host if literal_address(host) == address else f"{host} ({address})"
        document, keeper = ("step 3's network document", "step 3") if words is ROLE_WORDS else ("the new network document", "the document")
        warn(
            f"The network status shows {shown}, the address this play connects to{when}, as assigned by {kind}, but cannot "
            f"tell which of {kind} {_networks(ids, names)} carries it, and {document} would {_change}. The run goes on; if "
            f"{address} is on {_networks(gone, names)}, the write cuts this play off from the cluster. To be sure, {keep}, or "
            f"set {words.after} to an address in the ranges of a network {keeper} keeps."
        )


def _removes_host(ids, before):
    """Whether one of the networks ids of before is HOST: the status places an address no range holds on a HOST network
    only where it is the document's one HOST network (carrying), so once it goes every HOST network left is new, on no
    device yet, and keeping the network is the one remedy."""
    return any(network["type"] == "HOST" for network in before["frontend_networks"] if network["id"] in ids)


def _cut(host, addresses, before, after, status, words, when="", unset=False, flagged=False):
    """(the change, the refusal, the remedy that undoes the change) where status places addresses of host, which no range of before holds, on a network
    after removes or retypes, as the play's address; None where it places none there. when says when the play connects
    to it, unset whether leaving the after option unset keeps the play's connection, and flagged that the move to another
    address needs the flag too."""
    cut = status_cut(status, before, after, addresses)[0]
    if not cut:
        return None
    ids = sorted(set(cut.values()))
    changes, keep = _changes(ids, before, after)
    shown = _shown(host, [address for address in addresses if address in cut])
    host_network = _removes_host(ids, before)
    ways = _ways(words, None if host_network else _first_remedy(before, after), unset and not host_network, keep)
    if flagged and ways.startswith("set "):
        ways = words.allow + ways[len("set") :]
    if words is ROLE_WORDS:
        change = f"Step 3's network document would {changes}, on which the network status shows {shown}, the address this play connects to{when}"
        return change, f"{change}, which would cut this play off from the cluster at step 3. {_sentence(ways)}", keep
    change = f"the new network document would {changes}, on which the network status shows {shown}, the address this task connects to{when}"
    return change, f"{change}, which would cut this play off from the cluster; {ways}", keep


def check_api_host_kept(params, before, after, in_role=False, status=None, warn=None, after_refused=False):
    """Refuse a canonical document, after, that drops an address of params' api_host from before's ranges, or removes or
    retypes the network status, a /v3/network/status answer, places it on.

    params holds api_host, allow_management_disruption and api_host_after, as network_config's options name them. For
    an IP address the flag with api_host_after lets the document through. A name is resolved on the controller, where
    the client resolves it too; any of its addresses dropped is refused, as dropped_after refuses for api_host_after,
    and only while api_host_after is unset, since the write then moves the play there. in_role words the refusal for
    the cluster_baseline role's step 2, which judges step 3's document, with the inventory's variables. warn, where
    given, takes the warning for an address status cannot place among networks after removes. after_refused says that
    step 2 refuses api_host_after itself too, so that the flag alone would not let the run through.
    """
    host = params["api_host"]
    words = ROLE_WORDS if in_role else TASK_WORDS
    address = literal_address(host)
    if address is None:
        _check_name_kept(params, before, after, words, status, warn)
        return
    _warn_untold(status_cut(status, before, after, [address])[1], host, "", before, after, words, warn)
    allowed, after_set = params.get("allow_management_disruption"), bool(params.get("api_host_after"))
    if dropped([address], before, after):
        cut, keep = None, f"keep {host} in that document"
        if in_role:
            change = f"Step 3's network document would drop {host}, the address this play connects to"
        else:
            change = f"the new network document would drop {host}, the address this task connects to"
    else:
        cut = _cut(host, [address], before, after, status, words, flagged=not allowed)
        if cut is None:
            return
        change, _message, keep = cut
    if allowed and after_set:
        return
    if after_set and not after_refused:  # issue #640: only the flag is missing
        if in_role:
            raise QumuloError(f"{change}. With {words.after} set, that needs only {words.flag}; pass it, or {keep}.")
        raise QumuloError(f"{change}; with api_host_after set, that needs only {words.flag}; set it, or {keep}")
    if cut is not None:
        raise QumuloError(cut[1])
    later = "the address the play connects to after step 3" if in_role else "the address later tasks connect to"
    if in_role:
        if not allowed:
            raise QumuloError(f"{change}, which would cut this play off from the cluster. Pass {words.flag}, and set qumulo_api_host_after to {later}.")
        raise QumuloError(f"{change}. Set qumulo_api_host_after to {later}.")
    require_continuity(params, change, f"set api_host_after to {later}")
    raise QumuloError(f"{change}; set api_host_after to {later}")


def _check_name_kept(params, before, after, words, status=None, warn=None):
    """check_api_host_kept for api_host a name. An address no range of before holds, behind NAT or a load balancer, is
    not judged, unless status places it on a network after removes or retypes.

    Where a range of after holds another of the name's addresses, the client, which tries each address in turn, may get
    through after a wait on the dropped one, so the refusal says the play may stall there rather than that it is cut
    off. An address no range of after holds is not one after keeps, so it is neither named nor offered.
    """
    if params.get("api_host_after"):
        return
    host = params["api_host"]
    addresses = continuity.api_host_addresses(host)
    _warn_untold(status_cut(status, before, after, addresses)[1], host, "", before, after, words, warn)
    lost = dropped(addresses, before, after)
    cut = _cut(host, addresses, before, after, status, words)
    cut = cut and cut[1]
    if not lost:
        if cut:
            raise QumuloError(cut)
        return
    shown = f"{host} ({', '.join(lost)})"
    kept = [address for address in addresses if address not in lost and keeping(after, address, before) is not None]
    if kept and not cut:
        raise QumuloError(_partly_dropped(host, lost, kept, words is ROLE_WORDS))
    ways = _ways(words, _first_remedy(before, after), False, f"keep {shown} in that document")
    if words is ROLE_WORDS:
        message = (
            f"Step 3's network document would drop {shown}, the address this play connects to, which would cut this play off "
            f"from the cluster at step 3. {_sentence(ways)}"
        )
    else:
        message = f"the new network document would drop {shown}, the address this task connects to, which would cut this play off from the cluster; {ways}"
    raise QumuloError(f"{message} {cut}" if cut else message)


def _partly_dropped(host, lost, kept, in_role):
    """_check_name_kept's refusal of a document that drops lost, some of the addresses of host, a name, and keeps the rest."""
    lost, either = ", ".join(lost), kept[0] if len(kept) == 1 else f"one of {', '.join(kept)}"
    if in_role:
        return (
            f"Step 3's network document would drop {host} ({lost}) and keep {', '.join(kept)}; the play, which stays on "
            f"{host}, may try {lost} first on every request from step 3 on and wait out request_timeout there, or reach "
            f"whatever answers on it. Set qumulo_api_host_after to {either}, or keep {host} ({lost}) in that document."
        )
    return (
        f"the new network document would drop {host} ({lost}) and keep {', '.join(kept)}; this task, which stays on {host}, "
        f"may try {lost} first on every request after the write and wait out request_timeout there, or reach whatever "
        f"answers on it; set api_host_after to {either}, or keep {host} ({lost}) in that document"
    )


def dropped_after(
    api_host_after, addresses, same, before, after, api_host_literal, allowed, in_role=False, status=None, api_host=None, held=None, kept=None, warn=None
):
    """The refusal of a canonical document, after, where it drops an address of api_host_after that before's ranges
    hold, removes or retypes the network status places one on, or holds one only in a HOST network it adds; or where
    api_host_after resolves to no address. network_config moves the play to api_host_after when it writes after, and
    reads its write back there, flag or not. None where it keeps them.

    held is the canonical document whose ranges the drop is judged against, before when None: a rebuild's preflight
    gives the old edge's, since the newly formed edge's before holds none of its ranges. kept words the address the
    role's refusal tells the play to move to, for an address that is not api_host's own, where "an address that document
    keeps" would name one the play cannot reach; the role gives neither.

    addresses are api_host_after's, and same says that they are api_host's own. api_host_literal says that api_host is
    an IP address, whose drop needs the flag beside api_host_after, as a name's does not (check_api_host_kept), and
    allowed that the flag is on, so the refusal asks for it only where it is off. in_role words the refusal for the
    cluster_baseline role's step 2, which judges step 3's document, with the inventory's variables. status is the
    /v3/network/status answer, which places an address no range of before holds; an Unavailable or a NotRead places
    none. api_host is the play's address before the write: the refusal offers to leave api_host_after unset only where
    after keeps all of its addresses. warn, where given, takes the warning for an address status cannot place among
    networks after removes.

    Each refusal offers only remedies that keep the play's connection (review of #640).
    """
    words = ROLE_WORDS if in_role else TASK_WORDS
    if not addresses:
        return _unresolved(api_host_after, words, api_host is None or _host_kept(api_host, before, after, status))
    if in_role:
        when = " before step 3 and from step 3 on" if same else " from step 3 on"
    else:
        when = " before and after the write" if same else " after the write"
    _warn_untold(status_cut(status, before, after, addresses)[1], api_host_after, when, before, after, words, warn)
    judged = before if held is None else held
    unset = not same and (api_host is None or _host_kept(api_host, before, after, status))
    # Where after drops or removes the network of an IP address in api_host, leaving it needs the flag too.
    flagged = not same and not unset and api_host_literal and not allowed
    removed = _cut(api_host_after, addresses, before, after, status, words, when, unset, flagged)
    removed = removed and removed[1]
    first = kept or _first_remedy(before, after)
    # An address after holds only in a HOST network it adds gets the refusal that says so, held before or not.
    fresh = {} if same else _fresh(addresses, after, before)
    lost = [address for address in dropped(addresses, judged, after, before) if address not in fresh]
    messages = [_on_new_host(api_host_after, fresh, after, words, first, unset, flagged)] if fresh else []
    if lost:
        messages.append(_dropped_message(api_host_after, lost, same, words, when, first, unset, api_host_literal and not allowed if same else flagged))
    # Where the name has an address the status places on a network after removes too, keeping the dropped one is not enough.
    messages += [removed] if removed else []
    return " ".join(messages) or None


def _dropped_message(api_host_after, lost, same, words, when, first, unset, flagged):
    """dropped_after's refusal of the addresses of api_host_after, lost, that after drops from the ranges; flagged says
    that a move to another address needs the flag too, since after drops api_host, an IP address, with the flag off."""
    shown = _shown(api_host_after, lost)
    if same:
        ways = f"set {words.after} to {first}, or keep {shown} in that document" if first else f"keep {shown} in that document"
    else:
        ways = _ways(words, first, unset, None if first or unset else f"keep {shown} in that document")
    if flagged and ways.startswith("set "):
        ways = words.allow + ways[len("set") :]
    if words is ROLE_WORDS:
        return (
            f"Step 3's network document would drop {shown}, the address this play connects to{when}, which would cut this "
            f"play off from the cluster at step 3. {_sentence(ways)}"
        )
    return f"the new network document would drop {shown}, the address this task connects to{when}, which would cut this play off from the cluster; {ways}"


def _unresolved(api_host_after, words, unset):
    """dropped_after's refusal of an api_host_after that resolves to no address on the controller, where the client
    resolves it too: the write would go out, and its read-back fail at the new address."""
    ways = _ways(words, "a name that resolves or to an IP address", unset, None)
    if words is ROLE_WORDS:
        return (
            f"From step 3 on this play connects to qumulo_api_host_after, {api_host_after}, which resolves to no address on the "
            f"controller, so the play could not reach the cluster once step 3 has written its document. {_sentence(ways)}"
        )
    return (
        f"api_host_after {api_host_after} resolves to no address on the controller, so this task could not reach the cluster "
        f"once it has written the new document; {ways}"
    )


def _on_new_host(api_host_after, fresh, after, words, first, unset, flagged):
    """dropped_after's refusal where after holds addresses of api_host_after, fresh, only in HOST networks it adds."""
    names = _names(after)
    ids = sorted(set(fresh.values()))
    shown = _shown(api_host_after, sorted(fresh))
    ways = _ways(words, first, unset, None) or f"keep {words.after} on a network the cluster already has"
    if flagged and ways.startswith("set "):
        ways = words.allow + ways[len("set") :]
    on = f"HOST {_networks(ids, names)}, which {'is' if len(ids) == 1 else 'are'} not on the cluster yet and so cannot carry this play's connection"
    if words is ROLE_WORDS:
        return f"From step 3 on this play connects to qumulo_api_host_after, {api_host_after}, but {shown} is on {on}. {_sentence(ways)}"
    return f"api_host_after {api_host_after} is the address this task connects to after the write, but {shown} is on {on}; {ways}"


class NetworkConfig:
    """network_config: one read of the whole document, and one PUT only when it differs (QUIRK-002)."""

    RETURN_KEY = "network_config"

    def __init__(self, module, client):
        self.module, self.client, self.params = module, client, module.params
        self.owned = self._owned_parts()
        if self.params.get("managed_interfaces") is not None and "interfaces" not in self.owned:
            raise QumuloError("managed_interfaces is in interfaces, which this task does not own; add it to owned_parts")
        self.wanted = wanted_networks(self.params.get("frontend_networks"), self.owned)
        self.notes = []
        self.tenants = None  # the tenant list, read only when the task will write or names a tenant

    def _owned_parts(self):
        terraform = self.params["managed_by"] == "terraform_provider"
        given = self.params.get("owned_parts")
        owned = set(given) if given is not None else set(PARTS) - ({"floating_ips"} if terraform else set())
        if terraform and "floating_ips" in owned and not self.params["take_over_from_terraform"]:
            raise QumuloError(
                "floating_ips belong to the Terraform provider on this cluster, which applies its own on every run; "
                "set take_over_from_terraform: true to manage them here anyway"
            )
        return owned

    def desired(self, live):
        """The wire document the task asks for, built over the live one so that parts it does not own are kept."""
        return planned_document(live, self.wanted, self.params.get("managed_interfaces"), self.owned)

    def run(self):
        response = self.client.get(NETWORK)
        if self.wanted is not None and any(entry.get("tenant") is not None for entry in self.wanted):
            self._resolve_tenants(response.data)
        before = canonical_document(response.data)
        document = self.desired(response.data)
        after = canonical_document(document)
        changed = not same_document(after, before)
        result = {}
        shown_before = before  # the diff's before; _write gives the latest read, which its PUT was built on
        if not changed:
            after = before
        else:
            refusals = gateway_refusals(before, after, self.client.warnings)
            if refusals:
                raise QumuloError(" ".join(message for message, _ids in refusals))
            self._read_tenants()
            tenants = self._tenants_after()
            rebound = self._check_tenancy(before, after, document, tenants)
            self._check_continuity(before, after, tenants)
            routes = f"this network change binds {rebound}, which removes the static routes of every node (G-TENANT-ROUTES)"
            if self.module.check_mode:
                self._validate(document)
            else:
                try:
                    changed, shown_before, after = self._write(response, result)
                except QumuloError as e:
                    if rebound and e.details.get("changed"):  # the PUT went out, though its read-back did not confirm it
                        self.client.warnings.append(routes)
                    raise
            # After the write, so a refused one warns of nothing, and one a re-read found already made sends nothing.
            if rebound and changed:
                self.client.warnings.append(routes)
        result["changed"] = changed
        result[self.RETURN_KEY] = self._named(after)
        if self.notes:
            result["notes"] = self.notes
        if self.module._diff:
            result["diff"] = {"before": self._named(shown_before), "after": result[self.RETURN_KEY]}
        return result

    def _read_tenants(self):
        if self.tenants is None:
            from ansible_collections.qumulo.cluster.plugins.module_utils import tenancy  # it imports this module

            self.tenants = tenancy.tenant_ids(self.client)
        return self.tenants

    def _resolve_tenants(self, live):
        """Each entry's tenant, by name, as the id the document carries; none on a network of the backend bond."""
        from ansible_collections.qumulo.cluster.plugins.module_utils import tenancy  # it imports this module

        self._read_tenants()
        backend = backend_networks(desired_document(live, self.wanted, self.params.get("managed_interfaces"), self.owned))
        for index, entry in enumerate(self.wanted):
            name = entry.get("tenant")
            if entry["id"] in backend:
                if name is not None:
                    raise QumuloError(
                        f"frontend_networks[{index}]: network {entry['id']} is on the backend bond, and a backend network takes no tenant: "
                        "with two tenants a tenant network without a frontend interface aborts every node "
                        "(G-TENANT-BACKEND). Leave tenant out"
                    )
                entry["tenant_id"] = None
                continue
            if name is not None:
                resolved = tenancy.resolve(self.client, name, self.module.check_mode)
                note = tenancy.pending_note(name)
                if isinstance(resolved, Pending) and note not in self.notes:
                    self.notes.append(note)
                entry["tenant_id"] = resolved

    def _tenant_name(self, tenant_id):
        if isinstance(tenant_id, Pending):
            return str(tenant_id)
        return None if tenant_id is None or self.tenants is None else self.tenants.by_id.get(tenant_id)

    def _named(self, document):
        """A canonical document with each network's tenant by name: null where the run read no tenant list."""
        return named_document(document, self._tenant_name)

    def _tenants_after(self):
        """The tenants' switches by name as they will be immediately after the write: the role's plan in check mode."""
        from ansible_collections.qumulo.cluster.plugins.module_utils import tenancy  # it imports this module

        planned = self.params.get("planned_tenants")
        if self.module.check_mode and planned is not None:
            needs = continuity.rest_switches(self.params.get("cluster_port"), self.params["api_port"])
            return {name: dict.fromkeys(needs, boolean(enabled)) for name, enabled in planned.items()}
        return {entry["name"]: entry for entry in tenancy.tenant_entries(self.client)}

    def _check_tenancy(self, before, after, document, tenants):
        """Spec 014's refusals on the document the task would write: FR-012's untenanted network and FR-013's interfaces.

        tenants are the tenants after the write, so with the role's plan a run creating the second tenant counts two.
        It returns the bindings the write changes, as text for the static routes warning, or "" for none.
        """
        backend = backend_networks(document)
        names = {network["id"]: network["name"] for network in after["frontend_networks"]}
        existing = {network["id"] for network in before["frontend_networks"]}
        if len(tenants) > 1:
            for network in after["frontend_networks"]:
                if network["id"] not in existing and network["tenant_id"] is None and network["id"] not in backend:
                    raise QumuloError(
                        f"network {network['id']} ({network['name']}) is new and names no tenant, and with more than one "
                        "tenant the cluster would hold it in no tenant, so it would serve no client. Give it a tenant"
                    )
        check_interfaces(before, after, self._tenant_name, self.client.warnings)
        rebound = [
            f"network {named_network(n['id'], names)} to tenant '{self._tenant_name(n['tenant_id'])}'"
            for n in after["frontend_networks"]
            if n["tenant_id"] is not None and n["tenant_id"] != _tenant_in(before, n["id"])
        ]
        return continuity.listed(rebound) if rebound else ""

    def _check_continuity(self, before, after, tenants):
        if not self.params["allow_management_disruption"]:
            self._judge(before, after, dict(tenants))
        host, moved_to = self.params["api_host"], self.params.get("api_host_after")
        addresses = continuity.api_host_addresses(moved_to) if moved_to else []
        # The refusal of an api_host_after that resolves to no address needs no status: it is not read for it.
        status = self._status_for_addresses(before, after) if addresses or not moved_to else None
        # Given step 2's status, the role's step 2 has given the cannot-tell warning.
        warn = None if self.params.get("network_status") is not None else self.client.warnings.append
        same = bool(moved_to) and continuity.same_addresses(host, moved_to)
        if moved_to:  # the write moves the connection there
            literal = literal_address(host) is not None
            allowed = self.params["allow_management_disruption"]
            message = dropped_after(moved_to, addresses, same, before, after, literal, allowed, status=status, api_host=host, warn=warn)
            if message:  # for the same address it is check_api_host_kept's refusal too
                raise QumuloError(message)
        check_api_host_kept(self.params, before, after, status=status, warn=None if same else warn)

    def _status_for_addresses(self, before, after):
        """The network status that places the play's addresses for the drop checks: the one the role's step 2 read, when
        given; else one read here where the write moves the play to api_host_after and an address of either is in no
        range of before and kept in no range of after, which only the status can judge; else the one the continuity rule
        read, if it did."""
        if self.params.get("network_status") is not None:
            return checked_status(self.params["network_status"], "network_status")
        if self.params.get("network_status_unavailable") is not None:
            return Unavailable(self.params["network_status_unavailable"])
        host, moved_to = self.params["api_host"], self.params.get("api_host_after")
        if continuity.moves(host, moved_to):
            addresses = continuity.api_host_addresses(moved_to) + continuity.api_host_addresses(host)
            if any(_status_placed(address, before, after) for address in addresses):
                return read_status(self.client)
        return self.client.memo.get("network_status")

    def _judge(self, before, after, tenants):
        """Spec 014's continuity rule on this task's own document: its PUT is a judged write."""
        from ansible_collections.qumulo.cluster.plugins.module_utils import tenancy  # it imports this module

        cluster_port, api_port = self.params.get("cluster_port"), self.params["api_port"]
        bound = bindings(after, tenants, self._tenant_name)
        live = {entry["name"]: entry for entry in tenancy.tenant_entries(self.client)}
        for name in sorted({name for name in bound.values() if name is not None and name not in tenants}):
            if name in live:
                # A cluster tenant the role's plan leaves out, as one renamed earlier in the run: judged as it is now.
                tenants[name] = live[name]
                continue
            # A tenant an earlier task creates, whose services only the role's planned_tenants can tell; run alone,
            # the check takes them as it predicts the write, and the run judges them.
            tenants[name] = dict.fromkeys(continuity.rest_switches(cluster_port, api_port), True)
            created = tenancy.pending_note(name)
            judged = f"{created}, and the check does not judge its REST switches; the run does"
            self.notes = [judged if note == created else note for note in self.notes]
            if judged not in self.notes:
                self.notes.append(judged)
        declared = self.params.get("management_network")
        declared = None if declared is None else set(declared)
        _management, message = continuity.verdict(
            write="this network change",
            in_role=False,
            api_host=self.params["api_host"],
            declared=declared,
            tenants=tenants,
            bindings=bound,
            cluster_port=cluster_port,
            api_port=api_port,
            documents=lambda: (before, after),
            addresses=lambda: continuity.api_host_addresses(self.params["api_host"]),
            status=continuity.status_on_demand(declared, lambda: read_status(self.client), "network_config"),
        )
        if message:
            raise QumuloError(message)

    def _validate(self, document):
        if not self.params["validate"]:
            return
        try:
            self.client.put(NETWORK_VALIDATE, body=sendable(document))
        except QumuloApiError as e:
            raise QumuloError(f"the cluster refuses this network document: {e}", **e.details) from None

    def _write(self, response, result):
        """(changed, the document before, the document after); a 412 re-read that already holds the wanted document writes nothing.

        The document before is the latest read, which after a 412 is the re-read: another client's change to a part the
        task leaves alone stands, so the diff must not show it as the task's.
        """
        last = {}

        def build(data):
            document = self.desired(data)
            last["want"], last["have"] = canonical_document(document), canonical_document(data)
            return None if same_document(last["want"], last["have"]) else sendable(document)

        try:
            written = self.client.read_modify_write(NETWORK, build, method="PUT", first=response)
        except QumuloMaybeApplied as lost:
            self.notes.append("write reconciled after a lost connection")
            self._move_connection(result)
            return True, last["have"], self._settle(last["want"], lost)
        self._move_connection(result)
        if written is None:
            return False, last["have"], last["have"]
        return True, last["have"], self._settle(last["want"])

    def _move_connection(self, result):
        after = self.params.get("api_host_after")
        if after:
            self.client.move_to(after, "api_host_after")
            result["api_host"] = after

    def _settle(self, want, lost=None):
        with reading_back(lost) if lost else after_writes(["written the network document"]):
            observed = canonical_document(self.client.get(NETWORK).data)
        if not same_document(want, observed):
            if lost:
                raise QumuloError(f"{lost}; reading back did not confirm it", changed=True, maybe_applied=True, expected=want, observed=observed)
            raise QumuloError("the network document did not converge", changed=True, expected=want, observed=observed)
        return observed


# Every release reads the settings through this route. The PATCH goes through it, with If-Match, from Qumulo Core 7.11.2,
# the release of IF_MATCH_GATE, whose GET returns the ETag the PATCH checks.
AUTHORITATIVE_DNS = Route("/v1/authoritative-dns/settings", ("GET", "PATCH"))
# The route the PATCH goes through before IF_MATCH_GATE's release, without If-Match; 7.10.0.3 would take the GET's ETag
# too.
AUTHORITATIVE_DNS_WITHOUT_ETAG = Route(
    "/v1/authoritative-dns/settings",
    ("GET", "PATCH"),
    etag="omit",
    why=(
        "on Qumulo Core 7.10.3 to 7.11.1, once the settings were written, the GET ETag never matches what PATCH checks, so an If-Match "
        "from it fails 412 (QUIRK-024)"
    ),
)
IF_MATCH_GATE = "authoritative_dns.if_match"
FQDN_AREA = "dns.fqdn"  # the part of the dns area the Terraform provider can own: the name, and whether the server answers
FQDN_OPTIONS = ("enabled", "fqdn")
MAX_RECORD_TTL = 3600
TTL_GATE = "authoritative_dns.record_ttl_seconds"
DNS_LABEL = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,61}[A-Za-z0-9])?")  # with fullmatch, so a trailing newline fails
# The longest fqdn, counted with its final dot. The server answers for ns<network id>.<fqdn>, up to ns4294967295., and a
# DNS name holds 255 bytes: its text with the final dot, and one byte more. Qumulo Core 7.11.2 refuses a longer fqdn,
# and an earlier release stores one up to 255 characters with its final dot. The labels are ASCII, so characters are
# bytes.
LONGEST_NAME_SERVER = "ns4294967295."
MAX_NAME = 255 - 1 - len(LONGEST_NAME_SERVER)


def _mapped_range(text):
    """Whether text is a range or block whose first address is IPv4-mapped, a form whose stored shape is not recorded."""
    first = re.split(r"[-/]", text.strip(), maxsplit=1)
    if len(first) < 2:
        return False
    try:
        return getattr(ipaddress.ip_address(first[0]), "ipv4_mapped", None) is not None
    except ValueError:
        return False


def canonical_host_restrictions(ranges):
    """Client ranges merged and sorted, written first-last, so that two lists the cluster stores alike compare equal."""
    return canonical_ranges([_unmapped(text) for text in ranges])


def fully_qualified(name):
    """name with the final dot the cluster stores; the empty name of a cluster that has never had one stays empty."""
    return name if not name or name.endswith(".") else name + "."


class AuthoritativeDns(Settings):
    RETURN_KEY = "authoritative_dns"
    ROUTE = AUTHORITATIVE_DNS
    FIELDS: ClassVar[dict[str, Field]] = {
        "enabled": Field("enabled"),
        "fqdn": Field("fqdn"),
        "host_restrictions": Field("host_restrictions", read=canonical_host_restrictions),
        "record_ttl_seconds": Field("record_ttl_seconds"),
    }

    def __init__(self, module, client):
        super().__init__(module, client)
        # Every check runs before any request, so that a refusal names the option rather than the server's error.
        self._check_ownership()
        self.fqdn = self._fqdn(self.params.get("fqdn"))
        self.host_restrictions = self._host_restrictions(self.params.get("host_restrictions"))
        ttl = self.params.get("record_ttl_seconds")
        if ttl is not None and not 0 <= ttl <= MAX_RECORD_TTL:
            raise QumuloError(f"record_ttl_seconds: {ttl} is not between 0 and {MAX_RECORD_TTL}")

    @classmethod
    def options(cls, data):
        """The settings in the module's shape; record_ttl_seconds is null on a release whose settings have none, such as 7.10.0.3."""
        return {**super().options(data), "record_ttl_seconds": data.get("record_ttl_seconds")}

    def fetch(self):
        # 0 is the API's default, which a capture of 7.10.3 or later holds where the TTL was never set. desired() keeps it
        # off the wire on a release without the setting, so such a capture replays onto 7.10.0.3 with no write and no refusal.
        if self.params.get("record_ttl_seconds"):
            require(self.client, TTL_GATE, "record_ttl_seconds")
        return super().fetch()

    def write_route(self):
        return AUTHORITATIVE_DNS if supports(self.client, IF_MATCH_GATE) else AUTHORITATIVE_DNS_WITHOUT_ETAG

    def _check_ownership(self):
        if FQDN_AREA not in self.params["terraform_owned_areas"] or self.params["take_over_from_terraform"]:
            return
        for option in FQDN_OPTIONS:
            if self.params.get(option) is not None:
                raise QumuloError(
                    f"{option} is in {FQDN_AREA}, which Terraform owns on this cluster and applies again on every run; "
                    "set take_over_from_terraform: true to manage it here anyway"
                )

    @staticmethod
    def _fqdn(name):
        """The name with its final dot; "" stays "", which desired() takes only where the cluster has no name."""
        if not name:
            return name
        if not all(DNS_LABEL.fullmatch(label) for label in name.removesuffix(".").split(".")):
            raise QumuloError(
                f"fqdn: '{name}' is not a DNS name; each label between dots takes 1 to 63 of the characters a-z, A-Z, 0-9 "
                "and -, neither starting nor ending with -"
            )
        fqdn = fully_qualified(name)
        if len(fqdn) > MAX_NAME:
            raise QumuloError(
                f"fqdn: '{name}' is {len(fqdn)} characters with its final dot, over the limit of {MAX_NAME}: the cluster "
                f"answers for names under it as long as {LONGEST_NAME_SERVER}<fqdn>, which must fit in a DNS name's 255 bytes"
            )
        return fqdn

    @staticmethod
    def _host_restrictions(ranges):
        if ranges is None:
            return None
        for text in ranges:
            if _mapped_range(text):
                raise QumuloError(f"host_restrictions: '{text}' is an IPv4-mapped range; write it as IPv4")
            try:
                _interval(_unmapped(text), False)
            except ValueError:
                raise QumuloError(f"host_restrictions: '{text}' is not an address range") from None
        return canonical_host_restrictions(ranges)

    def desired(self, before):
        after = super().desired(before)
        if self.fqdn == "" and before.get("fqdn"):
            raise QumuloError(
                f'fqdn: "" asks to clear the name {before["fqdn"]}, which the cluster cannot do once a name is set '
                "(G-DNS-FQDN-CLEAR); leave fqdn out, or declare that name, and if Terraform set it, list dns.fqdn in "
                "qumulo_terraform_owned_areas"
            )
        if self.fqdn is not None:
            after["fqdn"] = self.fqdn
        if self.host_restrictions is not None:
            after["host_restrictions"] = self.host_restrictions
        if self.params.get("record_ttl_seconds") == 0 and before["record_ttl_seconds"] is None:
            # A read without the TTL is a release without the setting, such as 7.10.0.3, where 0 is what it already does.
            after["record_ttl_seconds"] = None
        if self.params.get("enabled") and not after.get("fqdn"):
            raise QumuloError("enabled: true needs fqdn, since the cluster has no name to answer for")
        return after


INTERFACES = Route("/v2/network/interfaces/", ("GET",))
INTERFACE_NETWORKS = Route("/v2/network/interfaces/{interface_id}/networks/", ("GET",))
LEGACY_SETTINGS = Route("/v1/network/settings", ("GET",))
RESOLVE_NAMES = Route("/v1/dns/resolve-names-to-ips", ("POST",), replay=frozenset({"POST"}), why=READ_ONLY_WHY)
RESOLVE_ADDRESSES = Route("/v1/dns/resolve-ips-to-names", ("POST",), replay=frozenset({"POST"}), why=READ_ONLY_WHY)


def _network_document(client):
    """The canonical /v3/network document, read once per module run for the document and api_host_network subsets."""
    if "network_document" not in client.memo:
        client.memo["network_document"] = canonical_document(_read(client, NETWORK))
    return client.memo["network_document"]


def _document_subset(client):
    """The canonical document, with each network's tenant by name: null where the tenant list does not answer."""
    from ansible_collections.qumulo.cluster.plugins.module_utils import tenancy  # it imports this module

    document = _network_document(client)
    try:
        names = {entry["id"]: entry["name"] for entry in tenancy.tenant_entries(client)}
    except QumuloApiError as e:
        if e.status == 403:
            client.warnings.append(f"the document's tenant names are null: reading the tenant list needs PRIVILEGE_TENANT_READ ({e.error_class})")
        elif e.status not in NOT_OFFERED_STATUS:
            raise
        names = {}
    return {"document": named_document(document, names.get)}


def _status(client):
    _require_configured(client)
    status = read_status(client)
    if isinstance(status, Unavailable):
        raise SubsetUnavailable(status.reason)
    return status


def _status_subset(client):
    return {"status": _status(client)}


def _api_host_network_subset(client):
    """The document's id of the network that carries api_host by the status, for an operator; never a guess (G-NET-APPLY)."""
    host = client.params["api_host"]
    address = literal_address(host)
    if address is None:
        raise SubsetUnavailable(f"api_host {host} is a name, which the status cannot place; give its address, or read status")
    status = _status(client)
    document = _network_document(client)
    carrier = carrying(status, document, address)
    if carrier is None and not document["frontend_networks"]:
        raise SubsetUnavailable(f"no network of the cluster carries {address}: the cluster has no frontend network yet")
    untold = _untold(status, document, address) if carrier is None else None
    if untold is not None:
        kind, found = untold
        raise SubsetUnavailable(
            f"no network of the cluster carries {address} by the status: it shows the address as {kind}, and the network "
            f"document has {len(found)} {kind} networks, which the status does not tell apart"
        )
    if carrier is None:
        raise SubsetUnavailable(f"no network of the cluster carries {address}, as when the play reaches it through NAT or a load balancer")
    return {"api_host_network": carrier}


def _interfaces_subset(client):
    interfaces = _read(client, INTERFACES)
    return {"interfaces": [{**i, "networks": get_offered(client, INTERFACE_NETWORKS, params={"interface_id": i["id"]})} for i in interfaces]}


# gather_subset name -> function of the client returning a dict of that subset's facts, in gathering order. Each reads
# through cluster._read, so that on an UNCONFIGURED node every subset is unavailable rather than the module failing.
NETWORK_INFO_SUBSETS = {
    "document": _document_subset,
    "interfaces": _interfaces_subset,
    "legacy_settings": lambda client: {"legacy_settings": _read(client, LEGACY_SETTINGS)},
    "dns": lambda client: {"dns": DnsSettings.options(_read(client, DNS))},
    "dns_lookup_overrides": lambda client: {"dns_lookup_overrides": DnsLookupOverrides.options(_read(client, LOOKUP_OVERRIDES))},
    "authoritative_dns": lambda client: {"authoritative_dns": AuthoritativeDns.options(_read(client, AUTHORITATIVE_DNS))},
    "status": _status_subset,
    "api_host_network": _api_host_network_subset,
}


def _lookup(client, route, body):
    _require_configured(client)
    return client.post(route, body=body).data


def network_lookups(names, addresses):
    """The lookups network_info was asked for, as more subsets: name -> function of the client returning its facts."""
    lookups = {}
    if names:
        lookups["resolved_names"] = lambda client: {"resolved_names": _lookup(client, RESOLVE_NAMES, names)}
    if addresses:
        lookups["resolved_addresses"] = lambda client: {"resolved_addresses": _lookup(client, RESOLVE_ADDRESSES, addresses)}
    return lookups
