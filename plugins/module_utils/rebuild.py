# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The rebuild area: what an edge holds that its rebuild would lose, or could not create again."""

from __future__ import annotations

from functools import cached_property
from typing import NamedTuple

from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from ansible_collections.qumulo.cluster.plugins.module_utils import continuity
from ansible_collections.qumulo.cluster.plugins.module_utils.access_tokens import ACCESS_TOKENS
from ansible_collections.qumulo.cluster.plugins.module_utils.auth import BUILT_IN_GROUPS, BUILT_IN_USERS, GROUPS, USERS
from ansible_collections.qumulo.cluster.plugins.module_utils.client import QumuloError
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import FACTORY_EXPORT, FACTORY_SHARE
from ansible_collections.qumulo.cluster.plugins.module_utils.continuity import listed
from ansible_collections.qumulo.cluster.plugins.module_utils.files import AGGREGATES, DIRECTORY, canonical_path, objects_under
from ansible_collections.qumulo.cluster.plugins.module_utils.monitoring import KEY_STORE_STATUS
from ansible_collections.qumulo.cluster.plugins.module_utils.network import (
    NETWORK,
    backend_networks,
    canonical_document,
    canonical_ranges,
    holding,
    host_networks,
    merge_network,
    named_network,
    read_status,
    wanted_networks,
)
from ansible_collections.qumulo.cluster.plugins.module_utils.network import _untold as untold_network
from ansible_collections.qumulo.cluster.plugins.module_utils.nfs import EXPORTS
from ansible_collections.qumulo.cluster.plugins.module_utils.portal import MOVING_TO, PORTAL_INFO_SUBSETS, moved_roots
from ansible_collections.qumulo.cluster.plugins.module_utils.quotas import quota_statuses
from ansible_collections.qumulo.cluster.plugins.module_utils.replication import (
    ENDED,
    ESTABLISHED,
    LIVE,
    OBJECTS,
    PENDING,
    SOURCE_STATUSES,
    TARGET_STATUSES,
    describe_source,
    describe_target,
    is_ip_literal,
    lower,
    snapshot_owners,
)
from ansible_collections.qumulo.cluster.plugins.module_utils.s3 import ACCESS_KEYS as S3_ACCESS_KEYS
from ansible_collections.qumulo.cluster.plugins.module_utils.smb import SHARES
from ansible_collections.qumulo.cluster.plugins.module_utils.snapshots import POLICY_STATUSES, SNAPSHOT_STATUSES
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy import FORMATION_TENANT_ID, FORMATION_TENANT_NAME, tenant_entries
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy_plan import (
    NETWORK_OPTIONS,
    NOT_SENT,
    SMB,
    TENANT_OPTIONS,
    connection_after_step_3,
    first_pass,
    formed_cluster,
    names_after_renames,
    plan,
    refusals_through_step_3,
    replay,
    step_3_plan,
)

LOCAL_KEY_STORE = "Local"
TENANT_AREAS = ("smb_shares", "nfs_exports", "tenant_networks")  # the drift areas whose items are (tenant, name) pairs
REPLAY_REFUSES = "the replay onto the rebuilt edge would refuse the inventory: "
CANNOT_TELL = "the preflight refuses the inventory's interfaces, since it cannot tell how the rebuilt edge applies them: "
CANNOT_TELL_NETWORKS = "the preflight refuses the inventory's networks, since it cannot tell how the rebuilt edge applies them: "
NOTHING_TO_KEEP = "since the inventory's listing gives none and the newly formed edge has none to keep"
# The fields of a network the network area's detail names as lost, in its order.
LOST_KEYS = ("name", "type", "netmask", "default_gateway", "ip_ranges", "floating_ip_ranges")
# The inventory's variables the replay's baseline reads at step 2 and its tenant 1 pass overrides, under the preflight's
# option names; step_2_common gives the rest of what both runs take.
BASELINE_INVENTORY = ("tenants", "network", "smb_shares", "nfs_exports", "factory_defaults")
# qumulo_tenants and qumulo_network as the replay's tenancy_plan reads them, its switches as booleans among them.
TENANCY_PLAN_READS = ArgumentSpecValidator(
    {"tenants": {"type": "list", "elements": "dict", "default": [], "options": TENANT_OPTIONS}, "network": {"type": "dict", "options": NETWORK_OPTIONS}}
)
# The frontend network a cluster on managed networking forms with, Default on DHCP. The lab's lane-formed hardware holds
# its untagged network as id 1 under that name (the findings register, item 37, and the lab put-back's model of a formed
# cluster); an edge VM on managed networking is not recorded, which measurement M2 of issue #630 is to record.
FORMATION_NETWORK_ID = 1
FORMATION_NETWORK_NAME = "Default"
SNAPSHOTS_NAMED = 10  # the local data refusal names this many snapshots, and counts the rest
RANGES_NAMED = 10  # a network detail or refusal names this many of a field's address ranges, and counts the rest
READ_WRITE = "read_write"  # qumulo_portal.type's default
READ_ONLY = "read_only"  # the type portal_pair's drain gives a portal before it deletes it
PAUSING_OR_SUSPENDING = frozenset({"PAUSING", "SUSPENDING"})  # the portal states judged by the type they move to


def _networks(ids):
    """ids, worded for a message: network 0, networks 0 and 1."""
    return f"network{'' if len(ids) == 1 else 's'} {listed(str(network_id) for network_id in ids)}"


def _formed_network():
    """The frontend network a cluster on managed networking forms with, canonical: network 1, Default, on DHCP, with no
    ranges."""
    formed = {"id": FORMATION_NETWORK_ID, "name": FORMATION_NETWORK_NAME, "addresses": {"type": "DHCP", "dhcp_addresses": {}}}
    return canonical_document({"frontend_networks": [formed]})["frontend_networks"][0]


def _on(ids):
    """Where an address is, worded for a message: on network 0, on one of networks 0 and 1."""
    return _networks(ids) if len(ids) == 1 else f"one of {_networks(ids)}"


class Inference(NamedTuple):
    """The management network the preflight infers from this edge: networks, or why it cannot, and unwritten, the ids
    it found that the tenant 1 pass does not write, of which the play is on one. by_switches says that this edge's
    tenants' REST switches found them, and untold is (the play's address, this edge's HOST networks) where the network
    status cannot place a host address among them. placed_written says that the status placed the play's addresses on a
    network the pass writes as well as on unwritten, so the replay can connect on that one."""

    networks: list | None
    why: str | None = None
    unwritten: tuple = ()
    by_switches: bool = False
    untold: tuple | None = None
    placed_written: bool = False


def _host_untold(status, document, addresses):
    """(An address of addresses the network status shows as a host's own and cannot place, this edge's HOST networks
    among which it cannot place it); None where it places every one."""
    for address in addresses:
        untold = untold_network(status, document, address)
        if untold is not None and untold[0] == "HOST":
            return address, untold[1]
    return None


def _uninferred(untold):
    """Why the network status places the play's address on no one network of this edge's document; untold as
    _host_untold gives it."""
    if untold is None:
        return "this edge's network status places the play's address on no one network"
    address, hosts = untold
    return (
        f"this edge holds HOST {_networks(hosts)} and the play reaches it on the host's own address, {address}, which the network status does not "
        "place on any one of them"
    )


def _unplaced_play(untold, written):
    """The warning for a play on a host address that neither the network status nor this edge's switches place among
    its HOST networks, of which the tenant 1 pass writes only written: issue #567's shape (i)."""
    address, hosts = untold
    others = [network_id for network_id in hosts if network_id not in written]
    return (
        f"qumulo_management_network is unset, and this edge holds HOST {_networks(hosts)}, while the play reaches it on the host's own "
        f"address, {address}, which neither the network status nor this edge's tenants' switches place on one of them. The replay's "
        f"tenant 1 pass writes only {_networks(written)}, so the rebuild finishes if the play reaches this edge on {_networks(written)} "
        f"and is cut off at step 3a, after the destroy, if it reaches it on {_on(others)}. Set qumulo_management_network to the id of "
        "the network qumulo_api_host is on"
    )


def _either(names):
    """names as a choice for a message: a, a or b, a, b or c."""
    return names[0] if len(names) == 1 else f"{', '.join(names[:-1])} or {names[-1]}"


def _plural(count, noun):
    return f"{count} {noun}{'' if count == 1 else 's'}"


def step_2_common(params, connection, management):
    """What both of the replay's runs of step 2 take, the tenant 1 pass's and the baseline's, as
    roles/cluster_baseline/tasks/tenants.yml gives the tenancy_plan module them, less the inventory's BASELINE_INVENTORY:
    the preflight's params, the connection's api_host and api_port, and management, the management network the replay
    passes. qumulo_cluster_kind is not among them, since an edge is never a cloud cluster."""
    return {
        "management_network": management,
        "cluster_port": params["cluster_port"],
        "api_port": connection["api_port"],
        "allow_management_disruption": params["allow_management_disruption"],
        "api_host": connection["api_host"],
        "api_host_after": params["api_host_after"],
        "owned_parts": params["owned_parts"],
        "nfs_settings": params["nfs_settings"],
    }


def pass_overrides(passed, management):
    """What roles/edge_rebuild/tasks/replay.yml's tenant 1 pass gives tenants.yml over the inventory's variables: passed,
    the pass as first_pass gives it, no shares, exports or factory defaults, the management network the replay passes,
    and no qumulo_api_host_after, so that the play stays on qumulo_api_host after the pass's network write."""
    return {
        "tenants": passed["tenants"],
        "network": passed["network"],
        "smb_shares": [],
        "nfs_exports": [],
        "factory_defaults": {},
        "management_network": management,
        "api_host_after": None,
    }


AFTER_REMEDY = "set qumulo_api_host_after to an address on a network that keeps this play's connection after step 3"


def step_2_findings(params, after_status=None, **judged):
    """step 2's answer on params, plan's options, as a rebuild must take it: (its refusals' messages, the verdicts
    qumulo_allow_management_disruption waives that would leave the replay cut off after the destroy).

    The flag skips step 2's continuity verdicts, and the baseline then goes on past a write that cuts its connection, so
    each verdict is judged with the flag off, on the address the replay makes the write on, which plan decides:
    qumulo_api_host, or qumulo_api_host_after from step 3 on where the network step moves the play there, placed with
    after_status, the new edge's status as the preflight stands it in. The refusals are step 2's own with the flag as
    given, such as its check that step 3's document keeps qumulo_api_host's address. judged gives plan its
    drop_document and pass_networks.
    """
    refusals = [refusal["message"] for refusal in plan(params, after_status, flag_waives=False, **judged)["refusals"]]
    if not params["allow_management_disruption"]:
        return refusals, []
    off = plan({**params, "allow_management_disruption": False}, after_status, flag_waives=False, **judged)
    # A verdict is a cut only where the flag-off run refuses it, as continuity_checks decides: the drop of
    # qumulo_api_host_after holds back "cannot judge", whose remedies leave the drop in place (#630).
    refused = {refusal["message"] for refusal in off["refusals"]}
    cut = {}
    for verdict in off.get("verdicts", []):
        if verdict["message"] in refused:
            cut.setdefault(verdict["message"], verdict)
    return refusals, list(cut.values())


def _cut_reason(verdict, after, shown):
    """A verdict the flag waives, worded for a rebuild: step 2's message, and why the flag cannot waive it there. after
    is qumulo_api_host_after, and shown words the network status a verdict judged there was placed with, which only a
    verdict with a management network, one that leaves two or more tenants, needed."""
    lost = "would" if continuity.CONNECTION_LOST in verdict["message"] else "could"
    if verdict["moved"]:
        placed = shown if verdict["management_network"] is not None else ""
        why = f"after the network step has moved the play to qumulo_api_host_after, {after}{placed}"
        remedy = "Fix the inventory as step 2 says"
    elif verdict["step"] == "3":
        why = "since with qumulo_api_host_after unset the network step does not connect again"
        remedy = f"Fix the inventory as step 2 says, or {AFTER_REMEDY}, on which the preflight then judges step 3 and every write after it"
    else:
        why = "since nothing in the replay connects again before it"
        remedy = "Fix the inventory as step 2 says"
    return (
        f"{verdict['message']} qumulo_allow_management_disruption lets step 2 accept {verdict['write']}, but the replay {lost} then "
        f"lose its connection at step {verdict['step']}, {why}. {remedy}"
    )


def one_tenant_findings(params):
    """step_2_findings' answer limited to the continuity verdicts on writes that leave one tenant.

    Such a verdict asks only that tenant's switches, whatever network the play reaches the edge on, so it holds on a
    model of the new edge whose addresses are unknown before the destroy. Every other refusal of step 2 on such a model
    is left out, since it may come from those unknown addresses.
    """
    off = plan({**params, "allow_management_disruption": False}, flag_waives=False)
    refused = {refusal["message"] for refusal in off["refusals"]}
    found = {}
    for verdict in off.get("verdicts", []):
        if verdict["management_network"] is None and verdict["message"] in refused:
            found.setdefault(verdict["message"], verdict)
    if params["allow_management_disruption"]:
        return [], list(found.values())
    return list(found), []


def step_2_reason(run, judged_on, params, after=None, **judged):
    """Why the replay's run of step 2, the tenant 1 pass's or the baseline's, would stop the replay after the destroy,
    judged on judged_on, the edge it runs on, with params; None otherwise. after is the new edge's status for placing
    qumulo_api_host_after from step 3 on and its words, as _after_status gives them, or None; judged is as
    step_2_findings takes it.
    """
    after_status, shown = after or (None, "")
    return findings_reason(run, judged_on, *step_2_findings(params, after_status, **judged), params["api_host_after"], shown)


def findings_reason(run, judged_on, refusals, cut, after, shown=""):
    """step_2_reason's words for step 2's refusals and cut verdicts, as step_2_findings gives them; after is
    qumulo_api_host_after, and shown is as _cut_reason takes it."""
    reasons = []
    if refusals:
        said = " ".join(refusals)
        said = said.removesuffix(".") if cut else said  # the reasons are joined with a full stop of their own
        reasons.append(f"the replay's {run} would refuse at its step 2 after the destroy. Judged on {judged_on}, step 2 says: {said}")
    if cut:
        said = "step 2 with qumulo_allow_management_disruption off says: " + ". ".join(_cut_reason(verdict, after, shown) for verdict in cut)
        lost = "would" if any(continuity.CONNECTION_LOST in verdict["message"] for verdict in cut) else "could"
        reasons.append(f"the replay's {run} {lost} lose its connection after the destroy. Judged on {judged_on}, {said}")
    return ". ".join(reasons) or None


