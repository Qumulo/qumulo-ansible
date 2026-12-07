# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.edge_rebuild_preflight: every way through the refusal of a play on a network the replay's tenant 1
pass does not write, followed as its text says, over a grid of old edges and inventories (issue #567).

Each cell is an old edge of two HOST networks, W (0) and the play's N (1), and three tenants, and an inventory. Where the
preflight refuses, the test reads each way the message offers, follows it as the text says, and asserts that every
baseline run it asks for passes tenancy_plan with no refusal and no verdict that would cut the play off, and that the
rebuild then passes the preflight, not only on its allowance for a renumbered play network, with qumulo_management_network
naming the network qumulo_api_host is on where it is set. The hand-written rows in test_edge_rebuild_preflight.py pin
the wording; this grid checks that the wording leads somewhere.
"""

from __future__ import annotations

import itertools
import re
from typing import NamedTuple

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import edge_rebuild_preflight
from ansible_collections.qumulo.cluster.plugins.modules import tenancy_plan as tenancy_plan_module
from ansible_collections.qumulo.cluster.tests.unit.plugins.modules.test_edge_rebuild_preflight import (
    BOTH_ADDRESSES,
    CONNECTION,
    HOST0,
    HOST1,
    PLAY_ADDRESS,
    SECOND_ADDRESS,
    edge_option,
    expect_edge,
    host_network,
    network_status,
    tenant,
    verdict_messages,
)

T1, A, B = "it-one", "it-second", "it-third"
TENANTS = (T1, A, B)  # in this edge's id order, 1, 2 and 3
W, N = 0, 1  # the network the pass writes, and the play's, which this edge's switches place it on
LISTED = {W: HOST0, N: HOST1}
ADDRESS_ON = {W: SECOND_ADDRESS, N: PLAY_ADDRESS}
NETWORK_OF = {address: network for network, address in ADDRESS_ON.items()}
EDGE_NAMES = {T1: "Default", A: "old-second"}  # what this edge calls a tenant the inventory renames
FLAT = "flat"  # listed in qumulo_network.frontend_networks with no tenant


class Cell(NamedTuple):
    holds_n: str  # the tenant of this edge that holds N, with the switch on, so that the switches put the play there
    holds_w: str | None  # the tenant of this edge that holds W, or None
    off: frozenset  # the tenants of this edge with rest_api_enabled off
    lists_w: str  # the inventory tenant that lists W, or FLAT
    lists_n: str | None  # the inventory tenant that lists N, or None where the inventory does not list it
    switch: tuple  # (tenant, False or None) where the inventory turns its rest_api_enabled off or leaves it unset, or ()
    renamed: str | None  # the tenant this edge names as EDGE_NAMES does, which the inventory renames
    absent: str | None  # the tenant the inventory declares state: absent
    management: tuple | None  # qumulo_management_network

    def label(self):
        held = f"edge N:{self.holds_n} W:{self.holds_w} off:{','.join(sorted(self.off)) or '-'}"
        listed = f"inventory W:{self.lists_w} N:{self.lists_n}"
        rest = [f"{self.switch[0]} {'unset' if self.switch[1] is None else 'off'}"] if self.switch else []
        rest += [f"{self.renamed} renamed"] if self.renamed else []
        rest += [f"{self.absent} absent"] if self.absent else []
        rest += [f"management {list(self.management)}"] if self.management is not None else []
        return " | ".join([held, listed, *rest])


def edges():
    """This edge's shapes: N in tenant 1 or another tenant, W in tenant 1, another tenant or none, and the switches off
    that can be, every tenant but N's."""
    for holds_n, holds_w in itertools.product((T1, A), (T1, A, B, None)):
        can_be_off = sorted({T1, holds_w} - {holds_n, None})
        for count in range(len(can_be_off) + 1):
            for off in itertools.combinations(can_be_off, count):
                yield holds_n, holds_w, frozenset(off)


# The listings under which the pass does not write N: tenant 1 lists W, or W is flat (both tenant 1's for the pass), and N
# is under another tenant or not listed; or W is under another tenant and N is not listed, so the pass writes W alone.
LISTINGS = [(T1, A), (T1, B), (T1, None), (FLAT, A), (FLAT, B), (FLAT, None), (A, None), (B, None)]
# One change to the inventory at a time beside its plain form, in which every tenant sets rest_api_enabled: true as capture
# writes it, and the pairs the review's skeptics found together. A switch left unset reads as this edge's in a run on
# it, and as off for a tenant the replay creates. Tenant 1 is never declared absent: this edge's tenant 1 holds the
# factory share and export, which the inventory does not declare, so every way's run that deletes it would be refused
# for them, whatever the way says.
VARIANTS = [
    {},
    *({"switch": (name, on)} for name in TENANTS for on in (None, False)),
    {"renamed": T1},
    {"renamed": A},
    {"absent": A},
    {"absent": A, "switch": (B, False)},
    {"absent": A, "switch": (T1, False)},
]


def cells():
    for (holds_n, holds_w, off), (lists_w, lists_n) in itertools.product(edges(), LISTINGS):
        plain = Cell(holds_n, holds_w, off, lists_w, lists_n, (), None, None, None)
        for variant in VARIANTS:
            cell = plain._replace(**variant)
            if cell.absent is not None and cell.absent in (lists_w, lists_n):
                continue  # an absent tenant lists nothing
            yield cell
        # Where the inventory lists N nowhere, the refusal of qumulo_management_network: [N] offers the ways through W
        # that the unset case's refusal offers, since this edge holds N (#653).
        yield plain._replace(management=(N,))
        yield plain._replace(management=(W,))


CELLS = list(cells())


def test_the_grid_holds_each_listing_s_plain_cell_on_each_edge():
    """A filter in cells() that drops a whole listing fails here, rather than leaving a smaller grid that passes."""
    plain = [Cell(*edge, *listing, (), None, None, None) for edge, listing in itertools.product(edges(), LISTINGS)]
    built = set(CELLS)

    assert [cell.label() for cell in plain if cell not in built] == []


def edge_name(cell, name):
    return EDGE_NAMES[name] if cell.renamed == name else name


class Edge(NamedTuple):
    """An edge as tenancy_plan and the preflight read it: (name, rest_api_enabled) in id order, and each network's
    tenant name, or None."""

    tenants: tuple
    held: dict

    def answers(self):
        """The tenant list and the network document."""
        ids = {name: index + 1 for index, (name, _on) in enumerate(self.tenants)}
        entries = [
            tenant(
                ids[name], name, networks=[network for network, holder in self.held.items() if holder == name], **({} if on else {"rest_api_enabled": False})
            )
            for name, on in self.tenants
        ]
        document = {
            "managed_interfaces": None,
            "frontend_networks": [host_network(network, LISTED[network]["name"], ids.get(holder)) for network, holder in sorted(self.held.items())],
        }
        return entries, document

    def cluster(self):
        """plan's cluster option."""
        index = {name: position for position, (name, _on) in enumerate(self.tenants)}
        held = {network: index.get(holder) for network, holder in sorted(self.held.items())}
        return edge_option(list(self.tenants), held, BOTH_ADDRESSES)


def old_edge(cell):
    tenants = tuple((edge_name(cell, name), name not in cell.off) for name in TENANTS)
    holders = {W: cell.holds_w, N: cell.holds_n}
    return Edge(tenants, {network: None if holder is None else edge_name(cell, holder) for network, holder in holders.items()})


def inventory(cell):
    """(qumulo_tenants, qumulo_network) for cell."""
    entries = {name: {"name": name, "networks": [], "rest_api_enabled": True} for name in TENANTS}
    entries[T1]["previous_name"] = EDGE_NAMES[T1]
    if cell.renamed == A:
        entries[A]["previous_name"] = EDGE_NAMES[A]
    flat = []
    for network, lister in ((W, cell.lists_w), (N, cell.lists_n)):
        if lister == FLAT:
            flat.append(dict(LISTED[network]))
        elif lister is not None:
            entries[lister]["networks"].append(dict(LISTED[network]))
    if cell.switch and cell.switch[1] is None:
        del entries[cell.switch[0]]["rest_api_enabled"]
    elif cell.switch:
        entries[cell.switch[0]]["rest_api_enabled"] = cell.switch[1]
    if cell.absent:
        entries[cell.absent] = {"name": cell.absent, "state": "absent"}
    return [entries[name] for name in TENANTS], ({"frontend_networks": flat} if flat else None)


def preflight(fake_api, run_module, edge, tenants, network, management, api_host=PLAY_ADDRESS):
    entries, document = edge.answers()
    fake = fake_api()
    expect_edge(fake, tenants=entries, network=document)
    fake.serve("/v3/network/status", network_status(*sorted(edge.held), host_addresses=BOTH_ADDRESSES), optional=True)
    args = {**CONNECTION, "api_host": api_host, "tenants": tenants, "network_declared": True, "ignore_drift": True}
    args["management_network"] = None if management is None else list(management)
    if network is not None:
        args["network"] = network
    try:
        return run_module(edge_rebuild_preflight, args)
    finally:
        # A refusal made before the edge is read leaves reads unused, which is not what this test judges.
        fake.script.clear()
        fake.unread.clear()


# The parts of a refusal's remedy, each a way to follow. A way's sentence names tenants as the inventory does, with this
# edge's name in parentheses where the two differ.
OWN_NAME = re.compile(r" \([^()]* on this edge\)")
FIRST_RUN = re.compile(
    r"(?:Turn \S+(?: and \S+)? on for .+? on this edge first|Bind (?:it|them) first|Run (?:the|a) baseline on this edge first)"
    r".*?qumulo_management_network to (?:\[\d+\]|that network's id)\."
)
REBUILD_ON = re.compile(r"qumulo_api_host to an address on network (\d+)(?: for the rebuild)? and qumulo_management_network to (?:\[(\d+)\]|that network's id)")
SWITCHED_ON = re.compile(r"sets (\w+: true(?: and \w+: true)*) on (.+?)(?=, and sets qumulo_management_network)")
TENANT_KEY = re.compile(r"gives network (\d+) `tenant: ([^`]+)`")
FOR_THAT_RUN = re.compile(r"listing network (\d+) under (.+?) for that run")
LIST_UNDER = re.compile(
    r"list network (\d+) under (.+?)(?: instead)?, which holds it on this edge(, with [\w ]+? on)?(?:, and set qumulo_management_network to \[(\d+)\])?"
)
POINTER = re.compile(
    r"the row for this message in docs/reference/troubleshooting\.md gives (?:a|another) way.*?mov(?:es|ing) networks? ([\d, and]+?) to (.+?) until a later run"
)
SET_TO_PLAYS = "Set qumulo_management_network to the id of the network qumulo_api_host is on"
STEP_2_S_OWN = re.compile(r"the replay's (?:baseline|tenant 1 pass) (?:would|could) (?:refuse at its step 2|lose its connection)")
SET_TO_INVENTORY_ID = "Set qumulo_management_network to the id the inventory gives the network qumulo_api_host is on"


def names(text):
    """Tenant names in a remedy: a, a and b, a, b and c, without this edge's names."""
    return [name for name in re.split(r", | and ", OWN_NAME.sub("", text)) if name]


class Way(NamedTuple):
    kind: str
    text: str


def ways(message):
    """The ways a refusal's remedy offers. It leaves out the two that cannot apply here, where the play is on N and the
    inventory gives each network this edge's id: "Name the network of tenant 1 that qumulo_api_host is on", and the
    clause for an inventory that lists N under another id."""
    remedy = message.split("after the destroy. ", 1)[1] if "after the destroy. " in message else message
    found = []
    for match in FIRST_RUN.finditer(remedy):
        found.append(Way("first run", match.group(0)))
    rest = FIRST_RUN.sub("", remedy)
    if REBUILD_ON.search(rest):
        found.append(Way("served", REBUILD_ON.search(rest).group(0)))
    found += [Way("list under tenant 1", match.group(0)) for match in LIST_UNDER.finditer(rest)]
    found += [Way("networks: []", match.group(0)) for match in POINTER.finditer(rest)]
    for phrase, kind in ((SET_TO_PLAYS, "name the play's network"), (SET_TO_INVENTORY_ID, "the inventory's id")):
        if phrase in rest:
            found.append(Way(kind, phrase))
    return found


def switches_in(text):
    """The switches a way's clause names, such as rest_api_enabled and web_ui_enabled."""
    return re.findall(r"\w+_enabled", text)


def with_switch(tenants, name, switches):
    """tenants with each of switches set true on the present entry named name; None where none is."""
    if not any(entry["name"] == name and entry.get("state", "present") == "present" for entry in tenants):
        return None
    return [{**entry, **dict.fromkeys(switches, True)} if entry["name"] == name else entry for entry in tenants]


def moved(tenants, network, network_id, to):
    """tenants and network with network_id listed under to alone; None where to is no present entry."""
    if not any(entry["name"] == to and entry.get("state", "present") == "present" for entry in tenants):
        return None
    moved_tenants = []
    for entry in tenants:
        kept = [item for item in entry.get("networks") or [] if item["id"] != network_id]
        if entry["name"] == to:
            kept.append(dict(LISTED[network_id]))
        moved_tenants.append({**entry, "networks": kept} if "networks" in entry else entry)
    flat = [item for item in (network or {}).get("frontend_networks", []) if item["id"] != network_id]
    return moved_tenants, ({"frontend_networks": flat} if flat else None)


def after_run(edge, tenants, bindings):
    """The edge a baseline run of tenants on edge leaves: renamed, without the tenants it deletes, with the ones it
    creates, each network where bindings puts it and each switch as the inventory sets it, or as it was; off on a
    tenant it creates with the switch unset."""
    renames = {entry["previous_name"]: entry["name"] for entry in tenants if entry.get("previous_name")}
    present = {entry["name"]: entry for entry in tenants if entry.get("state", "present") == "present"}
    absent = {entry["name"] for entry in tenants if entry.get("state") == "absent"}
    after = []
    for name, on in edge.tenants:
        name = renames.get(name, name)
        if name in absent:
            continue
        after.append((name, present.get(name, {}).get("rest_api_enabled", on)))
    after += [(name, entry.get("rest_api_enabled", False)) for name, entry in present.items() if name not in dict(after)]
    return Edge(tuple(after), {int(network): holder for network, holder in bindings.items()})


class Outcome(NamedTuple):
    ok: bool
    why: str


def baseline_run(run_module, edge, tenants, network, management):
    """A baseline run on edge; (its bindings, None) or (None, why it fails)."""
    args = {"api_host": PLAY_ADDRESS, "tenants": tenants, "management_network": list(management), "cluster": edge.cluster()}
    if network is not None:
        args["network"] = network
    result = run_module(tenancy_plan_module, args)
    refused = [refusal["message"] for refusal in result.get("refusals", [])] or ([result["msg"]] if result.get("failed") else [])
    refused += verdict_messages(run_module, args, ("3a", "3", "3b", "20a")) if not refused else []
    if refused:
        return None, "the baseline run it asks for is refused: " + " ".join(refused)
    return result["bindings"], None


def follow(fake_api, run_module, cell, edge, tenants, network, management, way, depth):
    """Follow way on edge with the inventory as tenants and network and qumulo_management_network as management."""
    text = way.text
    if way.kind == "served":
        on, named = rebuild_named(REBUILD_ON.search(text))
        return judged(fake_api, run_module, cell, edge, tenants, network, (named,), ADDRESS_ON[on], depth)
    if way.kind == "name the play's network":
        if management == (N,):
            return Outcome(False, "says to name the play's network, which qumulo_management_network names already")
        return judged(fake_api, run_module, cell, edge, tenants, network, (N,), PLAY_ADDRESS, depth)
    if way.kind == "the inventory's id":
        if not lists(tenants, network, N) or management == (N,):
            return Outcome(False, "says to name the inventory's id for the play's network, which the inventory does not list")
        return judged(fake_api, run_module, cell, edge, tenants, network, (N,), PLAY_ADDRESS, depth)
    if way.kind == "list under tenant 1":
        network_id, to, switched_on, naming = LIST_UNDER.search(text).groups()
        result = moved(tenants, network, int(network_id), OWN_NAME.sub("", to))
        if result is None:
            return Outcome(False, f"names {to}, which the inventory does not keep")
        listed_tenants, listed_network = result
        if switched_on:
            listed_tenants = with_switch(listed_tenants, OWN_NAME.sub("", to), switches_in(switched_on))
        return judged(fake_api, run_module, cell, edge, listed_tenants, listed_network, management if naming is None else (int(naming),), PLAY_ADDRESS, depth)
    if way.kind == "networks: []":
        return networks_none(fake_api, run_module, cell, edge, tenants, network, text, depth)
    return first_run(fake_api, run_module, cell, edge, tenants, network, text, depth)


def networks_none(fake_api, run_module, cell, edge, tenants, network, text, depth):
    """The troubleshooting row's `networks: []` way, as the how-to's step 1 gives it: tenant 1 lists none, the tenant the
    message names lists the network the message keeps the play on and the networks it moves to that tenant, wherever
    the inventory listed them, and qumulo_management_network names the play's network."""
    match = POINTER.search(text)
    moving = [int(network_id) for network_id in re.findall(r"\d+", match.group(1))]
    kept_on = re.search(r"keeps the play on network (\d+)", text)
    play = int(kept_on.group(1)) if kept_on else N  # "the network it is on", which on this grid is N
    target = match.group(2)
    target, _separator, switched_on = target.partition(", with ")
    if target.startswith("a tenant other than tenant 1"):
        choices = [entry["name"] for entry in tenants if entry["name"] != T1 and entry.get("state", "present") == "present"]
    else:
        choices = [OWN_NAME.sub("", target)]
    for to in choices:
        changed, changed_network = tenants, network
        for network_id in (*moving, play):
            result = moved(changed, changed_network, network_id, to)
            if result is None:
                return Outcome(False, f"moves the networks to {target}, which the inventory does not keep")
            changed, changed_network = result
        changed = [{**entry, "networks": []} if entry["name"] == T1 else entry for entry in changed]
        if switched_on:
            changed = with_switch(changed, to, switches_in(switched_on))
        outcome = judged(fake_api, run_module, cell, edge, changed, changed_network, (play,), PLAY_ADDRESS, depth)
        if not outcome.ok:
            return outcome
    return Outcome(True, "")


def first_run(fake_api, run_module, cell, edge, tenants, network, text, depth):
    """A way with a baseline run on this edge first, then the rebuild from W."""
    run_tenants = tenants
    for switched, targets in SWITCHED_ON.findall(text):
        for name in names(targets):
            run_tenants = with_switch(run_tenants, name, switches_in(switched))
            if run_tenants is None:
                return Outcome(False, f"sets {switched} on {name}, which the inventory does not keep")
    run_network = network
    for network_id, name in TENANT_KEY.findall(text):
        flat = (run_network or {}).get("frontend_networks", [])
        if not any(item["id"] == int(network_id) for item in flat):
            return Outcome(False, f"gives network {network_id} a tenant key, but the inventory does not list it flat")
        run_network = {"frontend_networks": [{**item, "tenant": name} if item["id"] == int(network_id) else item for item in flat]}
    rebuild_tenants, rebuild_network = run_tenants, run_network
    for network_id, name in FOR_THAT_RUN.findall(text):
        result = moved(run_tenants, run_network, int(network_id), OWN_NAME.sub("", name))
        if result is None:
            return Outcome(False, f"lists network {network_id} for the run under {name}, which the inventory does not keep")
        run_tenants, run_network = result
    naming = re.search(r"qumulo_management_network(?:: | to )\[(\d+)\]|qumulo_management_network (?:set )?to the one of", text)
    if naming is None:
        return Outcome(False, "names no qumulo_management_network for its run")
    # "the one of networks ... qumulo_api_host is on" names no id, and on this grid means N.
    run_named = (int(naming.group(1)),) if naming.group(1) else (N,)
    bindings, why = baseline_run(run_module, edge, run_tenants, run_network, run_named)
    if why:
        return Outcome(False, why)
    on, named = rebuild_named(REBUILD_ON.search(text))
    return judged(fake_api, run_module, cell, after_run(edge, run_tenants, bindings), rebuild_tenants, rebuild_network, (named,), ADDRESS_ON[on], depth)


def rebuild_named(found):
    """(The network of the address a REBUILD_ON match sets qumulo_api_host to, the id it sets qumulo_management_network
    to): the [id] it gives, or, for "that network's id", that network's."""
    on = int(found.group(1))
    return on, int(found.group(2)) if found.group(2) else on


def lists(tenants, network, network_id):
    """Whether the inventory lists network_id under a tenant it keeps or in qumulo_network.frontend_networks."""
    present = (entry for entry in tenants if entry.get("state", "present") == "present")
    under = any(item["id"] == network_id for entry in present for item in entry.get("networks") or [])
    return under or any(item["id"] == network_id for item in (network or {}).get("frontend_networks", []))


def judged(fake_api, run_module, cell, edge, tenants, network, management, api_host, depth):
    """The rebuild after a way: it passes, or it is refused with ways that each pass in turn."""
    result = preflight(fake_api, run_module, edge, tenants, network, management, api_host)
    if not result.get("failed"):
        if api_host == PLAY_ADDRESS and not lists(tenants, network, N):
            # The preflight passes a declared network where the inventory lists the play's nowhere, since it may be
            # renumbered; this grid never renumbers, so there the replay is cut off at 3a.
            return Outcome(False, f"passes only on the allowance for an unlisted play network: the play stays on {N}, named {management}")
        on = NETWORK_OF[api_host]
        if management is not None and tuple(management) != (on,):
            # Step 2 trusts the declaration, which on this grid names a network the play does not reach the edge on.
            return Outcome(False, f"passes with qumulo_management_network {list(management)}, while qumulo_api_host is on network {on}")
        return Outcome(True, "")
    return refused(fake_api, run_module, cell, edge, tenants, network, management, result["msg"], depth + 1)


def refused(fake_api, run_module, cell, edge, tenants, network, management, message, depth):
    if depth > 3:
        return Outcome(False, f"still refused after three ways: {message}")
    offered = ways(message)
    if not offered:
        return Outcome(False, f"offers no way this test can follow: {message}")
    for way in offered:
        outcome = follow(fake_api, run_module, cell, edge, tenants, network, management, way, depth)
        if not outcome.ok:
            return Outcome(False, f"{way.kind} way ({way.text}) {outcome.why}\n  in: {message}")
    return Outcome(True, "")


@pytest.mark.parametrize("cell", CELLS, ids=[cell.label() for cell in CELLS])
def test_every_way_a_refusal_offers_passes_when_followed(fake_api, run_module, cell):
    edge = old_edge(cell)
    tenants, network = inventory(cell)

    result = preflight(fake_api, run_module, edge, tenants, network, cell.management)

    if result.get("failed"):
        if STEP_2_S_OWN.match(result["msg"]):
            pytest.skip("step 2's own refusal of the inventory, whose ways are tenancy_plan's")
        outcome = refused(fake_api, run_module, cell, edge, tenants, network, cell.management, result["msg"], 0)
        assert outcome.ok, outcome.why