def as_tenancy_plan_reads(tenants, network):
    """tenants and network as the replay's tenancy_plan module reads them, its argument spec's conversions and defaults
    applied, as plan takes them; a value the spec refuses fails the preflight, as it would fail the replay."""
    result = TENANCY_PLAN_READS.validate({"tenants": tenants, "network": network})
    if result.error_messages:
        raise QumuloError("the replay's tenancy_plan would refuse qumulo_tenants or qumulo_network after the destroy: " + "; ".join(result.error_messages))
    return result.validated_parameters["tenants"], result.validated_parameters["network"]


class Preflight:
    """edge_rebuild_preflight: read-only, fails when the edge holds drift or unacknowledged unreplayable state."""

    def __init__(self, module, client):
        self.module = module
        self.client = client
        self.params = module.params
        self.replay = None
        self.tenancy_plan_reads = None  # (qumulo_tenants, qumulo_network) as tenancy_plan reads them, which _replay sets
        self.document = None  # the edge's network document
        self.hints = []  # sentences the drift reason ends with
        self.network_remedy = ""  # what in the inventory brings back the network area's details, worded for its reason
        self.unconfirmed = []  # what the preflight passes without being able to tell whether the replay keeps its connection
        self.declared = [_declared(entry) for entry in self.params["replication_declared"]]
        self.spoke_roots = []
        self.spokes = []  # the edge's spoke portals, as portal_info reports them
        self.relationships = []

    def run(self):
        self._replay()
        self.document = self.client.get(NETWORK).data
        refusals = [*(self.replay.host_managed if self._host_managed_at_step_2() else ()), *self._formed_network_refusals()]
        if refusals:
            raise QumuloError(REPLAY_REFUSES + " ".join(refusal.message for refusal in refusals))
        shapes = [refusal for listing, planned in self._replayed_networks.values() if listing for refusal in [self._shape_refusal(listing, planned)] if refusal]
        if shapes:
            # Each refusal after the first starts a sentence of its own.
            raise QumuloError(". ".join([shapes[0], *(shape[0].upper() + shape[1:] for shape in shapes[1:])]))
        drift = self._drift()
        unreplayable = self._unreplayable()
        acknowledged = sorted({entry["area"] for entry in unreplayable} & set(self.params["acknowledge"]))
        result = {"changed": False, "drift": drift, "unreplayable": unreplayable, "acknowledged": acknowledged, "replication": self.relationships}
        result["unconfirmed"] = self.unconfirmed  # filled by the replay's reasons below
        reasons = []
        lost = [entry for entry in drift if not entry.get("added")]
        gained_tenants = [entry for entry in drift if entry.get("added") and entry["area"] == "tenants"]
        gained_networks = [entry for entry in drift if entry.get("added") and entry["area"] == "tenant_networks"]
        if lost and not self.params["ignore_drift"]:
            reasons.append(". ".join([_drift_reason(lost), *self.hints]))
        if gained_tenants and not self.params["ignore_drift"]:
            reasons.append(_added_reason(gained_tenants))
        if gained_networks and not self.params["ignore_drift"]:
            reasons.append(_gained_networks_reason(gained_networks, self.replay.bindings is not None))
        refused = [entry for entry in unreplayable if entry["area"] not in acknowledged]
        if refused:
            reasons.append(_unreplayable_reason(refused, self.network_remedy))
        replay_reason = self._first_network_reason() or self._management_network_reason() or self._replayed_step_2_reason() or self._formed_step_3_reason()
        if replay_reason:
            reasons.append(replay_reason)
        for warning in self.unconfirmed:
            self.module.warn(warning)
        # After the reasons, so that a model the inventory leaves unbuildable does not replace them.
        try:
            result["pass_model"] = self._pass_model()
        except QumuloError:
            if not reasons:
                raise
            result["pass_model"] = None
        result["management_network"] = self._management_network()
        if reasons:
            raise QumuloError(". ".join(reasons), **result)
        return result

    def _replay(self):
        """What the replay's baseline builds from the inventory on the newly formed edge; fails on what it would refuse.

        From here on the preflight reads a tenant's name, previous_name, state and network ids, and the ids in
        qumulo_network.frontend_networks, as the role's argument check and the replay's tenancy_plan convert them: name: 5
        is "5", and a templated id: "5" is 5. It takes only those values from tenancy_plan's spec, which also fills in
        every option an entry leaves out, since the replay and the drift check tell a tenant that lists networks from one
        that does not. A value the spec refuses, such as networks: "0", is refused by as_tenancy_plan_reads below.
        """
        read = TENANCY_PLAN_READS.validate({"tenants": self.params["tenants"], "network": self.params["network"]}).validated_parameters

        def converted(given, spec_read, keys):
            if not isinstance(given, dict) or not isinstance(spec_read, dict):
                return given
            return {**given, **{key: spec_read[key] for key in keys if given.get(key) is not None}}

        def converted_ids(given, spec_read):
            if not isinstance(given, list) or not isinstance(spec_read, list) or len(given) != len(spec_read):
                return given
            return [converted(item, item_read, ("id",)) for item, item_read in zip(given, spec_read)]

        tenants = []
        for tenant, tenant_read in zip(self.params["tenants"], read["tenants"]):
            tenant = converted(tenant, tenant_read, ("name", "previous_name", "state"))
            if "networks" in tenant:
                tenant["networks"] = converted_ids(tenant["networks"], tenant_read["networks"])
            tenants.append(tenant)
        network = self.params["network"]
        if isinstance(network, dict) and "frontend_networks" in network:
            network = {**network, "frontend_networks": converted_ids(network["frontend_networks"], read["network"]["frontend_networks"])}
        self.params = {**self.params, "tenants": tenants, "network": network}
        for index, tenant in enumerate(self.params["tenants"]):
            if not isinstance(tenant.get("name"), str):
                raise QumuloError(f"qumulo_tenants[{index}] gives no name")
            if tenant.get("state", "present") not in ("present", "absent"):
                raise QumuloError(f"qumulo_tenants[{index}] ({tenant['name']}) sets state to {tenant['state']!r}; give present or absent")
            networks = tenant.get("networks") or []
            if isinstance(networks, list) and all(isinstance(item, dict) for item in networks):
                _require_ids(networks, f"qumulo_tenants[{index}].networks")
        frontend_networks = (self.params["network"] or {}).get("frontend_networks") or []
        if isinstance(frontend_networks, list) and all(isinstance(item, dict) for item in frontend_networks):
            _require_ids(frontend_networks, "qumulo_network.frontend_networks")
        _require_ids(
            ((self.params["network"] or {}).get("managed_interfaces") or {}).get("frontend_vlans") or [],
            "qumulo_network.managed_interfaces.frontend_vlans",
            "vlan_id",
        )
        params = self.params
        self.tenancy_plan_reads = as_tenancy_plan_reads(params["tenants"], params["network"])
        self.replay = replay(
            params["tenants"], params["smb_shares"], params["nfs_exports"], params["factory_defaults"], params["network"], params["owned_parts"]
        )
        refusals = self.replay.findings.refusals
        if refusals:
            raise QumuloError(REPLAY_REFUSES + " ".join(refusal.message for refusal in refusals))
        unjudged = _declared_vlan_refusals(self.replay)
        if unjudged:
            raise QumuloError(CANNOT_TELL + " ".join(unjudged))
        for warning in self.replay.findings.warnings:
            self.module.warn(f"the replay onto the rebuilt edge: {warning}")

    def _formed_network_refusals(self):
        """What the replay's step 2 would refuse once it knows the newly formed edge's frontend networks.

        The edge forms as this one is networked: with network 1 on managed networking, with none on host-managed
        networking. The replay's tenant 1 pass, where it runs, writes the networks it declares before the baseline's
        step 2, so those count as the formed edge's too. Today the pass runs only on host-managed networking and writes
        every network sent with no tenant, which step 2 leaves in tenant 1, so there this check cannot refuse; it guards
        a change in what the pass sends.
        """
        formed = set(self._pass_networks) if self._forms_host_managed() else {FORMATION_NETWORK_ID}
        return self.replay.refusals_on(formed)

    def _forms_host_managed(self):
        """Whether the edge forms again on host-managed networking: its document has no managed interfaces and only HOST networks."""
        networks = self.document.get("frontend_networks") or []
        return not self.document.get("managed_interfaces") and all((network.get("addresses") or {}).get("type") == "HOST" for network in networks)

    def _first_network_reason(self):
        """Why the replay would fail after the destroy: it creates a tenant on a host-managed edge but would run no tenant 1
        pass, which first_pass decides as the replay does; None otherwise. ignore_drift does not waive it.

        The edge forms again with no frontend network, so the replay writes tenant 1's networks, or every listed network
        when tenant 1 holds none, before the baseline's create, which step 2 otherwise refuses; with none listed it has
        nothing to write. With Terraform owning network the inventory can list none, so the remedy starts with taking
        network back.
        """
        if not self._forms_host_managed():
            return None
        built = self.replay.names
        if not built.creates or self._first_pass:
            return None
        created = f"tenant{'' if len(built.creates) == 1 else 's'} {listed(built.creates)}"
        opening = (
            f"the replay would create {created} on the newly formed edge, which like this edge is host-managed and forms with no "
            "frontend network, but the inventory lists no network for a tenant that stays, so the baseline's step 2 would refuse "
            "the create after the destroy. "
        )
        listing = "list the edge's HOST network under a tenant in qumulo_tenants, or in qumulo_network.frontend_networks"
        if "network" in self.params["terraform_owned_areas"]:
            return opening + (
                "Terraform owns network by qumulo_terraform_owned_areas, whose ownership check refuses qumulo_network and a "
                f"networks key under a tenant, so take network out of qumulo_terraform_owned_areas for the rebuild and {listing}; "
                "when network goes back into qumulo_terraform_owned_areas, take that listing out in the same change"
            )
        return opening + listing[0].upper() + listing[1:]

    def _management_network_reason(self):
        """Why the baseline after the tenant 1 pass would refuse after the destroy, unable to tell which network this play
        reaches the edge on; None otherwise. With no create the baseline runs one tenant and judges no management network.

        qumulo_management_network must name networks the pass writes, since step 2 judges the first create against the
        document the pass leaves. Without it, a pass of two or more HOST networks leaves step 2 no way to place the play's
        address among them, so the preflight infers the network from the old edge, the one that carries the play's address
        there, and refuses only when it cannot.
        """
        creates = self.replay.names.creates
        if not self._forms_host_managed() or not creates or not self._pass_networks:
            return None
        written = self._pass_networks
        created = f"tenant{'' if len(creates) == 1 else 's'} {listed(creates)}"
        writes = _networks(written)
        remedy = "Set qumulo_management_network to the id of the network qumulo_api_host is on"
        declared = self.params["management_network"]
        if declared is not None and not declared:
            return (
                "qumulo_management_network is declared with no network, which the baseline's step 2 would refuse at the "
                f"create after the destroy. {remedy}, or leave it unset"
            )
        unlisted = [network_id for network_id in declared or [] if network_id not in self._listed_networks]
        if unlisted:
            opening = (
                f"qumulo_management_network names {_networks(unlisted)}, which the inventory lists for no tenant that stays, "
                f"and the replay's tenant 1 pass writes only {writes} before it creates {created}, so the baseline's step 2 "
                f"could not find the network this play reaches the edge on and would refuse the create after the destroy. "
            )
            lacking = [network_id for network_id in unlisted if network_id not in self._titles]
            if lacking:
                return opening + (
                    f"This edge does not hold {_networks(lacking)} either, so the play does not reach it there. Set "
                    "qumulo_management_network to the id the inventory gives the network qumulo_api_host is on, or leave it "
                    "unset for the preflight to find that network on this edge"
                )
            # The inventory gives this edge's network no id, which the variable unset would show as a play on a network
            # the pass does not write: the same ways through the networks it writes apply.
            return opening + self._unwritten_remedy(unlisted, written)
        later = [network_id for network_id in declared or [] if network_id not in written]
        if later:
            found = _networks(later)
            return (
                f"qumulo_management_network names {found}, but the replay's tenant 1 pass writes only {writes} before it "
                f"creates {created}, and the baseline's step 3 adds {found} only after that create, so the baseline's step 2 "
                f"would refuse the create after the destroy. {self._unwritten_remedy(later, written, declared=True)}"
            )
        # A one-network pass leaves step 2 its one HOST network to place the play's host address on, which keeps the play
        # only where this edge carries it there; with one HOST network here (#567's own form) nothing tells otherwise.
        one = len(written) < 2
        if one and len(host_networks(canonical_document(self.document))) < 2:
            return None
        inference = self._inferred_management
        # Step 2 trusts a declared network, but where this edge puts the play on one the pass does not write, 3a cuts it
        # off whatever the variable names. Unless the inventory lists that network under its own id, the declaration
        # may be the play's network under the inventory's id, so it passes; so does a name the status places on a
        # written network too, on which the replay's connection can reach the new edge.
        if declared and inference.unwritten and not inference.placed_written and set(inference.unwritten) <= set(self._listed_networks):
            remedy = self._unwritten_remedy(inference.unwritten, written, renumbered=False, contradicted=True)
            return (
                f"qumulo_management_network names {_networks(declared)}, but {self._unwritten_opening(inference, created)}, so the "
                f"replay would lose its connection at step 3a, after the destroy. {remedy}"
            )
        if declared:
            if inference.networks is not None and sorted(declared) != inference.networks:
                self.module.warn(
                    f"qumulo_management_network names {_networks(declared)}, but the play reaches the old edge on "
                    f"{_networks(inference.networks)}; the replay uses qumulo_management_network"
                )
            return None
        if inference.networks is not None:
            return None
        if inference.unwritten:
            opening = self._unwritten_opening(inference, created)
            return f"{opening}, so the baseline's step 2 would refuse the create after the destroy. {self._unwritten_remedy(inference.unwritten, written)}"
        if one:
            # Issue #567's shape (i): the rebuild finishes where the play is on the written network, which only a written
            # network this edge holds can be; for one it lacks, step 2 refuses with no network status for it.
            if inference.untold is not None and written[0] in inference.untold[1]:
                self.unconfirmed.append(_unplaced_play(inference.untold, written))
            return None
        return (
            f"the replay's tenant 1 pass would write {writes} into tenant 1 on the newly formed edge before it creates "
            f"{created}, and with more than one HOST network the baseline's step 2 cannot tell which one this play reaches the "
            f"edge on, nor can the preflight tell from this edge, since {inference.why}, so step 2 would refuse the create "
            f"after the destroy. {remedy}"
        )

    def _unwritten_opening(self, inference, created):
        """Where the play reaches this edge, by inference, on networks the tenant 1 pass does not write before it creates
        created, worded for a refusal."""
        found = _networks(inference.unwritten)
        serving = " or ".join(continuity.rest_switches(self.params["cluster_port"], self.client.params["api_port"]))
        if inference.by_switches and len(inference.unwritten) > 1:
            neither = "neither" if len(inference.unwritten) == 2 else "none"
            return (
                f"the play reaches this edge on one of {found}, this edge's HOST networks in a tenant with {serving} on, {neither} of which the "
                f"replay's tenant 1 pass writes before it creates {created}"
            )
        only = f", this edge's only HOST network in a tenant with {serving} on" if inference.by_switches else ""
        return f"the play reaches this edge on {found}{only}, which the replay's tenant 1 pass does not write before it creates {created}"

    def _unwritten_remedy(self, found, written, declared=False, renumbered=True, contradicted=False):
        """What the refusal of a play on found, networks the tenant 1 pass does not write, offers, for written, the ones it
        writes: only the ways that keep the play's connection, by what this edge does with each written network (issue
        #567). The guard, the preflight and the drain run at qumulo_api_host, so reaching this edge on a written network
        works only where this edge serves the play's REST there: on one tenant, or in a tenant with the switch on. Where
        it holds them in tenants with the switch off, or in no tenant beside two or more, the play needs this edge
        changed first, or the `networks: []` way, which the troubleshooting row gives, keeping the play on its own
        network. Where it lacks them all, only the inventory can change. Where this edge's tenant 1 holds the play's
        network, listing it there needs no route. declared says that qumulo_management_network names found, and
        renumbered that the inventory may list found under other ids, which the remedy then offers to name. contradicted
        says that qumulo_management_network names a written network, so the listing way also says to name found.

        A remedy tells the operator what to write in the inventory, so it names each tenant as the inventory does once
        its renames apply, giving this edge's name beside it the first time where the two differ."""
        holders, tenants = self._holders, tenant_entries(self.client)
        served = [w for w in written if w in self._titles and w not in self._backend and (len(tenants) < 2 or holders.get(w, (None, False))[1])]
        off = [w for w in written if w in holders and w not in served]
        unbound = [w for w in written if w in self._titles and w not in holders and w not in served]
        has_first = any(entry["id"] == FORMATION_TENANT_ID for entry in tenants)
        on_first = has_first and all(holders.get(network_id, (None,))[0] == FORMATION_TENANT_ID for network_id in found)
        others = sorted({holders[network_id][0] for network_id in found if network_id in holders} - {FORMATION_TENANT_ID})
        play, one, back = _networks(found), len(found) == 1, "it" if len(written) == 1 else "them"
        renumber = (
            f"if the inventory lists {play if one else f'the one of {play} qumulo_api_host is on'} under another id, set qumulo_management_network to that id"
        )
        needs = continuity.rest_switches(self.params["cluster_port"], self.client.params["api_port"])
        switches = " and ".join(needs)
        listing = f"list {play} under {self._tenant_named(FORMATION_TENANT_ID)}, which holds {'it' if one else 'them'} on this edge" if has_first else ""
        # Tenant 1 forms with its switches on, so only one the inventory turns off needs turning on again.
        first_switches = self._inventory_switches.get(self._renamed[FORMATION_TENANT_ID], {}) if has_first else {}
        if listing and any(first_switches.get(switch) is False for switch in needs):
            listing += f", with {switches} on"
        if listing and contradicted and one:
            listing += f", and set qumulo_management_network to [{found[0]}]"
        play_tenant = self._play_tenant(found[0], others[0], needs) if one and others else "that network's tenant"
        empty_way = (
            f"the row for this message in docs/reference/troubleshooting.md gives a way that keeps the play on {play if one else 'the network it is on'}, "
            f"at the cost of moving {_networks(written)} to {play_tenant} until a later run moves {back} back"
        )
        if served:
            moved = f"set qumulo_api_host to an address on {_on(served)} for the rebuild and qumulo_management_network to " + (
                f"[{served[0]}]" if len(served) == 1 else "that network's id"
            )
            if declared:
                text = f"Name the network of tenant 1 that qumulo_api_host is on, or, if the play reaches the edge on {play}, {moved}"
            else:
                text = f"S{moved[1:]}" + (f", or, {renumber}" if renumbered else "")
            if on_first:
                return f"{text}; or {listing}"
            if others:
                return (
                    f"{text}. Where the controller has no route to {_networks(served)}, the row for this message in "
                    f"docs/reference/troubleshooting.md gives another way, which moves {_networks(written)} to {play_tenant} until a later run "
                    f"moves {back} back"
                )
            return text
        if off or unbound:
            ways = off or unbound
            moved = f"set qumulo_api_host to an address on {_on(ways)} and qumulo_management_network to " + (
                f"[{ways[0]}]" if len(ways) == 1 else "that network's id"
            )
            value = f"[{found[0]}]" if one else f"the one of {play} qumulo_api_host is on"
            it = "it" if len(ways) == 1 else "them"
            setting = " and ".join(f"{switch}: true" for switch in needs)
            kept = f"keep {'it' if len(needs) == 1 else 'them'} on for the rebuild, and {moved}."
            # A run that does not list the play's network removes it, which step 2 refuses, so the run lists it where
            # this edge holds it; the rebuild's inventory stays as it is.
            for_the_run = self._listed_for_the_run(found[0]) if one and found[0] not in self._listed_networks else None
            for_that_run = f", listing {play} under {for_the_run[1]} for that run" if for_the_run else ""
            naming = f"qumulo_management_network{': ' if one else ' set to '}{value}{for_that_run}"
            # After a list of switches, a third "and" would read as one more switch.
            sets_naming = f", and sets qumulo_management_network to {value}{for_that_run}"
            names, firsts = self._switched_by_the_run(ways, found, needs, now=bool(off), for_the_run=for_the_run and for_the_run[0])
            many = len(firsts) > 1
            choose = ", for the network you choose" if many else ""
            keyed, keys = self._tenant_keys(ways, switches)
            rebuild = moved.replace(" and q", " for the rebuild and q", 1)
            ids = {name: tenant_id for tenant_id, name in self._renamed.items()}

            def label(name):
                # The tenant key gives tenant 1's name on this edge beside it already.
                return self._tenant_named(ids[name]) if name in ids and not (keyed and ids[name] == FORMATION_TENANT_ID) else name

            def either_and(words):
                # The run turns on one tenant of firsts, for the network the play moves to, and each of the others.
                chosen = [words(name) for name in firsts]
                return " and ".join(([_either(chosen)] if chosen else []) + [words(name) for name in names if name not in firsts])

            if off:
                holding = sorted({holders[w][0] for w in off})
                held_by = {self._renamed[tenant_id] for tenant_id in holding}
                labels = listed(sorted(self._tenant_named(tenant_id) for tenant_id in holding))
                many_holders = len(holding) > 1
                why = f"this edge's tenant{'s' if many_holders else ''} {labels} {'hold' if many_holders else 'holds'} {it} with {switches} off"

                def turned(name):
                    # A tenant other than a holder: the run turns it on, since the inventory lists a network under it.
                    if name in held_by:
                        return name
                    under = [w for w in ways if self._listed_under.get(w) == name] + [n for n in found if self._listed_under.get(n) == name]
                    return f"{label(name)}, the tenant the inventory lists {_networks(under)} under," if under else label(name)

                if names:
                    turn = either_and(turned).replace(",,", ",")
                    if keyed:
                        kept = kept.replace(" for the rebuild,", f" for the rebuild, with {keys} kept or dropped,", 1)
                    sets = f"{keyed}, sets" if keyed else "sets"
                    first_run = (
                        f"Turn {switches} on for {turn} on this edge first{choose}, with a baseline run that {sets} {setting} on "
                        f"{either_and(str)}{sets_naming}; {kept}"
                    )
                elif keyed:
                    first_run = f"Run a baseline on this edge first that {keyed} and {naming}; then, with {keys} kept or dropped, {rebuild}."
                else:
                    first_run = f"Run the baseline on this edge first, of the inventory as it stands and {naming}; then {rebuild}."
            else:
                why = f"this edge holds {it} in no tenant, and with two or more tenants REST listens only on the networks of a tenant that turns it on"
                if names:
                    # Bound with the switch off, the network carries no REST, and the rebuild from it cannot connect.
                    if keyed:
                        kept = kept.replace(" for the rebuild,", f" for the rebuild, with {keys} kept or dropped,", 1)
                    sets = f"{keyed}, sets" if keyed else "sets"
                    first_run = f"Bind {it} first{choose}, with a baseline run on this edge that {sets} {setting} on {either_and(label)}{sets_naming}; {kept}"
                elif keyed:
                    first_run = f"Bind {it} first, with a baseline run on this edge that {keyed} and {naming}; then, with {keys} kept or dropped, {rebuild}."
                else:
                    first_run = f"Bind {it} first, with a baseline run on this edge of the inventory as it stands and {naming}; then {rebuild}."
            if not names:
                unless = ""
            elif len(names) > 1:
                unless = f", or the REST of {_either(names)} is to stay off"
            else:
                unless = f", or {names[0]}'s REST is to stay off"
            text = f"Nor can this play reach this edge on {_networks(ways)}, which the pass writes, since {why}. {first_run}"
            if on_first:
                return f"{text} Where the controller has no route to {_networks(ways)}{unless}, {listing.replace(', which', ' instead, which')}"
            if others:
                return f"{text} Where the controller has no route to {_networks(ways)}{unless}, {empty_way}"
            return text
        ids = [str(network_id) for network_id in written]
        if len(ids) == 1:
            lacks = f"This edge does not hold network {ids[0]}"
        elif len(ids) == 2:
            lacks = f"This edge holds neither network {ids[0]} nor network {ids[1]}"
        else:
            lacks = f"This edge holds none of {_networks(written)}"
        otherwise = listing if on_first else empty_way
        if declared or not renumbered:  # the inventory's id for the play's network is known already
            return f"{lacks}, which the pass writes, so this play cannot reach it there. {otherwise[0].upper()}{otherwise[1:]}"
        return f"{lacks}, which the pass writes, so this play cannot reach it there. {renumber[0].upper()}{renumber[1:]}; otherwise {otherwise}"

    def _tenant_keys(self, networks, switches):
        """(The clause of a way's baseline run on this edge that gives each of networks that the inventory lists in
        qumulo_network.frontend_networks with no tenant a tenant key, and its words for those keys), or ("", "") where it
        lists none so. A baseline run sends such an entry as it is, which leaves the network in no tenant, or in the
        tenant that holds it here. The key names this edge's tenant 1, which holds the network on the new edge too, since
        the tenant 1 pass writes it there, so the key may stay for the rebuild; a network tenant 1 holds here needs none.
        Where the inventory declares tenant 1 absent, it names none."""
        held_by_first = {network_id for network_id, (tenant_id, _serves_rest) in self._holders.items() if tenant_id == FORMATION_TENANT_ID}
        flat = [network_id for network_id in networks if self._listed_under.get(network_id) is None and network_id not in held_by_first]
        if not flat:
            return "", ""
        one = len(flat) == 1
        entries = f"{'its' if one else 'their'} qumulo_network.frontend_networks entr{'y' if one else 'ies'}"
        keys = "that `tenant` key" if one else "those `tenant` keys"
        first = self._kept_first
        if first is None:
            return f"gives {_networks(flat)} a `tenant` that the inventory keeps, with {switches} on, in {entries}", keys
        edge = next(entry["name"] for entry in tenant_entries(self.client) if entry["id"] == FORMATION_TENANT_ID)
        named = "" if edge == first else f" ({edge} on this edge)"
        return f"gives {_networks(flat)} `tenant: {first}`{named} in {entries}", keys

    @cached_property
    def _listed_under(self):
        """Each network id the inventory lists to the tenant it lists it under; None for one in
        qumulo_network.frontend_networks with no tenant."""
        return {listing.item["id"]: listing.tenant for listing in self.replay.listings}

    @cached_property
    def _kept_first(self):
        """This edge's tenant 1 as the inventory names it once its renames apply; None where it declares it absent."""
        first = self._renamed[FORMATION_TENANT_ID]
        return None if first in self._absent else first

    @cached_property
    def _inventory_switches(self):
        """Each tenant the inventory keeps, by name, to its entry as tenancy_plan's argument spec reads it, which converts
        a switch given as a string such as "false"; a switch the entry leaves unset reads as None."""
        return {entry["name"]: entry for entry in self.tenancy_plan_reads[0] if entry.get("state", "present") == "present"}

    @cached_property
    def _absent(self):
        """The names of the tenants the inventory declares absent."""
        return {entry["name"] for entry in self.params["tenants"] if entry.get("state", "present") == "absent"}

    def _play_tenant(self, network_id, holder, needs):
        """The tenant the `networks: []` way moves every network to, beside network_id, the play's, worded for a remedy:
        holder, this edge's tenant that holds the play's network; where the inventory declares it absent, the tenant the
        inventory lists the play's network under, or, where it lists it under none, any tenant other than tenant 1 that
        it keeps. The tenant needs the switches of needs on, which the remedy says where the inventory does not set them,
        since the replay creates the tenant, and a tenant created with a switch unset has it off."""
        switches = " and ".join(needs)
        if self._renamed[holder] not in self._absent:
            name, label = self._renamed[holder], self._tenant_named(holder)
        elif self._listed_under.get(network_id) is not None:
            name = label = self._listed_under[network_id]
        else:
            return f"a tenant other than tenant 1 that the inventory keeps, with {switches} on,"
        return label if all(self._inventory_switches.get(name, {}).get(switch) is True for switch in needs) else f"{label}, with {switches} on,"

    def _listed_for_the_run(self, network_id):
        """(The name of the tenant a way's baseline run lists network_id, the play's, which the inventory does not list,
        under, and that name worded for a remedy): the tenant that holds it here, or, where the inventory declares that
        one absent, tenant 1; None where it declares both absent."""
        holder = self._holders.get(network_id, (FORMATION_TENANT_ID,))[0]
        for tenant_id in (holder, FORMATION_TENANT_ID):
            if self._renamed[tenant_id] not in self._absent:
                return self._renamed[tenant_id], self._tenant_named(tenant_id)
        return None

    def _switched_by_the_run(self, ways, found, needs, now, for_the_run=None):
        """(The names of the tenants a way's baseline run on this edge must turn a switch of needs on for, sorted, and
        those of them it turns on for one of ways, the networks the pass writes, to carry the rebuild's REST).

        The run binds each of ways to the tenant the inventory lists it under, and one it lists with no tenant to this
        edge's tenant 1, by the key _tenant_keys gives it or as tenant 1 holds it here, where the rebuild's tenant 1 pass
        writes it too; and it binds
        found, the play's networks, which it is named by, to the tenants the inventory lists them under, or for_the_run, the
        tenant it lists the play's network under where the inventory does not. A tenant the run
        leaves with a switch off carries no REST, so the rebuild from ways cannot connect, or step 2 refuses the run for
        the play's network. The run leaves a switch as the inventory's entry sets it, or as this edge's tenant has it where
        the entry leaves it unset; a tenant this edge lacks counts as off, since turning the switch on works either way.
        now also names a tenant this edge has with the switch off, which the run turns on. The rebuild's replay creates
        every tenant but tenant 1, so for the tenants ways are bound to, an unset switch on any other tenant counts as
        off too: the run sets it on, and the rebuild keeps it on."""
        edge = {self._renamed[entry["id"]]: entry for entry in tenant_entries(self.client)}
        entries = self._inventory_switches

        def run_tenant(network_id):
            return self._listed_under.get(network_id) or self._kept_first

        def left_off(name):
            if name not in entries:
                return False  # deleted by the run, which a holder of a network listed elsewhere can be
            for switch in needs:
                on = entries[name].get(switch)
                if now and name in edge and edge[name].get(switch) is False:
                    return True
                if on is None:
                    on = name in edge and edge[name].get(switch) is not False
                if not on:
                    return True
            return False

        first = self._renamed[FORMATION_TENANT_ID]

        def left_off_for_the_rebuild(name):
            # The replay creates every tenant but tenant 1, and one it creates with a switch unset has it off.
            return left_off(name) or (name in entries and name != first and any(entries[name].get(switch) is None for switch in needs))

        firsts = sorted({name for name in map(run_tenant, ways) if name is not None and left_off_for_the_rebuild(name)})
        plays = {self._listed_under[network_id] for network_id in found if self._listed_under.get(network_id)} | ({for_the_run} if for_the_run else set())
        return sorted({*firsts, *(name for name in plays if left_off(name))}), firsts

    def _replayed_step_2_reason(self):
        """Why the replay's step 2 would refuse after the destroy, judged by step 2 itself, tenancy_plan's plan, on what
        the replay runs it with, on an edge that forms host-managed again; None otherwise.

        Where the tenant 1 pass runs, the replay runs step 2 twice: in the pass, on the edge as it forms, and in the
        baseline, on the edge as the pass leaves it, which holds only the networks the pass writes, in tenant 1. Where it
        runs none, which here is a replay that creates no tenant, the baseline runs it once, on the edge as it forms.
        Each run takes the inventory's variables, as tenancy_plan's argument spec reads them, and the management network
        the replay passes. The new edge's network status, which step 2 needs to place the play's address on a HOST
        network, can only be taken from this edge, so it is read here where step 2's continuity rule would need it; a run
        with no create judges one tenant and needs none.
        """
        if not self._forms_host_managed():
            return None
        params = self.params
        management = self._management_network()
        common = step_2_common(params, self.client.params, management)
        tenants, network_option = self.tenancy_plan_reads
        inventory = {**{key: params[key] for key in BASELINE_INVENTORY}, "tenants": tenants, "network": network_option}
        # Step 3's drop of qumulo_api_host_after is judged against this edge's ranges, which the newly formed edge's
        # document lacks, and its remedy names only the networks on the cluster at step 3, the pass's (#630).
        edge = canonical_document(self.document)
        if not self._first_pass:
            baseline = {**common, **inventory, "cluster": formed_cluster()}
            return step_2_reason("baseline", "the newly formed edge", baseline, self._after_status(baseline), drop_document=edge)
        pass_params = {**common, **pass_overrides(self._passed, management), "cluster": formed_cluster()}
        # A refusal that names qumulo_network.frontend_networks[i] counts in the pass's list, which first_pass filters and
        # orders, not the inventory's; the role always owns networks, so none comes from it.
        reason = step_2_reason("tenant 1 pass", "the newly formed edge", pass_params)
        if reason:
            return reason
        after = self._pass_after
        status, shown = self._status_stand_in(management, after["network"], self.client.params["api_host"])
        first = after["tenants"][0]
        judged_on = f"the newly formed edge as the tenant 1 pass leaves it, with {_networks(first['networks'])} in tenant {first['name']}{shown}"
        baseline = {**common, **inventory, "cluster": {**after, **status}}
        self._unplaced_after(baseline)
        return step_2_reason("baseline", judged_on, baseline, self._after_status(baseline), drop_document=edge, pass_networks=self._pass_networks)

    @cached_property
    def _passed(self):
        """The tenant 1 pass's tenants and network, as tenancy_plan's argument spec reads them."""
        return dict(zip(("tenants", "network"), as_tenancy_plan_reads(self._first_pass["tenants"], self._first_pass["network"])))

    @cached_property
    def _pass_after(self):
        """plan's cluster option for the newly formed edge as the tenant 1 pass leaves it, with no network status."""
        return formed_cluster(self._passed, self.params["owned_parts"])

    def _pass_model(self):
        """The edge the baseline's step 2 is judged on after the tenant 1 pass, as {tenants, network}, the two reads of it
        that the role's report keeps from the real edge; None where no pass runs. The role records it, so that a rebuild
        can compare the two (#569). Without networks owned the pass's own step 2 refuses, and leaves no such edge."""
        if not self._forms_host_managed() or not self._first_pass or "networks" not in self.params["owned_parts"]:
            return None
        return {"tenants": self._pass_after["tenants"], "network": self._pass_after["network"]}

    def _unplaced_after(self, baseline):
        """Warn where step 3 moves the play to a qumulo_api_host_after other than qumulo_api_host's own address, after a
        pass of one network, and this edge's network status shows it as a host address of the edge that it cannot place
        among this edge's HOST networks and that no range here or in step 3's document holds: issue #567's shape (ii).
        The status stands in for the new edge's and places it on the pass's network, which keeps the play only where the
        address is there. baseline is plan's options for the baseline's step 2 after the pass."""
        after, document = self.params["api_host_after"], canonical_document(self.document)
        if not after or len(self._pass_networks) != 1 or len(host_networks(document)) < 2:
            return
        step_3 = step_3_plan(baseline)
        moved = step_3 and connection_after_step_3(baseline["api_host"], after, baseline["management_network"], step_3)
        if not moved or moved.same:
            return
        unheld = [
            address for address in continuity.api_host_addresses(after) if holding(document, address) is None and holding(step_3.planned, address) is None
        ]
        untold = _host_untold(self._status, document, unheld) if unheld and isinstance(self._status, list) else None
        if untold is None:
            return
        (written,) = self._pass_networks
        address, hosts = untold
        floating = next((item["floating_ip_ranges"] for item in step_3.planned["frontend_networks"] if item["id"] == written), [])
        giving = "" if floating else f", giving network {written} a floating range that holds it, with a netmask"
        self.unconfirmed.append(
            f"qumulo_api_host_after, {after if address == after else f'{after} ({address})'}, is the host's own address by this edge's "
            f"network status, which no range of this edge's network document or of step 3's holds, and this edge holds HOST "
            f"{_networks(hosts)}, so the preflight cannot tell which carries it and judged it on network {written}, the network the "
            f"replay's tenant 1 pass writes; on {_on([network_id for network_id in hosts if network_id != written])} the replay could "
            f"lose its connection at step 3, after the destroy. Set qumulo_api_host_after to an address in the floating range of "
            f"network {written}{giving}, or leave it unset where step 3 keeps qumulo_api_host"
        )

    def _formed_step_3_reason(self):
        """Why the baseline's step 2 would refuse step 3's document after the destroy, on an edge that forms again on
        managed networking, judged by step 2's own stages up to that document on the newly formed edge; None otherwise.

        Those stages make the interface refusals, such as a VLAN two tenants share, which read the edge's interfaces, so
        they are judged only where this edge has managed interfaces, whose layout the newly formed edge's model takes.
        Of the continuity verdicts after them, only those on writes that leave one tenant are judged here, with
        qumulo_allow_management_disruption off as on host-managed networking; the others need the new edge's addresses,
        which only the replay has.
        """
        if self._forms_host_managed() or not self.document.get("managed_interfaces"):
            return None
        params = self.params
        tenants, network_option = self.tenancy_plan_reads
        inventory = {**{key: params[key] for key in BASELINE_INVENTORY}, "tenants": tenants, "network": network_option}
        common = step_2_common(params, self.client.params, self._management_network())
        baseline = {**common, **inventory, "cluster": formed_cluster(formed=self._formed_document())}
        judged_on = f"the newly formed edge, which holds network {FORMATION_NETWORK_ID} on DHCP alone"
        refusals = refusals_through_step_3(baseline)
        if refusals:
            return findings_reason("baseline", judged_on, refusals, [], params["api_host_after"])
        return findings_reason("baseline", judged_on, *one_tenant_findings(baseline), params["api_host_after"])

    def _formed_document(self):
        """The model of the canonical network document this edge forms with again on managed networking: network 1 on
        DHCP, on the frontend bond alone, and no VLAN. The formed edge's backend bond is not known before it forms, so the
        model leaves it empty; it misses a network the edge forms with there, which tenant 1 would hold, and on which
        step 2 then refuses a second tenant's create (G-TENANT-BACKEND). The bonds' other keys are this edge's, since it
        forms on the same interfaces; no refusal of step 2 reads them."""
        interfaces = {**canonical_document(self.document)["managed_interfaces"], "frontend_vlans": []}
        interfaces["frontend_bond_config"] = {**(interfaces.get("frontend_bond_config") or {}), "networks": [FORMATION_NETWORK_ID]}
        if interfaces.get("backend_bond_config"):
            interfaces["backend_bond_config"] = {**interfaces["backend_bond_config"], "networks": []}
        return {"managed_interfaces": interfaces, "frontend_networks": [_formed_network()]}

    def _after_status(self, baseline):
        """The new edge's network status for placing qumulo_api_host_after on the document step 3 leaves, where the
        baseline's network step moves the play there, as plan's after_status, and its words for a refusal; None where
        the play stays on qumulo_api_host. baseline is plan's options for the baseline's step 2.

        tenancy_plan's connection_after_step_3 says whether step 3 moves the play, and which management network carries
        over to the new address.
        """
        step_3 = step_3_plan(baseline)
        moved = connection_after_step_3(baseline["api_host"], baseline["api_host_after"], baseline["management_network"], step_3)
        if moved is None:
            return None
        return self._status_stand_in(moved.declared, step_3.in_force, moved.api_host, current=baseline["cluster"]["network"])

    def _status_stand_in(self, management, document, api_host, current=None):
        """The network status the baseline's step 2 gets on the new edge for placing api_host on document, the network
        document in force after the write, in plan's cluster option's status keys, and its words for a refusal: this
        edge's, read only where step 2's continuity rule would need it. current is the new edge's network_info document
        when step 2 reads it, which status places an address on; document when unset.

        This edge's status says nothing of a HOST network it does not hold, such as the one the pass writes on an edge
        that holds no frontend network, so where status would place api_host on such a network the new edge's counts
        as unavailable, unread: the HOST network whose floating range holds an address, or, for an address no range
        holds, any HOST network of current, which status chooses among. A HOST network unrelated to api_host does not
        count. A status read that fails counts as unavailable too.
        """
        addresses = [] if management is not None else continuity.api_host_addresses(api_host)
        declared = None if management is None else frozenset(management)
        if not continuity.status_needed(declared, document, addresses):
            return {}, ""
        held = {item["id"] for item in self.document.get("frontend_networks") or []}
        placing = set()
        for address in addresses:
            holder = holding(document, address)
            if holder is None:
                placing.update(host_networks(current or document))
            elif holder["type"] == "HOST":
                placing.add(holder["id"])
        missing = sorted(placing - held)
        if missing:
            return (
                {"status_unavailable": f"this edge does not hold {_networks(missing)}"},
                f", and with no network status for the new edge, since this edge does not hold {_networks(missing)}",
            )
        status = self._status
        if isinstance(status, QumuloError):
            return {
                "status_unavailable": f"the read failed: {status}"
            }, f", and with this edge's network status, whose read failed ({status}), taken for the new edge's as unavailable"
        if isinstance(status, continuity.Unavailable):
            return {"status_unavailable": status.reason}, ", and with this edge's network status, which is unavailable, taken for the new edge's"
        return {"status": status}, ", and with this edge's network status taken for the new edge's"

    @cached_property
    def _status(self):
        """This edge's network status, read once: the answer, an Unavailable, or the QumuloError of a read that failed."""
        try:
            return read_status(self.client)
        except QumuloError as e:
            return e

    def _management_network(self):
        """The management network the replay gives its tenant 1 pass and baseline: qumulo_management_network when set,
        else the one inferred from this edge when the pass writes two or more networks, else None."""
        if self.params["management_network"] is not None:
            return sorted(self.params["management_network"])
        if not self._forms_host_managed() or not self.replay.names.creates or len(self._pass_networks) < 2:
            return None
        return self._inferred_management.networks

    @cached_property
    def _inferred_management(self):
        """The ids of this edge's networks that carry the play's address, as the continuity rule places it, or why it
        cannot place them, or the ids it found that the tenant 1 pass does not write.

        The rule places an address on a network whose ranges hold it, a HOST network's floating range among them, or,
        from the network status, on the document's one HOST network; with two HOST networks and the host's own address it
        cannot tell. Then, on an edge of two or more tenants, where REST listens only on the networks of a tenant that
        turns it on (docs/explanation/multitenancy.md), the play is on one of the HOST networks such a tenant holds: one
        such network is the play's; with two or more, none of which the pass writes, the play is on one the pass does not
        write. A HOST network the status shows served on no device carries nothing, as step 2 checks.
        """
        document = canonical_document(self.document)
        addresses = continuity.api_host_addresses(self.client.params["api_host"])
        status = self._status
        if isinstance(status, QumuloError):
            return Inference(None, f"this edge's network status read failed: {status}")
        found = continuity.management_network(None, document, status, addresses, current=document)
        if found.undetermined == continuity.NO_ADDRESS:
            return Inference(None, "qumulo_api_host resolves to no address")
        if found.undetermined == continuity.STATUS_UNAVAILABLE:
            return Inference(None, "this edge does not answer its network status")
        networks, by_switches = found.networks, False
        if found.undetermined is not None or not networks:
            untold = _host_untold(status, document, addresses)
            serving = None if untold is None else self._serving(untold[1])
            if serving is not None and len(serving) == 1:
                networks, by_switches = frozenset(serving), True
            elif serving and not set(serving) & set(self._pass_networks):
                return Inference(None, None, tuple(serving), True)
            else:
                return Inference(None, _uninferred(untold), untold=untold)
        off = continuity.hosts_on_device(networks, None, document, document, status)
        if off:
            return Inference(None, f"this edge's network status shows {_networks([item.network for item in off])} served on no device")
        inferred = sorted(networks)
        unwritten = tuple(network_id for network_id in inferred if network_id not in self._pass_networks)
        return Inference(None, None, unwritten, by_switches, placed_written=len(unwritten) < len(inferred)) if unwritten else Inference(inferred)

    @cached_property
    def _renamed(self):
        """Each of this edge's tenant ids to the tenant's name once the inventory's renames apply, as the drift names it."""
        return names_after_renames(self.params["tenants"], tenant_entries(self.client))

    def _tenant_named(self, tenant_id):
        """This edge's tenant tenant_id as a remedy names it first: the inventory's name, with this edge's beside it
        where the two differ, as in it-one (Default on this edge)."""
        name = self._renamed[tenant_id]
        edge = next(entry["name"] for entry in tenant_entries(self.client) if entry["id"] == tenant_id)
        return name if name == edge else f"{name} ({edge} on this edge)"

    def _serving(self, hosts):
        """The networks of hosts that a tenant of this edge holds with a switch the play's REST needs on, sorted; None on
        an edge of one tenant, where REST listens on every network."""
        if len(tenant_entries(self.client)) < 2:
            return None
        return sorted(network_id for network_id in hosts if self._holders.get(network_id, (None, False))[1])

    @cached_property
    def _holders(self):
        """Each network id a tenant of this edge holds, to (the tenant's id, whether it serves the play's REST): it has
        a switch on that continuity.rest_switches names for the play's port, either of the two where it names both. A
        tenant that gives no switch counts as having it on, so missing data never takes a network out."""
        needs = continuity.rest_switches(self.params["cluster_port"], self.client.params["api_port"])
        return {
            network_id: (entry["id"], any(entry.get(switch) is not False for switch in needs))
            for entry in tenant_entries(self.client)
            for network_id in entry.get("networks") or []
        }

    @cached_property
    def _first_pass(self):
        """What the replay's tenant 1 pass declares on the newly formed host-managed edge, as replay.yml asks for it."""
        formed = [{"id": FORMATION_TENANT_ID, "name": FORMATION_TENANT_NAME}]
        return first_pass(self.params["tenants"], formed, {"managed_interfaces": None, "frontend_networks": []}, self.params["network"])

    @cached_property
    def _listed_networks(self):
        """The ids of the networks the inventory lists for the tenants that stay, sorted. The baseline's step 3 writes them
        all, but its step 2 judges the creates against the document the tenant 1 pass leaves, so a management network must
        be one the pass writes; this tells an id no tenant lists from one step 3 adds only after the creates."""
        return sorted({listing.item["id"] for listing in self.replay.listings})

    @cached_property
    def _pass_networks(self):
        """The ids of the networks the tenant 1 pass writes on the newly formed host-managed edge, sorted; [] with no
        pass. The pass sends every network flat."""
        return sorted({item["id"] for item in (self._first_pass.get("network") or {}).get("frontend_networks") or []})

    def _host_managed_at_step_2(self):
        """Whether the newly formed edge is still host-managed when the baseline's step 2 judges the tenant networks: it
        forms so when this one is, unless the tenant 1 pass runs and writes managed interfaces the inventory declares."""
        if not self._forms_host_managed():
            return False
        return not ((self.params["network"] or {}).get("managed_interfaces") and self._first_pass)

    def _drift(self):
        client, params = self.client, self.params
        tenants = tenant_entries(client)
        names = names_after_renames(params["tenants"], tenants)
        drift = self._tenant_drift(tenants, names)
        live = {
            "smb_shares": (
                (names[share["tenant_id"]], share["share_name"])
                for share in client.get(SHARES).data["entries"]
                if not _factory_item(share, "share_name", FACTORY_SHARE)
            ),
            "nfs_exports": (
                (names[export["tenant_id"]], export["export_path"])
                for export in client.get(EXPORTS).data["entries"]
                if not _factory_item(export, "export_path", FACTORY_EXPORT)
            ),
            "quotas": (quota["path"] for quota in quota_statuses(client)),
            "snapshot_policies": (policy["policy_name"] for policy in client.get(POLICY_STATUSES).data["entries"]),
            "local_users": (user["name"] for user in client.get(USERS).data if user["name"] not in BUILT_IN_USERS),
            "local_groups": (group["name"] for group in client.get(GROUPS).data if group["name"] not in BUILT_IN_GROUPS),
            "portal_roots": self._live_spoke_roots(),
        }
        claimed = {"smb_shares": _claimed(self.replay.smb, self.replay.only), "nfs_exports": _claimed(self.replay.nfs, self.replay.only)}
        for area, items in live.items():
            key = _key(area)
            if area in claimed:
                declared_keys, absent_keys = claimed[area]
            else:
                absent_keys = {key(name) for name in params["declared_absent"].get(area) or []}  # declared_absent takes no portal_roots
                declared_keys = {key(name) for name in params[area]} - absent_keys
            for item in sorted(set(items), key=key):
                if key(item) in absent_keys or key(item) not in declared_keys:
                    drift.append({"area": area, **_named(area, item), "declared_absent": key(item) in absent_keys})
        # The hint goes first, after the drift reason's own sentences, since the network hints come last.
        self.hints[:0] = self._moved_root_hints()
        drift.extend(self._portal_type_drift())
        return drift

    def _moved_root_hints(self):
        """A sentence for each spoke root of the edge that the inventory does not declare and that may be a listed root
        the edge lacks, moved when a directory above it was renamed, by portal_spoke's rule (moved_roots) within each
        portal, which needs each listed root's hub root from portal_hub_roots. A listed root that any portal of the edge
        holds has not moved. A listed root with no hub root there, or one that is not a path, which the replay's
        baseline refuses, gets no hint."""
        listed_roots = {canonical_path(root) for root in self.params["portal_roots"]}
        hub_roots = {}
        for spoke_root, hub_root in self.params["portal_hub_roots"].items():
            try:
                hub_roots[canonical_path(spoke_root)] = canonical_path(hub_root)
            except QumuloError:
                continue
        lacking = sorted(listed_roots - set(self.spoke_roots))
        candidates = {}
        for spoke in self.spokes:
            for listed_root in lacking:
                if listed_root in hub_roots:
                    for moved in moved_roots(listed_root, hub_roots[listed_root], spoke["roots"], listed_roots):
                        candidates.setdefault(moved, []).append(listed_root)
        return [
            f"Portal root {moved} may be {' or '.join(was)}, which qumulo_portal.roots lists, moved when a directory above it was renamed: "
            "rename the directory back, or change every inventory path under the renamed directory, not only qumulo_portal.roots"
            for moved, was in sorted(candidates.items())
        ]

    def _portal_type_drift(self):
        """The type of the declared portal, the one holding a declared spoke root, when the replay would end it: the
        replay sets the declared type, so a type other than read_write that the inventory does not declare, a pause set
        by hand say, is lost as any undeclared state is. A read_write portal loses nothing to another declared type,
        which the rebuilt edge then comes back in.

        A portal PAUSING or SUSPENDING is judged by the type it is moving to, as portal_hub judges it; it reads its old
        type, or read_only, on the way. One QUIESCING is judged as it reads, since it reads read_only, the type it is
        moving to, within seconds.

        portal_pair's decommission makes the portal read-only before it deletes the spoke's side, so a rerun after a drain
        that stopped between the two finds it so. The hubs in drains_started are those whose drain an earlier predestroy
        run of this edge started, and a read-only portal to one of them is that drain's, not a type set by hand."""
        declared = self.params["portal_type"]
        roots = {canonical_path(root) for root in self.params["portal_roots"]}
        if declared is None or not roots:
            return []
        started = {uuid.lower() for uuid in self.params["drains_started"]}
        drift = []
        for spoke in self.spokes:
            judged = MOVING_TO[spoke["state"]] if spoke["state"] in PAUSING_OR_SUSPENDING else spoke["type"]
            if judged == READ_ONLY and spoke["hub_cluster_uuid"] in started:
                continue
            if judged not in (READ_WRITE, declared) and roots & {canonical_path(root["spoke_root"]) for root in spoke["roots"] if root["spoke_root"]}:
                drift.append({"area": "portal_type", "name": judged, "declared_absent": False})
        return drift

    def _tenant_drift(self, tenants, names):
        """The tenants the replay does not build again as the edge holds them, or that the inventory declares absent; the
        networks of the others that the replay does not bind to them again; and tenant 1 when the replay adds it.

        Tenant 1 comes back only under the name the replay gives the newly formed edge's tenant 1; another tenant comes
        back when the replay ends with a tenant of its name.
        """
        built = self.replay.names
        first, final = built.by_id[FORMATION_TENANT_ID], set(built.final())
        drift, kept = [], []
        for tenant in sorted(tenants, key=lambda tenant: names[tenant["id"]]):
            name, is_first = names[tenant["id"]], tenant["id"] == FORMATION_TENANT_ID
            absent = name in built.absent
            if not absent and (name == first if is_first else name in final):
                kept.append(tenant)
                continue
            if is_first and not absent:
                self.hints.append(self._first_tenant_hint(name, first))
            if not absent:
                self._vlan_hints(tenant.get("networks") or [])
            drift.append({"area": "tenants", "name": name, "declared_absent": absent})
        if first in final and FORMATION_TENANT_ID not in names and first not in names.values():
            drift.append({"area": "tenants", "name": first, "declared_absent": False, "added": True})
        # A network on the backend bond takes no tenant, though a cluster of one tenant shows it in its only tenant.
        held = {network_id for tenant in tenants for network_id in tenant.get("networks") or []} - self._backend
        drift.extend(self._binding_drift(kept, names, first))
        unlisted = self._unlisted(held)
        drift.extend({"area": "unbound_networks", "name": named_network(network_id, self._titles), "declared_absent": False} for network_id in unlisted)
        if self.replay.bindings is not None:
            if unlisted:
                self.hints.append(_unlisted_hint(unlisted, self._backend, self._titles, self._on_vlans))
        else:
            kept_held = {network_id for tenant in kept for network_id in tenant.get("networks") or []} - self._backend
            lost = sorted({*unlisted, *(kept_held - self._formed_networks)})
            if lost:
                # Where the first-network refusal applies, it gives the Terraform way out, and ignore_drift does not waive it.
                terraform = "network" in self.params["terraform_owned_areas"] and self._first_network_reason() is None
                self.hints.append(_none_listed_hint(lost, self._backend, self._titles, self._on_vlans, self._forms_host_managed(), terraform))
        drift.extend(self._unbound_drift(held, first))
        return drift

    @cached_property
    def _titles(self):
        """The edge's frontend networks, each id to its name."""
        return {network["id"]: network["name"] for network in self.document.get("frontend_networks") or []}

    @cached_property
    def _backend(self):
        """The ids of the networks on the edge's backend bond."""
        return backend_networks(self.document)

    @cached_property
    def _formed_networks(self):
        """The ids of the frontend networks the newly formed edge holds, which the replay keeps when the inventory lists no
        network: network 1 on managed networking, none on host-managed networking."""
        return frozenset() if self._forms_host_managed() else frozenset({FORMATION_NETWORK_ID})

    @cached_property
    def _kept_networks(self):
        """The ids of this edge's networks the rebuilt edge keeps: the listed ones, or with none listed the formed ones."""
        return self._formed_networks if self.replay.bindings is None else frozenset(self.replay.bindings)

    @cached_property
    def _on_vlans(self):
        """Each frontend network this edge carries on a VLAN, its id to the VLAN, on a run that owns interfaces, where
        listing it with that vlan_id under a tenant brings the VLAN back (Replay.derives_vlan); {} on any other run."""
        if not self.replay.plans_interfaces:
            return {}
        vlans = (self.document.get("managed_interfaces") or {}).get("frontend_vlans") or []
        return {network_id: vlan for vlan in vlans for network_id in self.replay.carried(vlan)}

    def _vlan_hints(self, network_ids):
        """The drift hint's sentence for each network of network_ids the rebuilt edge lacks that this edge carries on a VLAN."""
        self.hints.extend(
            _vlan_listing(network_id, self._on_vlans, self._titles)
            for network_id in sorted(set(network_ids) - self._kept_networks)
            if network_id in self._on_vlans
        )

    def _unlisted(self, held):
        """The ids of the networks the edge holds in no tenant, backend-bond ones among them, that the rebuilt edge lacks,
        sorted; held is the ids of the networks the edge's tenants hold off its backend bond.

        Once the inventory lists any network, step 3 writes only the listed networks, and a network is listed by its id,
        as the rebuilt edge takes its ids from the inventory, so one listed under another id is lost too. With none
        listed, the rebuilt edge keeps only the networks it forms with. A network in held is the binding drift's, or goes
        with a tenant that is itself drift.
        """
        kept = self._formed_networks if self.replay.bindings is None else self.replay.bindings
        return [network_id for network_id in sorted(self._titles) if network_id not in held and network_id not in kept]

    def _unbound_drift(self, held, first):
        """The networks the edge holds in no tenant, none of held, that the replay leaves in tenant 1, first.

        With networks listed, those are the ones the inventory lists with no tenant: step 3 leaves such a network in the
        tenant the newly formed edge or its tenant 1 pass gives it, or, with one tenant at step 3, in the only tenant. The
        refusal of a new network with no tenant has already failed the preflight for one the formed edge lacks on a replay
        of more than one tenant. With none listed, the replay keeps the formed edge's networks, which on managed
        networking is network 1, in tenant 1. The old edge's backend bond is left out here, though the formed edge's is
        not known (Replay.refusals_on), since a network on it takes no tenant on the old edge.
        """
        if self.replay.bindings is None:
            candidates = self._formed_networks
        else:
            candidates = {listing.item["id"] for listing in self.replay.listings if listing.flat is not None and listing.tenant is None}
        backend = self._backend | self.replay.backend
        return [
            {"area": "tenant_networks", "tenant": first, "name": named_network(network_id, self._titles), "declared_absent": False, "added": True}
            for network_id in sorted(candidates)
            if network_id in self._titles and network_id not in held | backend
        ]

    def _binding_drift(self, kept, names, first):
        """The networks of each kept tenant that the replay binds elsewhere, or does not keep.

        With no network in the inventory, the replay keeps only the newly formed edge's networks, all of them tenant 1's.
        One on the edge's backend bond is the unlisted drift's, as a network held in no tenant. With networks listed, one
        on the inventory's backend bond stays in the only tenant of a replay of one tenant at step 3, as a cluster of one
        tenant shows it there; with more it takes no tenant, so its tenant loses it.
        """
        bound = self.replay.bindings
        backend = self._backend | (self.replay.backend if bound is not None and self.replay.only is not None else frozenset())
        drift = []
        for tenant in kept:
            name = names[tenant["id"]]
            for network_id in sorted(tenant.get("networks") or []):
                if network_id in backend:
                    continue
                replayed = name == first and network_id in self._formed_networks if bound is None else bound.get(network_id) == name
                if not replayed:
                    named = named_network(network_id, self._titles)
                    drift.append({"area": "tenant_networks", "tenant": name, "name": named, "declared_absent": False})
                    titled = _titled(network_id, self._titles)
                    if bound is not None:
                        self._vlan_hints([network_id])
                    if bound is not None and network_id in self.replay.backend:
                        self.hints.append(
                            f"Network {titled} is on the backend bond of qumulo_network.managed_interfaces, where it takes no tenant: "
                            f"take it off backend_bond_config to keep it in tenant {name}, or set ignore_drift to rebuild with it on the bond"
                        )
        return drift

    def _first_tenant_hint(self, name, first):
        """Why tenant 1, name on the edge, comes back as first, and what in the inventory changes that."""
        if first != FORMATION_TENANT_NAME:
            return f"Tenant 1 is {name} on the edge, but the replay renames the newly formed edge's tenant 1, {FORMATION_TENANT_NAME}, to {first}"
        if name in self.replay.names.present:
            return (
                f"Tenant 1 is {name} on the edge, and a newly formed edge names it {FORMATION_TENANT_NAME}; add previous_name: "
                f"{FORMATION_TENANT_NAME} to qumulo_tenants' entry for {name}, so the replay renames it"
            )
        return (
            f"Tenant 1 is {name} on the edge, but the rebuilt edge's tenant 1 will be {first}: a newly formed edge names it "
            f"{FORMATION_TENANT_NAME}, and the replay renames it only for a qumulo_tenants entry with previous_name: "
            f"{FORMATION_TENANT_NAME}"
        )

    def _live_spoke_roots(self):
        """The spoke roots of every portal the edge holds, kept for the local data check."""
        self.spokes = PORTAL_INFO_SUBSETS["spokes"](self.client)["spokes"]
        self.spoke_roots = [root["spoke_root"] for spoke in self.spokes for root in spoke["roots"] if root["spoke_root"]]
        return self.spoke_roots

    @cached_property
    def _edge_networks(self):
        """This edge's frontend networks, canonical, each id to its network."""
        return {network["id"]: network for network in canonical_document(self.document)["frontend_networks"]}

    @cached_property
    def _replayed_networks(self):
        """Each network the rebuilt edge keeps, its id to (the inventory's listing of it, None with nothing listed; the
        network as step 3 leaves it, canonical). Step 3 merges a listing over the newly formed edge's network of its id,
        or over nothing, with network_config's merge_network; with nothing listed it sends no network, and the formed
        edge's networks stay as they form. The tenant 1 pass writes the same fields as step 3."""
        formed = {} if self._forms_host_managed() else {FORMATION_NETWORK_ID: _formed_network()}
        if self.replay.bindings is None:
            return {network_id: (None, network) for network_id, network in formed.items()}
        listings = [{key: value for key, value in listing.item.items() if key not in NOT_SENT} for listing in self.replay.listings]
        if not listings:
            return {}
        owned = frozenset(self.params["owned_parts"])
        # _replay has refused what wanted_networks refuses.
        return {
            entry["id"]: (listing, merge_network(entry, formed.get(entry["id"]), owned)) for listing, entry in zip(listings, wanted_networks(listings, owned))
        }

    def _shape_refusal(self, listing, planned):
        """Why the replay would fail after the destroy on planned, the network step 3 leaves of listing, the inventory's
        listing, or why the preflight cannot tell whether it would; None otherwise. Neither consent waives it.

        The cluster refuses a STATIC network with no ip_ranges (qumulo-findings item 38) and a HOST network with a
        netmask and no floating range (specs/014-multi-tenancy/research.md, P5). Whether it takes a STATIC network with
        no netmask, floating ranges with no netmask, or a DHCP network with a netmask and no floating range is not
        measured (#630, M1), unless this edge holds the network so; where the run owns floating ranges this edge gives
        that network, those last two lose them either way. Nor is how the cluster takes a HOST network on managed
        networking, unless this edge holds that network as HOST.
        """
        held = self._edge_networks.get(planned["id"]) or dict.fromkeys(LOST_KEYS)
        named, netmask, floating = f"network {planned['id']} ({_escaped(planned['name'])})", planned["netmask"], "floating_ips" in self.params["owned_parts"]
        if planned["type"] == "STATIC":
            no_netmask = netmask is None and not (held["type"] == "STATIC" and held["netmask"] is None)
            # The fields the remedy names: those it needs, and each the network area would report next as lost.
            lost = set(self._lost_fields(planned["id"], listing, planned))
            needed = {"netmask"} if no_netmask else set()
            if not planned["ip_ranges"]:
                return (
                    f"the replay's baseline would fail at its step 3, after the destroy: step 3 would send {named} as STATIC with no "
                    f"ip_ranges, {NOTHING_TO_KEEP}, and the cluster refuses a STATIC network without an address for each node "
                    f'("Provide at least one dedicated persistent address per node."). Give {named} its '
                    f"{_fields({*needed, 'ip_ranges', *lost})} in the inventory's listing"
                )
            if no_netmask:
                return (
                    f"{CANNOT_TELL_NETWORKS}step 3 would send {named} as STATIC with no netmask, {NOTHING_TO_KEEP}. Give {named} its "
                    f"{_fields({*needed, *lost})} in the inventory's listing"
                )
            return None
        if planned["type"] == "HOST" and held["type"] != "HOST" and not self._forms_host_managed():
            return (
                f"{CANNOT_TELL_NETWORKS}step 3 would send {named} as HOST to the newly formed edge, which like this edge is on managed "
                f"networking, where how the cluster takes a HOST network is not measured. Give {named} type DHCP or STATIC in the "
                "inventory's listing"
            )
        if planned["floating_ip_ranges"] and netmask is None and held["netmask"]:
            return (
                f"{CANNOT_TELL_NETWORKS}step 3 would send {named} with floating_ip_ranges and no netmask, where this edge gives it netmask "
                f"{held['netmask']}. Give {named} its netmask in the inventory's listing"
            )
        if netmask is None or planned["floating_ip_ranges"]:
            return None
        if planned["type"] == "HOST":
            # No exception where this edge holds the network so, as the STATIC and DHCP rules have: the cluster refuses
            # the shape, so no edge holds it.
            if floating:
                why, remedy = NOTHING_TO_KEEP, f"Give {named} its floating_ip_ranges in the inventory's listing, or leave netmask out of that listing"
            else:
                why = "since Terraform owns the floating ranges by qumulo_terraform_owned_areas and the replay does not write them"
                remedy = f"Leave netmask out of the inventory's listing of {named}"
            return (
                f"the replay would fail at its first write of {named}, the tenant 1 pass's or step 3's, after the destroy: it would send "
                f"network {planned['id']} as HOST with netmask {netmask} and no floating_ip_ranges, {why}, and the cluster refuses a HOST "
                f'network with a netmask and no floating address ("Provide at least one floating address."). {remedy}'
            )
        if floating and held["floating_ip_ranges"]:
            return (
                f"{CANNOT_TELL_NETWORKS}step 3 would send {named} as DHCP with netmask {netmask} and no floating_ip_ranges, where this edge "
                f"gives it floating_ip_ranges {_ranges(held['floating_ip_ranges'])}. Give {named} its floating_ip_ranges in the inventory's "
                "listing, or leave netmask out of that listing"
            )
        return None

    def _lost_fields(self, network_id, listing, planned):
        """The keys of this edge's network network_id that planned, the network step 3 leaves of listing, loses, as
        _lost_keys gives them; none for a network this edge does not hold."""
        held = self._edge_networks.get(network_id)
        if not held:
            return []
        terraform, floating = "network" in self.params["terraform_owned_areas"], "floating_ips" in self.params["owned_parts"]
        return _lost_keys(held, planned, listing, floating, terraform)

    def _losses(self):
        """Each network of this edge the rebuilt edge keeps but loses fields of, as (this edge's network, canonical; the
        keys it loses, as _lost_keys gives them)."""
        losses = []
        for network_id, (listing, planned) in sorted(self._replayed_networks.items()):
            lost = self._lost_fields(network_id, listing, planned)
            if lost:
                losses.append((self._edge_networks[network_id], lost))
        return losses

    def _lost_mtus(self):
        """Each frontend VLAN of this edge with an mtu that step 3 derives again from listings that give none, as (the
        VLAN, the first of those listings). The newly formed edge has no VLAN whose mtu step 3 could keep, and a VLAN the
        inventory declares keeps what it declares."""
        declared = {given.get("vlan_id") for given in self.replay.declared_vlans}
        lost = []
        for vlan in (self.document.get("managed_interfaces") or {}).get("frontend_vlans") or []:
            if vlan.get("mtu") is None or vlan["vlan_id"] in declared or not self.replay.derives_vlan(vlan, self._kept_networks):
                continue
            on = [listing for listing in self.replay.listings if listing.flat is None and listing.vlan_id == vlan["vlan_id"]]
            if all(listing.item.get("mtu") is None for listing in on):
                lost.append((vlan, on[0]))
        return lost

    def _unreplayable(self):
        # The network area holds what the rebuilt edge keeps but forms differently. A network it lacks, and a VLAN that
        # carries only such networks, is the drift's. A VLAN comes back only as step 3 derives or declares it.
        kept = self._kept_networks
        losses = self._losses()
        vlans = [vlan for vlan in _lost_vlans(self.document, self.replay, kept) if not self.replay.carried(vlan) or self.replay.carried(vlan) & kept]
        # A network the rebuilt edge keeps goes on its backend bond only as the inventory's owned interfaces put it there.
        off_bond = [
            network
            for network in self.document.get("frontend_networks") or []
            if network["id"] in self._backend and network["id"] in kept and network["id"] not in self.replay.backend
        ]
        mtus = self._lost_mtus()
        details = [
            *(_loss_detail(held, lost) for held, lost in losses),
            *(f"network {network['id']} {_quoted(network['name'])} on the backend bond" for network in off_bond),
            *(_vlan_detail(vlan, self._titles) for vlan in vlans),
            *(f"VLAN {vlan['vlan_id']} loses mtu {vlan['mtu']}" for vlan, _listing in mtus),
        ]
        found = [{"area": "network", "detail": detail} for detail in details]
        terraform = "network" in self.params["terraform_owned_areas"]
        self.network_remedy = _network_remedy(losses, off_bond, vlans, self.replay, self._backend, kept, terraform, mtus)
        key_store = self.client.get(KEY_STORE_STATUS).data.get("type")
        if key_store != LOCAL_KEY_STORE:
            found.append({"area": "kmip", "detail": f"the key store is {key_store}, not {LOCAL_KEY_STORE}"})
        found.extend({"area": "replication", "detail": detail} for detail in self._replication())
        for route, area, noun in ((S3_ACCESS_KEYS, "s3_keys", "S3 access key"), (ACCESS_TOKENS, "access_tokens", "access token")):
            count = len(self.client.paginate(route, "entries"))
            if count:
                found.append({"area": area, "detail": _plural(count, noun)})
        found.extend({"area": "local_data", "detail": detail} for detail in self._local_data())
        return found

    def _replication(self):
        """Classify each relationship the edge holds (spec User Story 3, scenario 8), and return the unreplayable ones' details.

        Fills self.relationships with each one's outcome: replayable, a declared target the replay rebuilds from its source
        in the second pass; local_data, a declared target in any other state, whose directory is then local data; held, a
        declared source whose record is live, whose replica on the target the replay holds; only_copy, a declared target
        whose source was rebuilt since, whose replica may be the only copy of that source's data and whose record is the
        hold on the source's side, so it needs both local_data and replication acknowledged; or unreplayable, every other
        relationship, which needs replication acknowledged.
        """
        sources = [describe_source(record) for record in self.client.get(SOURCE_STATUSES).data or []]
        targets = [describe_target(record) for record in self.client.get(TARGET_STATUSES).data or []]
        objects = self.client.get(OBJECTS).data or []
        details = []
        for side, records in (("source", sources), ("target", targets)):
            for record in records:
                declared, previous = self._declared_for(side, record)
                if not declared:
                    outcome = _undeclared(side, record, self._same_paths(side, record))
                elif side == "source" and record["state"] in (ENDED, PENDING):
                    outcome = _ended_or_pending(record)
                elif previous:
                    outcome = _rebuilt_peer(side, record, declared, previous)
                else:
                    outcome = _classify(side, record, declared)
                self.relationships.append(outcome)
                if outcome["outcome"] in ("unreplayable", "only_copy"):
                    details.append(outcome["detail"])
        for record in objects:
            detail = f"object relationship {record.get('id')}"
            self.relationships.append({"id": str(record.get("id")), "side": "object", "outcome": "unreplayable", "detail": detail})
            details.append(detail)
        return details

    def _declared_for(self, side, record):
        """The entry that declares record, and the peer's previous UUID the record names when it names no current one.

        A record made before its peer was rebuilt names the peer's old UUID, which the peer host's
        qumulo_previous_cluster_uuids holds.
        """
        peer = record["target_cluster_uuid"] if side == "source" else record["source_cluster_uuid"]
        key = (side, record["source_path"], record["target_path"])
        matches = [entry for entry in self.declared if entry["key"] == key]
        current = next((entry for entry in matches if entry["peer_cluster_uuid"] == peer), None)
        if current:
            return current, None
        return next(((entry, peer) for entry in matches if peer in entry["peer_previous_cluster_uuids"]), (None, None))

    def _same_paths(self, side, record):
        """An entry with record's side and paths, whatever peer it names: the declaration of a record whose peer was
        rebuilt, before that peer's host_vars_patch gives its inventory the UUID the record names."""
        return next((entry for entry in self.declared if entry["key"] == (side, record["source_path"], record["target_path"])), None)

    def _local_data(self):
        """Files outside the spoke roots and the replicas the replay rebuilds, then snapshots: the drain moves only the
        spoke roots' data to the hub, and a replica comes back with its full sync."""
        exempt = {canonical_path(root) for root in self.spoke_roots}
        exempt |= {item["target_path"] for item in self.relationships if item["outcome"] == "replayable"}
        # The target directories of declared relationships the replay cannot rebuild, listed whatever they hold.
        named = {item["target_path"]: item["detail"] for item in self.relationships if _replica_lost(item)}
        stops = exempt | set(named)
        details, directories = [], ["/"]
        while directories:
            directory = directories.pop(0)
            for child in self.client.get(AGGREGATES, params={"ref": directory}).data["files"]:
                path = canonical_path(directory.rstrip("/") + "/" + child["name"])
                if path in exempt:
                    continue
                if path in named:
                    details.append(f"files: {path} holds {_plural(self._count(child, path), 'file')}, {named[path]}")
                elif child["type"] != DIRECTORY:
                    details.append(f"files: the file {path}")
                elif any(stop.startswith(path + "/") for stop in stops):
                    directories.append(path)
                else:
                    count = self._count(child, path)
                    if count:
                        details.append(f"files: {path} holds {_plural(count, 'file')}")
        # A snapshot only relationships the replay keeps own, while a live replica stays on their peer, comes back with
        # the full sync, or goes with the source's local data (research R13); any other is a snapshot like any other. One
        # being deleted holds nothing the rebuild loses, as a replication snapshot lists for a moment after its
        # relationship's delete.
        kept = {item["id"] for item in self.relationships if item["outcome"] == "replayable" or _held_with_live_replica(item)}
        snapshots = [
            snapshot for snapshot in self.client.paginate(SNAPSHOT_STATUSES, "entries") if not snapshot.get("in_delete") and not _owned_only_by(snapshot, kept)
        ]
        if snapshots:
            details.append(f"snapshots: {_plural(len(snapshots), 'snapshot')}, {_snapshots_named(snapshots)}")
        return details

    def _count(self, child, path):
        """The objects under a directory the aggregates list as child; listed when they count none, since they trail a write by
        some seconds."""
        count = sum(int(child[key]) for key in ("num_files", "num_symlinks", "num_other_objects"))
        return count or sum(1 for entry in objects_under(self.client, path))


def _declared(entry):
    """A replication_declared entry, keyed as the edge's records are matched against it, apart from the peer's UUID."""
    source_path = canonical_path(entry["source_path"], "a declared source_path")
    target_path = canonical_path(entry["target_path"], "a declared target_path")
    return {
        "key": (entry["side"], source_path, target_path),
        "peer_cluster_uuid": lower(entry["peer_cluster_uuid"]),
        "peer_previous_cluster_uuids": {lower(uuid) for uuid in entry.get("peer_previous_cluster_uuids") or []},
        "peer_host": entry["peer_host"],
        "peer_replication_address": entry.get("peer_replication_address"),
        "peer_in_edges": bool(entry.get("peer_in_edges")),
        # As replication_info returns them; only the id, the state, the recovery point and the last error are read.
        "peer_relationships": entry.get("peer_relationships"),
    }


def _name(side, record):
    if side == "source":
        return f"source relationship {record['id']} from {record['source_path']} to {record['target_cluster_uuid']}:{record['target_path']}"
    return f"target relationship {record['id']} from {record['source_cluster_uuid']}:{record['source_path']} into {record['target_path']}"


def _summary(side, record, outcome, detail, peer=None):
    summary = {
        "id": str(record["id"]),
        "side": side,
        "peer_cluster_uuid": record["target_cluster_uuid"] if side == "source" else record["source_cluster_uuid"],
        "source_path": record["source_path"],
        "target_path": record["target_path"],
        "state": record["state"],
        "outcome": outcome,
        "detail": detail,
    }
    if peer is not None:
        summary["peer"] = peer
    return summary


def _undeclared(side, record, same_paths):
    detail = f"{_name(side, record)}, which the inventory does not declare present ({record['state']})"
    if same_paths:
        peer = record["target_cluster_uuid"] if side == "source" else record["source_cluster_uuid"]
        host = same_paths["peer_host"]
        detail += (
            f"; an entry declares these paths with {host}, whose UUID and previous UUIDs do not include {peer}: if {host} was "
            f"rebuilt, apply {host}'s host_vars_patch first"
        )
    return _summary(side, record, "unreplayable", detail)


def _ended_or_pending(record):
    """A declared source whose record is ENDED or pending: the declaration explains only a live one, the lock on a
    replica the replay holds, so this one needs replication acknowledged (spec User Story 3, scenario 8)."""
    return _summary("source", record, "unreplayable", f"{_name('source', record)}, which the inventory declares, but whose record is {record['state']}")


def _peer_record(declared, record):
    """The peer host's record of the same id, None when it holds none, or the string 'unread' when the peer did not answer."""
    if declared["peer_relationships"] is None:
        return "unread"
    return next((peer for peer in declared["peer_relationships"] if str(peer["id"]) == str(record["id"])), None)


def _peer_text(host, peer):
    if peer == "unread":
        return f"{host} did not answer"
    if peer is None:
        return f"{host} holds no record of it"
    return f"{host}'s record is {peer['state']}"


def _classify(side, record, declared):
    """A relationship the inventory declares with its peer's current UUID, a source's record live: replayable, local_data or held."""
    host = declared["peer_host"]
    peer = _peer_record(declared, record)
    facts = None if isinstance(peer, str) or peer is None else {key: peer[key] for key in ("state", "recovery_point", "error_from_last_job")}
    if side == "source":
        if facts and peer["state"] in LIVE:
            detail = (
                f"{_name(side, record)} is held while {host} holds its replica, which may be the only copy of the source "
                f"directory: {host}'s record is {peer['state']}, recovery point {peer['recovery_point'] or 'none'}, "
                f"last error {peer['error_from_last_job'] or 'none'}"
            )
        else:
            detail = f"{_name(side, record)} is held while {host} holds a replica, but there may be none to restore from: {_peer_text(host, peer)}"
        return _summary(side, record, "held", detail, facts)
    read_only = record["target_root_read_only"] is True
    if record["state"] == ESTABLISHED and read_only and facts and peer["state"] == ESTABLISHED:
        detail = (
            f"{_name(side, record)} is replayable: the second pass creates it again from {host}, which holds it ESTABLISHED; "
            f"from the destroy until then, {host} has no replica of its source directory"
        )
        return _summary(side, record, "replayable", detail, facts)
    edge = f"the edge's record is {record['state']}" + ("" if read_only else ", its directory writable")
    detail = f"the target directory of {_name(side, record)}, which the replay cannot rebuild from its source: {edge}; {_peer_text(host, peer)}"
    return _summary(side, record, "local_data", detail, facts)


def _rebuilt_peer(side, record, declared, previous):
    """A declared relationship whose record names a previous UUID of its peer, which was rebuilt since the record was made.

    The peer's records belong to its new cluster, so none of them is this relationship's, whatever its id.
    """
    host = declared["peer_host"]
    rebuilt = f"{host} was rebuilt since, and the record names its previous UUID {previous}"
    if side == "source":
        return _summary(side, record, "held", f"{_name(side, record)} is held while {host} holds a replica, but there may be none to restore from: {rebuilt}")
    if _allows_restore(record, declared):
        if declared["peer_in_edges"]:
            restore = (
                f"ansible-playbook qumulo.cluster.edge_license_complete -i <inventory> -l {host}, once {host}'s license applies, or at once if "
                f"{host} declares qumulo_capacity.license: none"
            )
        else:
            restore = f"ansible-playbook qumulo.cluster.replication_restore -i <inventory> -l {host}"
        detail = (
            f"the target directory of {_name(side, record)}, which may hold the only copy of the data {host} had before it was rebuilt. "
            f"Restore {host} from it first: {restore}, which copies this replica back into {host}:{record['source_path']} and reverses the "
            "relationship, after which this rebuild finds it replayable. To give the replica up instead, acknowledge both local_data and "
            "replication."
        )
        return _summary(side, record, "only_copy", detail)
    detail = (
        f"the target directory of {_name(side, record)}, which may hold the only copy of the data {host} had before: {rebuilt}. "
        f"The edge's record is the hold on {host}'s side; rebuilding the edge ends it, and the second pass then creates the "
        f"relationship from {host}'s source directory as it is"
    )
    return _summary(side, record, "only_copy", detail)


def _allows_restore(record, declared):
    """Whether the source's restore can come back from the edge's record (spec User Story 8, scenario 13); the restore's
    own step 1 checks the rest."""
    readable = record["state"] == ESTABLISHED and record["target_root_read_only"] is True and bool(record.get("recovery_point"))
    return readable and is_ip_literal(declared["peer_replication_address"])


def _replica_lost(item):
    """Whether item is a declared replica on the edge that the replay cannot rebuild, whose directory is local data whatever it holds."""
    return item["side"] == "target" and item["outcome"] in ("local_data", "only_copy")


def _held_with_live_replica(item):
    return item["side"] == "source" and item["outcome"] == "held" and (item.get("peer") or {}).get("state") in LIVE


def _snapshots_named(snapshots):
    """snapshots, worded for the local data refusal: each by its id, name and source path, up to SNAPSHOTS_NAMED, then
    how many more there are and where to read them all. A snapshot the status gives no source path goes without one."""
    named = []
    for snapshot in snapshots[:SNAPSHOTS_NAMED]:
        path = snapshot.get("source_file_path")
        source = f" of {path.rstrip('/') or '/'}" if path else ""
        named.append(f"id {snapshot['id']} {_quoted(snapshot['name'])}{source}")
    rest = len(snapshots) - len(named)
    if not rest:
        return listed(named)
    return f"{listed([*named, f'{rest} more'])}; qumulo.cluster.snapshot_info lists them all"


def _quoted(text):
    """text in single quotes, for a one-line message, escaped as _escaped escapes it."""
    return f"'{_escaped(text)}'"


def _escaped(text):
    """text for a one-line message: a quote or a backslash escaped with a backslash, and a character that does not
    print, such as a newline, as Python writes it in a string literal. A name step 3 leaves unset is written None."""
    return "".join("\\" + char if char in "'\\" else char if char.isprintable() else repr(char)[1:-1] for char in str(text))


def _titled(network_id, titles):
    """A network for a one-line message, its id with its escaped name from titles, an id to name map, where it has one:
    3 (tagged)."""
    return f"{network_id} ({_escaped(titles[network_id])})" if network_id in titles else str(network_id)


def _owned_only_by(snapshot, relationship_ids):
    owners = snapshot_owners(snapshot)
    return bool(owners) and owners <= relationship_ids


def _factory_item(item, field, factory_name):
    """The factory share or export, which only tenant 1 holds."""
    return item["tenant_id"] == FORMATION_TENANT_ID and item[field] == factory_name


def _claimed(area, only):
    """The (tenant, name) keys of an area's present claims, and of its claims for removal; a flat entry with no tenant
    claims for the only tenant."""
    present = {(claim.tenant or only, claim.key) for claim in area.claims if claim.present}
    return present, {(claim.tenant or only, claim.key) for claim in area.claims if not claim.present}


def _named(area, item):
    """A drift entry's name, and for a share or export its tenant."""
    if area in TENANT_AREAS:
        tenant, name = item
        return {"tenant": tenant, "name": name}
    return {"name": item}


def _key(area):
    """How the server compares names in an area: share names and local user and group names without case, paths without a
    trailing slash, each share and export within its tenant."""
    if area == "smb_shares":
        return lambda pair: (pair[0], SMB.key_of(pair[1]))
    if area == "nfs_exports":
        return lambda pair: (pair[0], canonical_path(pair[1]))
    if area in ("quotas", "portal_roots"):
        return canonical_path
    if area in ("local_users", "local_groups"):
        return str.casefold
    return str


def _lost_keys(held, planned, listing, floating, terraform):
    """The keys of held, this edge's network, canonical, whose value planned, the network step 3 leaves of its id, does
    not keep since listing, the inventory's network of that id or None with nothing listed, leaves them unset.

    The name and type are compared only with nothing listed, since a listing gives both where the run owns networks,
    and where it does not, the replay keeps the formed network's. A STATIC network's addressing is compared where step 3
    leaves the network STATIC, or with its type unset, not where the listing gives another type. With floating the run
    owns the floating ranges, and a netmask beside them is lost with them; otherwise Terraform writes both. With
    terraform, Terraform owns network, so nothing is listed, and only a STATIC network is compared, which the edge forms
    on DHCP."""

    def unset(key):
        return listing is None or listing.get(key) is None

    keys = {"name", "type"} if listing is None and not terraform else set()
    if held["type"] == "STATIC" and (planned["type"] == "STATIC" or unset("type")):
        keys.update(("type", "netmask", "default_gateway", "ip_ranges"))
    if floating and not terraform:
        keys.update(("floating_ip_ranges", "netmask") if held["floating_ip_ranges"] else ("floating_ip_ranges",))
    return [key for key in LOST_KEYS if key in keys and unset(key) and held[key] and held[key] != planned[key]]


def _ranges(ranges):
    """Address ranges for a message, as the server writes them: [10.0.0.20-29, 10.0.0.40]. Past RANGES_NAMED it names
    the first ones and counts the rest, without the "; " that joins the network area's details."""
    written = canonical_ranges(ranges, concise=True)
    rest = len(written) - RANGES_NAMED
    if rest <= 0:
        return f"[{', '.join(written)}]"
    return f"[{', '.join(written[:RANGES_NAMED])} and {rest} more, which qumulo.cluster.network_info lists]"


def _fields(keys):
    """The network fields of keys as a message names them, in the order of LOST_KEYS: netmask, default_gateway and
    ip_ranges."""
    return listed(key for key in LOST_KEYS if key in keys)


def _loss_detail(held, lost):
    """The network area's detail for held, this edge's network, which loses the keys lost: each with this edge's value."""
    values = ("its name" if key == "name" else f"{key} {_ranges(held[key]) if isinstance(held[key], list) else held[key]}" for key in lost)
    return f"network {held['id']} {_quoted(held['name'])} loses {listed(values)}"


def _vlan_detail(vlan, titles):
    """The network area's detail for vlan, a frontend VLAN of this edge, naming each network it carries by its key and
    name, and its mtu where it has one: VLAN 42 (network_id 3 'tagged', mtu 1500)."""
    parts = [f"{key} {vlan[key]} {_quoted(titles.get(vlan[key], ''))}" for key in ("network_id", "secondary_network_id") if vlan.get(key) is not None] or [
        "no network"
    ]
    if vlan.get("mtu") is not None:
        parts.append(f"mtu {vlan['mtu']}")
    return f"VLAN {vlan['vlan_id']} ({', '.join(parts)})"


def _lost_vlans(document, replayed, kept):
    """The frontend VLANs of document the replay does not create again; kept is the ids of the networks the rebuilt edge
    keeps."""
    vlans = ((document.get("managed_interfaces") or {}).get("frontend_vlans")) or []
    return [vlan for vlan in vlans if not replayed.keeps_vlan(vlan, kept)]


# Where the inventory lists a network on the edge's backend bond, which takes no tenant: a listing under a tenant would
# put it on the frontend bond in that tenant, and is refused once the bond is declared.
_BOND_LISTING = "on this edge's backend bond, in qumulo_network.frontend_networks with no tenant, and the bond in qumulo_network.managed_interfaces"


def _tenant_listing(count):
    """Where the inventory lists count frontend networks so the replay leaves each in the tenant that is to hold it."""
    held = "it" if count == 1 else "each"
    return f"under the tenant that is to hold {held} in qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant"


def _loss_remedy(held, lost, none_listed, on_bond):
    """What in the inventory gives back the keys lost of held, this edge's network: the listing's fields, or with
    none_listed a listing of the network with its name and type, which every listing needs, and of every other network
    the edge is to keep, since a listing keeps only the networks it lists; one of this edge's backend bond, which
    on_bond says, with no tenant beside the bond."""
    named = f"network {held['id']} ({_escaped(held['name'])})"
    if not none_listed:
        return f"give {named} its {listed(lost)} in the inventory's listing"
    where = f", {_BOND_LISTING}," if on_bond else f" {_tenant_listing(1)},"
    return f"list {named} with its {_fields({'name', 'type', *lost})}{where} and with it every other network the edge is to keep"


def _network_remedy(losses, off_bond, vlans, replayed, backend, kept, terraform=False, mtus=()):
    """What in the inventory brings back each network of losses, as (this edge's network, the keys it loses), each
    network of off_bond, which replayed, the Replay, keeps off the backend bond the edge holds it on, each VLAN of
    vlans, the frontend VLANs it does not keep, and the mtu of each VLAN of mtus, as Preflight._lost_mtus gives them,
    for the network area's reason: "" when nothing does, as for any VLAN or backend bond on a run that does not own
    interfaces. backend is the ids of the networks on the edge's backend bond, and kept those of the networks the
    rebuilt edge keeps. With terraform, Terraform owns network, whose ownership check refuses each of those listings."""
    remedies = [_loss_remedy(held, lost, replayed.bindings is None, held["id"] in backend) for held, lost in losses]
    on_bond = [f"network {network['id']} ({_escaped(network['name'])})" for network in off_bond] if replayed.plans_interfaces else []
    if on_bond:
        remedies.append(f"list {listed(on_bond)}, {_BOND_LISTING}")
    declared = {given.get("vlan_id") for given in replayed.declared_vlans}
    for vlan in vlans if replayed.plans_interfaces else ():
        # A network the rebuilt edge lacks is the drift's, so the remedy leaves it out (Replay.derives_vlan).
        carried = sorted(replayed.carried(vlan) & kept)
        if not carried:
            # No tenant network derives it, but a declared entry of its id keeps it (Replay.keeps_vlan).
            remedies.append(f"declare VLAN {vlan['vlan_id']} in qumulo_network.managed_interfaces.frontend_vlans")
            continue
        vlan_id, networks = vlan["vlan_id"], _networks(carried)
        on_tenant = f"{'' if len(carried) == 1 else 'each '}under its tenant in qumulo_tenants with {_vlan_keys(vlan)}, so the replay derives the VLAN"
        if vlan_id in declared:
            # Step 3 keeps a declared entry as given, and refuses a tenant network whose vlan_id it also declares.
            remedies.append(
                f"make the entry for VLAN {vlan_id} in qumulo_network.managed_interfaces.frontend_vlans carry {networks}, or remove "
                f"that entry and list {networks} {on_tenant}"
            )
        else:
            remedies.append(f"list {networks}, which VLAN {vlan_id} carries, {on_tenant}")
    # A tenant network's mtu is its VLAN's (tenancy_plan._tenant_vlan).
    remedies.extend(
        f"give network {listing.item['id']} ({_escaped(listing.item['name'])}) mtu {vlan['mtu']} in the inventory's listing" for vlan, listing in mtus
    )
    if remedies and terraform:
        remedies.append(
            "Terraform owns network by qumulo_terraform_owned_areas, whose ownership check refuses qumulo_network and a networks "
            "key under a tenant, so take network out of qumulo_terraform_owned_areas for the rebuild and put it back afterwards "
            "with that listing taken out in the same change"
        )
    return f"; for network, {'; '.join(remedies)}" if remedies else ""


def _declared_vlan_refusals(replayed):
    """What the preflight refuses of the frontend VLANs replayed, the Replay, declares, which step 3 writes as given,
    because it cannot tell how the edge applies them: a VLAN id declared twice, and a VLAN network the declared backend
    bond carries too. The cluster's network validation refuses neither reliably."""
    vlans = replayed.declared_vlans if replayed.plans_interfaces else ()
    ids = [vlan["vlan_id"] for vlan in vlans]
    refusals = [
        f"qumulo_network.managed_interfaces.frontend_vlans declares VLAN {vlan_id} {'twice' if ids.count(vlan_id) == 2 else f'{ids.count(vlan_id)} times'}. "
        "The cluster's network validation does not reliably refuse that, and the replay would write it at step 3, after the "
        "destroy. Declare each VLAN once."
        for vlan_id in dict.fromkeys(vlan_id for vlan_id in ids if ids.count(vlan_id) > 1)
    ]
    for vlan in vlans:
        for network_id in sorted(replayed.carried(vlan) & replayed.backend):
            refusals.append(
                f"VLAN {vlan['vlan_id']} of qumulo_network.managed_interfaces.frontend_vlans carries network {network_id}, which "
                "backend_bond_config carries too. The cluster's network validation does not refuse that, and the replay would "
                f"write it at step 3, after the destroy. Take network {network_id} off one of them."
            )
    return refusals


def _drift_reason(drift):
    undeclared = _listed(entry for entry in drift if not entry["declared_absent"])
    absent = _listed(entry for entry in drift if entry["declared_absent"])
    reasons = []
    if undeclared:
        reasons.append(
            f"the edge holds state its inventory does not declare, which a rebuild would lose: {undeclared}. "
            "Declare it in the inventory, or set ignore_drift to rebuild without it"
        )
    if absent:
        reasons.append(
            f"the edge still holds state its inventory declares absent: {absent}. "
            "Apply the inventory to the edge first, or set ignore_drift to rebuild without it"
        )
    return ". ".join(reasons)


def _require_ids(items, place, key="id"):
    """Refuses a listed network without an integer id, or a declared VLAN without an integer vlan_id, which every
    network and interface rule keys on."""
    for index, item in enumerate(items):
        if not isinstance(item.get(key), int) or isinstance(item.get(key), bool):
            raise QumuloError(f"{place}[{index}] gives no {key}")


def _added_reason(added):
    """The reason the rebuilt edge would gain tenant 1, under the name the replay gives it, when the edge lacks one."""
    name, formed = added[0]["name"], FORMATION_TENANT_NAME
    if name == formed:
        kept, remedy = "the replay keeps it", f"Declare {formed}"
    else:
        kept, remedy = f"the replay renames it to {name} and keeps it", f"Drop qumulo_tenants' entry for {name}, or its previous_name, and declare {formed}"
    return (
        f"the rebuilt edge would gain tenant {name}, which this edge lacks: a newly formed edge has tenant 1, {formed}, with the "
        f"factory Files share and / export, and {kept}. {remedy} with state absent in qumulo_tenants, claim the factory share "
        "and export for removal, with qumulo_factory_defaults smb_files_share and nfs_root_export set to absent or by "
        "declaring them under that entry, and list each network under a tenant that stays; or set ignore_drift to rebuild "
        "with it"
    )


def _gained_networks_reason(gained, listed_networks):
    """The reason the rebuilt edge would put networks this edge holds in no tenant in tenant 1; listed_networks is
    whether the inventory lists any network."""
    first = gained[0]["tenant"]
    networks = listed(f"network {_escaped(entry['name'])}" for entry in gained)
    them, its = ("it", "its") if len(gained) == 1 else ("them", "each one's")
    opening = f"the rebuilt edge would put {networks}, which this edge holds in no tenant, in tenant {first}: "
    if not listed_networks:
        return opening + (
            f"the inventory lists no network, so the replay keeps the newly formed edge's network 1 in tenant 1, {first}. "
            "List it under its tenant in qumulo_tenants, or in qumulo_network.frontend_networks with tenant, with every "
            "other network the edge holds; or set ignore_drift to rebuild with it there"
        )
    return opening + (
        f"the inventory lists {them} with no tenant, and the replay leaves such a network in tenant 1, {first}. Name {its} "
        f"tenant with tenant, or list {them} under {its} tenant in qumulo_tenants; or set ignore_drift to rebuild with {them} there"
    )


def _vlan_listing(network_id, on_vlans, titles):
    """Where the inventory lists network_id, which this edge carries on the VLAN on_vlans gives it, so the replay keeps
    the network and derives the VLAN, with its mtu."""
    vlan = on_vlans[network_id]
    return (
        f"List network {_titled(network_id, titles)}, which this edge carries on VLAN {vlan['vlan_id']}, under the tenant that is to "
        f"hold it in qumulo_tenants with {_vlan_keys(vlan)}, so the replay derives the VLAN"
    )


def _vlan_keys(vlan):
    """The keys a tenant network's listing gives so that step 3 derives vlan, a frontend VLAN of this edge, as it is:
    vlan_id 42, or vlan_id 42 and mtu 9000 where the VLAN has an mtu."""
    return f"vlan_id {vlan['vlan_id']}" + ("" if vlan.get("mtu") is None else f" and mtu {vlan['mtu']}")


def _unlisted_hint(lost, backend, titles, on_vlans):
    """Where the inventory lists each network of lost, ids the edge holds in no tenant: a frontend one with the tenant
    that is to hold it, since the replay leaves none in no tenant, with its vlan_id where on_vlans, the frontend
    networks this edge carries on a VLAN, gives it one, and one on the edge's backend bond with none."""
    hint = [
        (
            "Once the inventory declares networks, even as an empty list under a present tenant or in "
            "qumulo_network.frontend_networks, the replay keeps only the networks it lists"
        )
    ]
    frontend = [f"network {_titled(network_id, titles)}" for network_id in lost if network_id not in backend and network_id not in on_vlans]
    on_bond = [f"network {_titled(network_id, titles)}" for network_id in lost if network_id in backend]
    if frontend:
        hint.append(
            f"List {listed(frontend)}, which this edge holds in no tenant, {_tenant_listing(len(frontend))}, since the replay "
            "leaves every frontend network in a tenant"
        )
    hint.extend(_vlan_listing(network_id, on_vlans, titles) for network_id in lost if network_id not in backend and network_id in on_vlans)
    if on_bond:
        hint.append(f"List {listed(on_bond)}, {_BOND_LISTING}")
    return ". ".join(hint)


def _none_listed_hint(lost, backend, titles, on_vlans, host_managed, terraform):
    """Where the inventory lists each network of lost, ids of the edge's networks the rebuilt edge lacks when the
    inventory lists no network: the replay then keeps only the networks the newly formed edge holds, which on
    host_managed networking are none. A network on_vlans gives a VLAN is listed with its vlan_id, as _unlisted_hint
    says. With terraform, Terraform owns network, whose ownership check refuses a listing, and whether Terraform writes
    the networks on the new edge is not the preflight's to tell."""
    if host_managed:
        hint = ["The inventory lists no network, so the replay keeps none: like this edge, the newly formed edge is host-managed and holds no frontend network"]
        among = ""
    else:
        hint = [f"The inventory lists no network, so the replay keeps only network {FORMATION_NETWORK_ID}, which the newly formed edge holds"]
        among = f", network {FORMATION_NETWORK_ID} among them"
    frontend = [f"network {_titled(network_id, titles)}" for network_id in lost if network_id not in backend and network_id not in on_vlans]
    on_bond = [f"network {_titled(network_id, titles)}" for network_id in lost if network_id in backend]
    if frontend:
        hint.append(f"List {listed(frontend)} {_tenant_listing(len(frontend))}")
    hint.extend(_vlan_listing(network_id, on_vlans, titles) for network_id in lost if network_id not in backend and network_id in on_vlans)
    if on_bond:
        hint.append(f"List {listed(on_bond)}, {_BOND_LISTING}")
    hint.append(
        f"List with them every other network the edge is to keep{among}, since once the inventory lists a network the replay keeps only the networks it lists"
    )
    if terraform:
        hint.append(
            "Terraform owns network by qumulo_terraform_owned_areas, whose ownership check refuses that listing, so take "
            "network out of qumulo_terraform_owned_areas for the rebuild and put it back afterwards with the listing taken "
            "out in the same change, or, if Terraform writes these networks on the new edge, set ignore_drift, which waives every "
            "drift this message reports"
        )
    return ". ".join(hint)


def _listed(entries):
    areas = {}
    for entry in entries:
        tenant = f" in tenant {entry['tenant']}" if "tenant" in entry else ""
        areas.setdefault(entry["area"], []).append(f"{_quoted(entry['name'])}{tenant}")
    return "; ".join(f"{area} {', '.join(names)}" for area, names in areas.items())


def _unreplayable_reason(refused, network_remedy):
    """The reason for refused, the unreplayable entries not acknowledged, with network_remedy after the acknowledge when
    the network area is among them."""
    areas = {}
    for entry in refused:
        areas.setdefault(entry["area"], []).append(entry["detail"])
    # A network detail holds commas of its own, so the network area's are joined with semicolons.
    listed = "; ".join(f"{area} ({('; ' if area == 'network' else ', ').join(details)})" for area, details in areas.items())
    names = " and ".join(areas)
    it = "it" if len(areas) == 1 else "them"
    reason = (
        f"the edge holds state the replay cannot create again: {listed}. List {names} in acknowledge to rebuild without {it} and recreate {it} by "
        "hand afterwards"
    )
    if "network" in areas:
        reason += network_remedy
    if "local_data" in areas:
        reason += (
            "; the drain moves only the portal's spoke roots to the hub, so copy local data off the edge first, and know that"
            " acknowledging local_data gives up both its files and its snapshots"
        )
    return reason
