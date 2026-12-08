#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: edge_rebuild_preflight
short_description: Check that a Qumulo edge's live state can be replayed from its inventory before a rebuild destroys it
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Reads only, and never reports a change. The C(qumulo.cluster.edge_rebuild) role runs it on the old edge before it
    drains anything.
  - B(Drift.) Fails when the edge has tenants, tenant networks, unbound networks, SMB shares, NFS exports, quotas,
    snapshot policies, local users, local groups or portal spoke roots that the inventory does not declare, or that the
    inventory declares absent, or a portal that holds one of O(portal_roots) and has a type that is neither
    V(read_write) nor O(portal_type), except a V(read_only) one to a hub in O(drains_started), unless O(ignore_drift)
    is set.
    The inventory declares a tenant, share or export absent with C(state) V(absent) in
    its own entry, and quotas, snapshot policies, local users and local groups in O(declared_absent). A share or export
    is matched within its tenant, so a share of the same name in another tenant is a different share. Tenant 1's factory
    C(Files) share and C(/) export, whatever tenant 1's name, the built-in users C(admin) and C(guest), and the built-in
    groups C(Users) and C(Guests) are never drift; a C(Files) share or a C(/) export in any other tenant is drift like
    any other.
  - B(Tenants.) The module judges the old edge against what the replay will build. It reads O(tenants), O(smb_shares),
    O(nfs_exports), O(factory_defaults) and O(network) as the baseline reads them on a newly formed edge, which holds
    tenant 1 named C(Default), the factory share and export, and nothing else. It reads the old edge's tenants by
    their names after the renames the inventory declares, that is, an entry whose C(previous_name) the edge holds
    while the edge lacks its C(name). A tenant the inventory declares absent and the edge holds is drift, tenant 1
    included. Otherwise tenant 1 is replayed only under the name the replay gives the new tenant 1, V(Default) or the
    name of the entry with C(previous_name) V(Default), so tenant 1 renamed by hand to another name is drift unless an
    entry names it with a C(previous_name) of V(Default). Another tenant is replayed when the replay ends with a
    tenant of its name.
  - B(A tenant gained.) A newly formed edge has tenant 1, V(Default), with the factory C(Files) share and C(/) export,
    and the replay keeps it unless O(tenants) declares it V(absent). When the edge has no tenant 1 and the replay ends
    with tenant 1 under a name the edge does not hold, that tenant is drift with C(added) V(true), which O(ignore_drift)
    waives; its message begins "the rebuilt edge would gain tenant". An edge that holds a tenant of that name gains
    nothing. An entry that declares that tenant V(absent) is refused, as below, unless the factory share and export are
    claimed for its removal, by both keys of O(factory_defaults) set to V(absent) or by declaring them under that entry.
    C(docs/explanation/rebuilds.md) says why the gain is drift.
  - B(Tenant networks.) The module works out which tenant the replay binds each network to. A network listed in the
    C(networks) of an entry of O(tenants) is that tenant's. A network in the C(frontend_networks) of O(network) is the
    tenant's named by its C(tenant), and tenant 1's for C(tenant_id) V(1). A listed network sent with no tenant, that
    is, a flat network with no C(tenant), or a C(tenant_id) the newly formed edge lacks, stays in tenant 1, the formed
    edge's tenant after any rename by C(previous_name) of V(Default), unless the module refuses it, as below. When the
    edge holds that network in no tenant, and on neither backend bond, it is drift in the V(tenant_networks) area with
    C(added) V(true), which O(ignore_drift) waives; its message begins "the rebuilt edge would put network". When
    O(network) has no C(frontend_networks) and no present entry of O(tenants) has C(networks), not even an empty list,
    the replay keeps the newly formed edge's networks, which are all tenant 1's, and does not replay a network the
    formed edge lacks. On managed networking that is network 1, so network 1 that the edge holds in no tenant is that
    drift too. Every other network the edge holds that the formed edge lacks is drift as well, in the
    V(tenant_networks) area under the kept tenant that holds it, tenant 1 included, or in V(unbound_networks) when no
    tenant holds it, one on the backend bond included. An O(network) with only C(managed_interfaces) lists no network.
    The drift reason ends with a hint that opens "The inventory lists no network, so the replay keeps" and says where to
    list each network, network 1 among them on managed networking, and closes with a sentence to list with them every
    other network the edge is to keep. On a run that owns interfaces, a network this edge carries on a frontend VLAN gets
    a sentence of its own in the hint, to list it under the tenant that is to hold it in O(tenants) with its C(vlan_id), and
    its C(mtu) where this edge's VLAN has one, so the replay derives the VLAN. With V(network) in O(terraform_owned_areas), the hint adds the remedy that option
    describes. Once any network is listed, the replay keeps
    only the listed networks and removes the rest, so each network the edge holds must be listed, and once a present
    tenant declares C(networks), every present tenant must, V([]) for none. For each tenant the replay builds again,
    each network the edge binds to it that the replay would not is drift in the V(tenant_networks) area; a tenant that
    is itself drift is reported without its networks. A network on the old edge's backend bond counts as held in no
    tenant, even where a cluster of one tenant shows it in its only tenant, so with networks listed it is never
    V(tenant_networks) drift. On a replay of one tenant at step 3, a network that a tenant holds on the old edge's
    frontend and that the C(backend_bond_config) of the C(managed_interfaces) of O(network) puts on the backend bond,
    with V(interfaces) owned, is not V(tenant_networks) drift either, since the cluster shows it in its only tenant.
  - B(Unbound networks.) Once any network is listed, an empty list included, a network the edge holds in no tenant, one
    on the backend bond included, whose id the inventory does not list is drift in the V(unbound_networks) area, which
    O(ignore_drift) waives. The id decides, so a network the inventory lists under another id is a different network,
    and the edge's id is reported. A network a tenant holds is not in this area. With no network listed, as the B(Tenant
    networks.) bullet defines it, this area reports each network the edge holds in no tenant that the newly formed edge
    lacks. The drift reason ends with a hint, after the tenant 1 hint when there is one. With networks listed it opens
    "Once the inventory declares networks, even as an empty list under a present tenant or in
    qumulo_network.frontend_networks, the replay keeps only the networks it lists". It says to list a network on the
    old edge's backend bond in C(frontend_networks) with no C(tenant), with the bond in C(managed_interfaces) of
    O(network), and any other under the tenant that is to hold it, in O(tenants) or in C(frontend_networks) with
    C(tenant) set to that tenant. On a run that owns interfaces, a network this edge carries on a
    frontend VLAN is given instead as a sentence of its own, to list it under the tenant that is to hold it in O(tenants)
    with its C(vlan_id), and its C(mtu) where this edge's VLAN has one, so the replay derives the VLAN, and so is such a
    network that the rebuilt edge lacks, in a V(tenant_networks) entry or held by a tenant left out. Without
    V(interfaces) owned the general sentence stays. The drift reason and its hints write a network's name escaped, as
    the details of the V(network) area of B(Unreplayable state.) do, while each entry of RV(drift) keeps the name as the
    edge gives it.
  - On an edge whose network document has no managed interfaces and only HOST networks, which forms again with no
    frontend network, fails when the replay creates a tenant but the inventory lists no network for a tenant that
    stays. The replay's tenant 1 pass writes tenant 1's own networks, or every listed network that stays when tenant 1
    holds none, in tenant 1 before the baseline creates the other tenants; with none to write, the replay would fail
    after the destroy, and C(docs/explanation/rebuilds.md) says why. Tenant 1's own
    networks are those under its entry and the flat ones that step 2 resolves to tenant 1 or to no tenant, and the
    baseline's step 3 adds the other tenants' networks. The module decides with the replay's own rule, the
    P(qumulo.cluster.tenancy_first_pass#filter) filter on the newly formed edge, so a network listed under any present
    tenant or in C(frontend_networks) of O(network), for a tenant that stays or for none, is enough. Tenant 1 declared
    V(absent) takes part as the C(Default) the edge forms with, so it needs no rename. The message starts "the replay
    would create tenant", comes after any drift, and O(ignore_drift) does not waive it. With V(network) in
    O(terraform_owned_areas), the message ends with the remedy that option describes.
  - On the same kind of edge, when the replay creates a tenant and the tenant 1 pass would write two or more networks
    into tenant 1, which it does only when tenant 1 holds two or more, or holds none while the inventory lists two or
    more, the baseline's step 2 needs to know which HOST network the play reaches the edge on. Where tenant 1 holds a
    network, a second tenant's own network is not in the pass; the baseline's step 3 adds it. With O(management_network)
    unset, the module infers it from this edge, as the network that carries the play's address there, and returns it as
    RV(management_network); O(management_network) says when it can. It fails when it cannot place the address. The
    message starts "the replay's tenant 1 pass would write networks", names them, says why the module cannot tell, and
    says to set C(qumulo_management_network) to the id of the network C(qumulo_api_host) is on. The reasons are that
    this edge does not answer its network status, that its network status
    read failed (the reason is "this edge's network status read failed", then the error), that it holds two HOST
    networks and the play reaches it on the host's own address ("this edge holds HOST networks 0 and 1 and the play
    reaches it on the host's own address, A, which the network status does not place on any one of them"), that the
    status does not show the address ("this edge's network status places the play's address on no one network"), that
    the status shows the HOST network it would name served on no device ("this edge's network status shows network N
    served on no device"), and that C(qumulo_api_host) resolves to no address.
  - Where this edge holds two or more tenants and its network status cannot place the play's address among two or more
    HOST networks, the module takes as candidates the HOST networks held by a tenant that has on a switch the play's
    REST needs, C(rest_api_enabled) or, for cluster port 443, C(web_ui_enabled), either of the two on port 443 with no
    cluster port. A tenant that gives no switch counts as on. One candidate is the play's network. This applies when
    the pass writes two or more networks and, with O(management_network) unset, when it writes one network on an edge of
    two or more HOST networks.
  - On the same kind of edge, fails when the play reaches this edge on a network the pass does not write, which is one
    the inventory lists for no tenant that stays or lists under a second tenant, and this edge's network status or its
    tenants' switches place it there. The message starts "the play reaches this edge on network N" or "the play reaches
    this edge on one of networks N and M", then "which the replay's tenant 1 pass does not write before it creates
    tenant X, so the baseline's step 2 would refuse the create after the destroy", and ends with the ways that keep the
    play's connection, by what this edge does with each network the pass writes. C(docs/explanation/rebuilds.md) says
    what each way costs, and C(docs/reference/troubleshooting.md) says which message gives which.
  - Each of those two messages comes after any drift, in the place of the "the replay would create tenant" message, and
    O(ignore_drift) does not waive either.
  - Where the replay creates a tenant, the tenant 1 pass writes one network, O(management_network) is unset, this edge
    holds two or more HOST networks, and the play reaches it on the host's own address, which neither the status nor the
    switches place, the module passes and warns. The warning starts "qumulo_management_network is unset, and this edge
    holds HOST networks". It also warns when O(api_host_after), which is not C(qumulo_api_host)'s own address, is a host
    address by this edge's network status that no range of this edge's network document or of step 3's holds, after a
    one-network pass on an edge of two or more HOST networks; that warning starts "qumulo_api_host_after,". Each warning
    is in RV(unconfirmed), and is not a refusal.
  - On the same kind of edge, when the replay creates a tenant and the tenant 1 pass writes a network, fails when
    O(management_network) names a network the pass does not write, however many networks the pass writes, whether
    the inventory lists it for no tenant that stays or for a tenant whose network the baseline's step 3 adds only
    after that create, and when it is declared with no network, as O(management_network) describes.
  - B(Step 2 of the replay.) On an edge that forms host-managed again, fails when step 2 of the replay's tenancy step
    would refuse after the destroy. The module runs step 2 itself, the C(plan) behind M(qumulo.cluster.tenancy_plan),
    as the replay runs it. Where the tenant 1 pass runs, which is when the replay creates a tenant and the pass has a
    network to write, the replay runs step 2 twice, and so does the module. The first run is the pass's, on the newly
    formed edge, which holds tenant 1 as V(Default) with every service on, the factory share and export, and no
    frontend network. The second is the baseline's, on the edge as the pass leaves it, which holds tenant 1 under the
    name the pass gives it, every service on, and every network the pass writes, a backend bond one included, as the
    network write puts it in tenant 1 when the edge has one tenant (G-TENANT-BACKEND). Where the replay runs no pass,
    which is a replay that creates no tenant, the baseline's step 2 still judges the newly formed edge, so the module
    runs the baseline's run once, on the edge as it forms (tenant 1 as V(Default), every service on, the factory share
    and export, no frontend network), with no network status for the writes made on C(qumulo_api_host). On managed
    networking the module runs only part of step 2, as B(Step 2 on managed networking.) says. The module makes no cloud
    refusal, since an edge is never a cloud cluster, and does not detect a controller with no route to tenant 1's
    networks. O(allow_management_disruption) does not waive here every continuity verdict it waives in the baseline;
    see O(allow_management_disruption).
  - B(Step 2 on managed networking.) On an edge that forms on managed networking and whose network document has
    C(managed_interfaces), fails when the stages of step 2 up to step 3's network document would refuse after the
    destroy, which are the interface and network rules, such as a VLAN that C(frontend_vlans) declares and a tenant
    network gives as its C(vlan_id), and the NFSv4.1 refusal of nested exports. They include a refusal that the
    baseline's step 2 makes outside a rebuild too, where step 3 changes the network document and the run has two or
    more tenants at step 3, a network that step 3's document binds to a tenant but puts on no frontend bond, frontend
    VLAN or HOST network, such as a network of an acknowledged lost VLAN that the inventory lists flat with its
    tenant, since the newly formed edge has no VLAN to keep it on. Step 2's message starts "Step 3's network document
    puts network" and ends with the way out, to list the network under its tenant in O(tenants) with the C(vlan_id) of
    the VLAN that is to carry it, or to declare that VLAN carrying it in the C(frontend_vlans) of the
    C(managed_interfaces) of O(network); without V(interfaces) in O(owned_parts) it says instead to add V(interfaces)
    and list the network with a C(vlan_id). Where the frontend bond carries no other tenant's network, it also offers
    listing the network under its tenant with no C(vlan_id), which puts it on the frontend bond. Step 2 also refuses,
    before any write, a listed network that step 3 would send as V(STATIC) with no C(ip_ranges), or as V(HOST) with a
    C(netmask) and no C(floating_ip_ranges), the two shapes the cluster refuses at step 3's network write, after step
    3a has created the tenants. In a rebuild the module's own refusals of those shapes, which a later bullet gives,
    come first. The module runs those stages on a model of the newly formed edge, which holds network 1 on DHCP in
    tenant 1, alone on the frontend bond, with no VLAN, and this edge's bond settings, and leaves the backend bond
    empty. The message starts "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly
    formed edge, which holds network 1 on DHCP alone, step 2 says", comes after drift, and O(ignore_drift) does not
    waive it. Of the continuity verdicts that follow those stages, the module judges those on writes that leave one
    tenant, which ask only that tenant's switches whatever address the play is on, such as the only tenant turning
    C(rest_api_enabled) off, or C(web_ui_enabled) off on port 443 with no O(cluster_port), or deleting the tenant that
    leaves a created tenant alone, which has REST off unless its entry turns it on. It judges them with
    O(allow_management_disruption) off, as the same message says, and with it set it does not take the flag at its
    word for them, as O(allow_management_disruption) says. The verdicts on writes that leave two or more tenants need
    the new edge's addresses, so the replay gives them, and the flag still waives them there. Where this edge has no
    C(managed_interfaces), the module runs none of this, and the replay gives every refusal.
    C(docs/explanation/rebuilds.md) says why, and C(docs/reference/troubleshooting.md) has step 2's messages.
  - Each run reads its tenants and networks as the argument spec of M(qumulo.cluster.tenancy_plan) reads them, so a
    switch given as the string V(false) or as V(0) is off. Any other value that spec refuses fails the module before it
    reads the edge (C(docs/reference/troubleshooting.md) has the message). The pass's run takes the pass's own tenant 1
    and the networks the pass writes, with no shares, exports or factory defaults. The baseline's run also takes
    O(tenants), O(network), O(smb_shares), O(nfs_exports) and O(factory_defaults). Each takes C(api_host) and
    C(api_port), O(owned_parts), O(cluster_port), O(allow_management_disruption), O(nfs_settings) and the management
    network the replay passes, which is O(management_network) or the one the module infers, and the baseline's run
    takes O(api_host_after), which the replay's tenant 1 pass leaves unset. No run takes C(qumulo_cluster_kind), since
    an edge is never a cloud cluster. The module runs step 2 only when none of the refusals of the bullets above
    fired, the "the replay would create tenant" one and the ones about the management network. Drift, a gained tenant
    or network and unreplayable state do not stop it, and their reasons are joined with its message, which comes after
    them; O(ignore_drift) does not waive it.
  - Without V(networks) in O(owned_parts) the pass's run refuses a tenant 1 network, since the pass cannot add the
    network to the newly formed edge, and the C(qumulo.cluster.edge_rebuild) role always owns networks, so that case
    comes only from running the module on its own. C(docs/reference/troubleshooting.md) has each message of the runs of
    step 2.
  - The network status that step 2 takes for the new edge's is this edge's, since the new edge's can only be read after
    the destroy. The module reads this edge's C(/v3/network/status) for step 2 only where step 2's continuity rule
    would need it to place the play's address on a HOST network, which is with O(management_network) unset, no network
    inferred, as when the pass writes one network, and the play's address held by no network's ranges or by a HOST
    network. It reads it whether or not O(allow_management_disruption) is set, since the verdicts are judged with the
    flag off. With O(management_network) set, or with a network inferred, as when the pass writes two or more, step 2
    gets no status and trusts the set. Where the baseline's step 3 moves the play to C(qumulo_api_host_after), step 2
    judges the writes from step 3 on there, as the description of M(qumulo.cluster.tenancy_plan) says, and the module
    reads the status for them too, by the same rule, to place
    C(qumulo_api_host_after) on the network document step 3 leaves.
    This edge's status stands in for the new edge's unless step 2 would place the address on a HOST network this edge
    does not hold. That is the HOST network whose floating range holds the address, or, for an address no range holds,
    any HOST network of the new edge's document, among which the status chooses. Then the module reads no status, and
    step 2 takes it as unavailable. A HOST network unrelated to the address does not do that. A status read that fails,
    such as one the user is denied, counts as unavailable too, and the message names the error.
  - On the same kind of edge, fails when a network listed in the C(networks) of an entry of O(tenants) has C(vlan_id) or
    is C(type) V(STATIC), which step 2's host-managed check refuses of a tenant network. The module makes this check
    once it has read the edge's network document, before drift, and O(ignore_drift) does not waive it. The message
    starts "the replay onto the rebuilt edge would refuse the inventory" and goes on with the baseline's own, such as
    "network 0 of tenant it-one has vlan_id 10, but the host manages this cluster's networking, so a tenant network
    takes no VLAN. Remove vlan_id." A network in C(frontend_networks) of O(network) is not checked here. The check
    waits for the replay when O(network) declares C(managed_interfaces) and the tenant 1 pass runs, which writes them
    first.
  - Fails before it reads the edge when the inventory rules of the baseline's tenancy step would refuse the inventory,
    that is, its renames, its entries and tenant references, its claims, and its network rules that need no read.
    Examples are a flat share or export with neither C(tenants) nor C(tenant_id) once the replay has more than one
    tenant, counting the tenants the inventory creates, two entries of O(tenants) with one name, a key in a tenant's
    C(smb_settings) or C(nfs_settings) dict that the global settings do not take, an inventory that leaves no tenant,
    and two entries, or an entry and O(factory_defaults), that claim one share or export in one tenant. The network
    rules are that once a present tenant declares C(networks) every present tenant must, that a network is listed once,
    that an absent tenant's network is neither kept flat nor named by a flat C(tenant_id), and that a network on the
    backend bond of the C(managed_interfaces) of O(network) is neither listed under a tenant in O(tenants) nor given a
    C(tenant) in C(frontend_networks) (G-TENANT-BACKEND; O(owned_parts) says when). Tenant 1 declared V(absent) while
    no network is listed is refused too, since it holds the newly formed edge's networks, which the run keeps, and so
    is a network listed with no tenant while tenant 1 is declared V(absent), apart from one on the backend bond of the
    C(managed_interfaces) of O(network), with V(interfaces) owned, which takes no tenant. Most continuity checks
    need the new edge's addresses. On an edge that forms host-managed again, the module makes the other checks of step
    2, on the newly formed edge and, where the tenant 1 pass runs, on the edge the pass leaves, by running step 2, as
    the bullet that begins "Step 2 of the replay" says, and on one that forms on managed networking it runs part of
    step 2, as B(Step 2 on managed networking.) says. The message starts "the replay onto the rebuilt edge would refuse the inventory", and O(ignore_drift) does
    not waive it. The warnings of that step come back as module warnings prefixed "the replay onto the rebuilt edge".
    The module reads a tenant's C(name), C(previous_name), C(state) and network C(id), and the C(id) of each entry in
    the C(frontend_networks) of O(network), as the role's argument spec converts them, as the replay's
    M(qumulo.cluster.tenancy_plan) does, so a C(name) of V(5) is V("5") and a templated C(id) of V("5") is V(5). It does not convert the
    C(vlan_id) of C(frontend_vlans), which no argument spec types. A tenant's C(networks), or the C(frontend_networks) of O(network), that is not a list of
    entries, such as V("0") or V(["x"]), is refused with the message of "the replay's tenancy_plan would refuse qumulo_tenants or
    qumulo_network after the destroy", not a traceback.
    An entry of O(tenants) with no name, or one that is not a string once converted, or with a C(state) other than
    V(present) or V(absent), also fails before any read, with a message that names
    the entry, such as C(qumulo_tenants[0] gives no name). So does a listed network with no integer C(id), such as
    C(qumulo_network.frontend_networks[0] gives no id), and an entry of the C(frontend_vlans) of the
    C(managed_interfaces) of O(network) with no integer C(vlan_id), such as
    C(qumulo_network.managed_interfaces.frontend_vlans[0] gives no vlan_id); these messages do not carry the replay
    prefix. A flat entry's
    deprecated C(tenant_id) is read only for tenant 1; any other id is skipped with a warning, so the entry's share or
    export on the old edge is drift.
  - With V(interfaces) in O(owned_parts), fails before it reads the edge when the C(frontend_vlans) of the
    C(managed_interfaces) of O(network) declares one VLAN id twice, or declares a VLAN that carries a network the
    C(backend_bond_config) carries too. The message starts "the preflight refuses the inventory's interfaces, since it cannot tell how the rebuilt edge applies
    them", and O(ignore_drift) does not waive it. Without V(interfaces), step 3 sends no interfaces, and the module
    makes no such refusal.
  - Fails after it reads the edge's network document, before any other read and before drift, on a listed network sent
    with no tenant that the newly formed edge does not hold, when the replay has more than one tenant at the baseline's
    step 3, counting the tenants it creates and those it deletes only at the end. The message starts "the replay onto
    the rebuilt edge would refuse the inventory" and is the baseline's step 2 refusal; O(ignore_drift) does not waive
    it. The newly formed edge holds network 1 on managed networking, and on host-managed networking the networks the
    replay's tenant 1 pass writes. A network that the C(managed_interfaces) of O(network) puts on the backend bond is
    not refused, unless O(owned_parts) leaves out V(interfaces). C(docs/explanation/rebuilds.md) says which networks the
    newly formed edge holds.
  - Fails after it reads the edge's network document, before drift, on a listing of a network that the replay would
    fail on after the destroy, or that the module cannot judge. The cluster refuses a STATIC network with no
    C(ip_ranges), which the message opens "the replay's baseline would fail at its step 3, after the destroy", and a
    HOST network with a C(netmask) and no floating range, which it opens "the replay would fail at its first write of
    network". Whether the cluster takes the other shapes is not known, so the module refuses them too, and the message
    opens "the preflight refuses the inventory's networks, since it cannot tell how the rebuilt edge applies them".
    They are a STATIC network with no C(netmask), unless this edge holds that network so, floating ranges listed without
    the C(netmask) this edge gives the network, a DHCP network with a C(netmask) and no floating range where
    O(owned_parts) holds V(floating_ips) and this edge gives the network floating ranges, and, until it is measured how
    the cluster takes one, a V(HOST) network listed for an edge that forms on managed networking, unless this edge
    already holds that network as V(HOST); the message says to give the network type V(DHCP) or V(STATIC). Neither
    O(ignore_drift) nor O(acknowledge) waives any of them. A message that names a network's address ranges names the
    first ten and counts the rest, as C([10.0.0.1, 10.0.0.3, 10.0.0.5, 10.0.0.7, 10.0.0.9, 10.0.0.11, 10.0.0.13,
    10.0.0.15, 10.0.0.17, 10.0.0.19 and 90 more, which qumulo.cluster.network_info lists]).
    C(docs/reference/troubleshooting.md) has each message with its fix.
  - B(Unreplayable state.) Fails when the edge has state that the replay cannot create again, unless O(acknowledge)
    lists its area. V(network) is what the rebuilt edge keeps but forms differently. It keeps the networks the inventory
    lists, by id, and with none listed the networks the newly formed edge holds, which are network 1 on managed
    networking and none on host-managed networking. For a kept network, a field the inventory's listing leaves unset
    takes the newly formed edge's value, which for network 1 on managed networking is DHCP, named C(Default), with no
    ranges, and for any other network is nothing. The detail names each field this edge sets that is lost that way,
    with its value, as C(network 1 'corp' loses its name, netmask 255.255.255.0 and floating_ip_ranges [10.0.0.20-29]),
    in the order name, type, netmask, default_gateway, ip_ranges, floating_ip_ranges, naming the first ten address
    ranges of a field and counting the rest. A name is escaped, a quote or a backslash with a backslash, and a
    character that does not print, such as a newline, as C(\n). The name and type are compared
    where no network is listed, a STATIC network's netmask, default_gateway and ip_ranges where it stays STATIC or no
    network is listed, and the floating_ip_ranges, with a DHCP or HOST network's netmask beside floating ranges this
    edge gives, only where O(owned_parts) holds V(floating_ips). A part Terraform owns is not compared. Where
    O(owned_parts) leaves out V(floating_ips), as the role's does with V(network.floating_ips) in
    O(terraform_owned_areas), that is the floating ranges and the netmask beside them. With V(network) in
    O(terraform_owned_areas) nothing is listed, and only a STATIC network 1 is compared, for its type, netmask,
    default_gateway and ip_ranges but not its name. The failure message joins the
    details of this area with C(; ). A network the rebuilt edge lacks is drift, not this, however the inventory lists
    networks. V(network) is also a network the replay keeps that the old edge holds on its backend bond and that the
    C(backend_bond_config) of the C(managed_interfaces) of O(network) does not carry, a bond that counts only with V(interfaces) owned, since
    the rebuilt edge takes it off the backend bond, onto the frontend bond when it is listed under a tenant with no
    C(vlan_id) on a run that owns interfaces or when the inventory's C(frontend_bond_config) lists it, otherwise onto
    no interface. Its detail reads C(network 5 'backend' on the backend bond). V(network) is also a frontend VLAN of
    this edge that the replay does not create again and that carries a kept network or none; a VLAN is judged on the
    networks the rebuilt edge keeps, so a network of it that the rebuilt edge lacks, which the inventory leaves out, is
    drift only and the VLAN comes back from the network that stays. Its detail reads
    C(VLAN 42 (network_id 3 'tagged', mtu 1500\)), with C(secondary_network_id 4 'name') after the first network where
    the VLAN has one, no mtu where it has none, and C(VLAN 42 (no network, mtu 1500\)) for a VLAN that carries none. A
    VLAN that carries only networks the rebuilt edge lacks is drift, not this. A VLAN is left
    out when step 3 derives it, that is, each network it carries that the rebuilt edge keeps is listed under a tenant
    with that VLAN's C(vlan_id) and O(owned_parts) holds V(interfaces), or when the C(frontend_vlans) of the
    C(managed_interfaces) of O(network) declares a VLAN of that id that carries each such network, with V(interfaces)
    owned. V(network) is also a VLAN that step 3 derives from listings that give no C(mtu), where this edge's VLAN has
    one, since a tenant network's C(mtu) is its VLAN's and the newly formed edge has no VLAN to keep it from. Its detail
    reads C(VLAN 42 loses mtu 9000), and the remedy is to give network 3 (tagged) that C(mtu) in the inventory's
    listing, naming the first listing of the VLAN. A VLAN that the inventory declares keeps what it declares. Where a
    VLAN has an C(mtu), the remedies and drift hints that list its networks with its C(vlan_id) give the C(mtu) too, as
    C(vlan_id 42 and mtu 1500). V(kmip) is a
    key store other than the local one (G-KMS). V(replication) is a source or target relationship that
    O(replication_declared) does not declare, and any object relationship, each listed by its id, its peer's UUID and
    both paths (G-REPL-PEER). V(s3_keys) is any S3 access key and V(access_tokens) any access token (G-S3-KEY,
    G-TOKEN). V(local_data) is any file, link or other object outside the portal's spoke roots, and any snapshot. The
    files are counted from the cluster's aggregates, and a directory they count empty, as they may for some seconds
    after a write, is listed instead. Its details say C(files:) or C(snapshots:), and acknowledging the area gives up
    both. The C(snapshots:) detail gives the count and then names each snapshot by its id, name and source path, as
    C(id 3 'hourly_3' of /projects), without C(of <path>) for a snapshot whose status gives no source path. Past ten
    it names the first ten and ends C(... and N more; qumulo.cluster.snapshot_info lists them all). Which snapshots
    count is stated below.
  - B(Declared relationships.) A record matches an entry of O(replication_declared) by its side, its paths, and the
    peer's UUID, the current one or one of its previous ones. A relationship it declares with the edge as its target is
    replayable only while the edge's record is ESTABLISHED with its directory read-only and the source host's record of
    the same id is ESTABLISHED; its target directory is then not local data. In any other state, its directory is local
    data, listed whatever it holds, with a detail naming both records' states. A relationship it declares with the edge
    as its source, whose record is live, is held at the replay while the target holds a replica; its source directory is
    local data as any other, and the detail says whether the target host still holds a live replica. One whose record is
    ENDED or pending needs V(replication) acknowledged, since a declaration explains only a live record.
  - B(A rebuilt peer.) A record that names a previous UUID of its peer was made before the peer was rebuilt, and the
    detail says which previous UUID it names. With the edge as its source it is held. With the edge as its target, its
    outcome is V(only_copy). Its directory is local data, listed whatever it holds, and it is listed under
    V(replication) too, so both areas must be acknowledged. When the edge's record allows the source's restore
    (ESTABLISHED, read-only, with a recovery point) and the entry's C(peer_replication_address) is an IP literal, the
    detail names that restore first, the source's second pass for a source in C(qumulo_edges),
    C(playbooks/replication_restore.yml) for any other.
  - A record of a declared relationship whose peer UUID the peer host's inventory does not hold, current or previous,
    as before a rebuilt peer's host_vars_patch is applied, needs V(replication), and the detail says to apply that
    patch.
  - A snapshot whose owners are all replayable relationships, or held relationships out of the edge whose target holds
    a live replica, is not local data. Neither is a snapshot that is being deleted, which the snapshot status shows
    with C(in_delete) true.
  - O(ignore_drift) never waives an area. Each acknowledged area that holds such state is returned in RV(acknowledged).
  - Names compare as the server compares them. Share names ignore case, and export paths the edge reports ignore a
    trailing slash, each within its tenant. Local user and group names ignore case. Quota and portal root paths ignore
    a trailing slash. Tenant names compare exactly.
options:
  tenants:
    description:
      - The inventory's C(qumulo_tenants), as it is, present or absent. The entries are as the variables of
        C(qumulo.cluster.cluster_baseline) describe them, and the baseline's tenancy step reads them the same way.
      - A tenant the edge holds that the replay does not build again as the edge holds it is drift. An entry whose
        C(previous_name) the edge holds, while the edge does not hold its C(name), is a rename the inventory declares,
        so the edge's tenant of the old name is read by the new name, and so are its shares and exports. An entry whose
        name the edge already holds records a rename already done, and its previous name is ignored. An entry with
        C(state) of V(absent) renames nothing.
    type: list
    elements: dict
    default: []
  smb_shares:
    description:
      - The inventory's C(qumulo_smb_shares), as it is, present or absent. The entries are those of
        M(qumulo.cluster.smb_share), plus C(tenants) as the baseline reads it. The shares nested in an entry of
        O(tenants) are read with it, and are not passed here.
      - A flat entry is in each tenant its C(tenants) lists, in every tenant the inventory declares present for V(all),
        and absent in each tenant declared absent. One with neither C(tenants) nor C(tenant_id) is in the rebuilt
        edge's only tenant; once the replay has more than one tenant, counting the tenants the inventory creates, the
        module refuses it, as the baseline does. Its deprecated C(tenant_id) is read only for tenant 1; any other id is
        skipped with a warning.
    type: list
    elements: dict
    default: []
  nfs_exports:
    description:
      - The inventory's C(qumulo_nfs_exports), as it is, present or absent. The entries are those of
        M(qumulo.cluster.nfs_export), plus C(tenants) as the baseline reads it. The exports nested in an entry of
        O(tenants) are read with it, and are not passed here.
      - A flat entry is placed in a tenant as for O(smb_shares).
    type: list
    elements: dict
    default: []
  factory_defaults:
    description:
      - The inventory's C(qumulo_factory_defaults), as it is. The replay reads it as the baseline does. V(absent) for
        O(factory_defaults.smb_files_share) or O(factory_defaults.nfs_root_export) claims tenant 1's C(Files) share or
        C(/) export for removal, so an entry that also declares that share or export in tenant 1 claims one pair twice,
        and the module fails as the replay would. A key left unset, like one set to V(present), claims nothing.
    type: dict
    suboptions:
      smb_files_share:
        description: What becomes of the factory C(Files) share in tenant 1.
        type: str
        choices: [present, absent]
      nfs_root_export:
        description: What becomes of the factory C(/) export in tenant 1.
        type: str
        choices: [present, absent]
  network:
    description:
      - The inventory's C(qumulo_network), as it is, or null when the inventory declares none. The replay reads it as
        the baseline does, and the module uses it for the V(tenant_networks) and V(unbound_networks) drift areas.
    type: dict
  owned_parts:
    description:
      - The parts of the network document the replay's baseline writes. The C(qumulo.cluster.edge_rebuild) role passes
        the baseline's C(cluster_baseline_owned_parts), the list the baseline gives M(qumulo.cluster.tenancy_plan).
      - An entry of O(tenants) that declares C(networks) while this leaves out V(networks) is refused before any read,
        since the run cannot give a network to a tenant. So is a listed network with C(floating_ip_ranges) while this
        leaves out V(floating_ips). While this holds V(interfaces), a network on the backend bond of the
        C(managed_interfaces) of O(network) that is listed under a tenant or with a C(tenant) in C(frontend_networks) is
        refused before any read. The C(qumulo.cluster.edge_rebuild) role's list always holds V(networks).
    type: list
    elements: str
    choices: [interfaces, networks, floating_ips]
    default: [interfaces, networks, floating_ips]
  management_network:
    description:
      - The ids of the networks this play reaches the edge on, as the baseline reads C(qumulo_management_network). The
        C(qumulo.cluster.edge_rebuild) role passes C(qumulo_management_network) as step 2 of the baseline reads it, a
        single id as a list of one, and leaves this option out when the variable is unset, null or V(""). This option
        set to null counts as unset.
      - On an edge that forms host-managed again, when the tenant 1 pass writes two or more networks, which it does only
        when tenant 1 holds two or more, or holds none while the inventory lists two or more, and the replay creates a
        tenant, this overrides the network the module infers from the old edge, which RV(management_network) returns
        when this is unset. The module infers it for an old edge with one HOST network whose network status answers, as
        when the inventory adds a network, and for an old edge of two or more tenants whose tenants' REST switches leave
        the play one HOST network, as the description of the module says. Where the pass writes one network and the old
        edge holds two or more HOST networks, it makes the same inference only to judge whether the play is on the
        network the pass writes, and RV(management_network) stays null. When the two disagree, the module warns
        "qumulo_management_network names network 1, but the play reaches the old edge on network 0; the replay uses qumulo_management_network".
        Where the old edge puts the play on a network the pass does not write, and the inventory lists that network
        under that id, the module fails instead, with a message that starts "qumulo_management_network names network 0,
        but the play reaches this edge on network 1". With
        neither this nor an inference the module fails, with a message that starts "the replay's tenant 1 pass would
        write networks", or, when the play reaches the old edge on a network the pass does not write, "the play reaches
        this edge on network" or "the play reaches this edge on one of networks". Where the pass writes one network and
        neither the old edge's status nor its switches place the play, it passes with a warning, which setting this
        clears.
      - With this set, step 2 gets no network status for the writes made on C(qumulo_api_host); the description of the
        module says when the module reads one.
      - On that edge, when the replay creates a tenant and the tenant 1 pass writes a network, an id that the pass does
        not write fails too, and C(docs/explanation/rebuilds.md) says why. An id that the inventory lists for no tenant that
        stays gets a message that starts "qumulo_management_network names" and goes on "which the inventory lists for no
        tenant that stays". Where the old edge holds every network named, it ends with the ways
        that the "the play reaches this edge on network" message gives, as the unset variable gets them for a play on that
        network. Where it lacks any of them, it ends "This edge does not hold network N either, so the play does not reach
        it there", naming those, and says to set the variable to the id the inventory gives the network
        C(qumulo_api_host) is on, or to leave it unset for the module to find that network on the old edge. An id that
        step 3 adds later, such as a second tenant's own network, gets one that starts
        "qumulo_management_network names" and goes on "but the replay's tenant 1 pass writes only". A value declared
        with no network, V([]), fails as well, with a message that starts "qumulo_management_network is declared with no
        network", since step 2 would refuse it at the create after the destroy. Like the one above, each comes after any
        drift and O(ignore_drift) does not waive it.
    type: list
    elements: int
  cluster_port:
    description:
      - The inventory's C(qumulo_cluster_port), which the replay's baseline passes M(qumulo.cluster.tenancy_plan) as
        O(qumulo.cluster.tenancy_plan#module:cluster_port). It decides which tenant switch step 2's continuity rule
        judges for the play's connection, C(web_ui_enabled) when it is 443, C(rest_api_enabled) otherwise. Unset, the
        rule judges C(rest_api_enabled), and both switches when the play connects on port 443.
      - The module uses it only in the step 2 it runs. The C(qumulo.cluster.edge_rebuild) role leaves it unset when
        C(qumulo_cluster_port) is unset or null.
    type: int
  allow_management_disruption:
    description:
      - The run's C(qumulo_allow_management_disruption), given with C(-e), which the replay's baseline passes
        M(qumulo.cluster.tenancy_plan) as O(qumulo.cluster.tenancy_plan#module:allow_management_disruption). When true,
        the baseline's step 2 skips the continuity rule's verdicts, and the replay then goes on past a write that cuts
        its connection.
      - On an edge that forms on managed networking and whose network document has C(managed_interfaces), in the
        predestroy phase, the module does not take the flag at its word for the continuity verdicts on writes that
        leave one tenant. It judges each with the flag off, on the newly formed edge, and refuses one that would or
        could cut the replay off after the destroy, since such a verdict holds on every address the play could connect
        on, so connecting again to O(api_host_after) does not keep the connection. For a write that leaves two or more
        tenants there, which needs the new edge's addresses, on an edge with no C(managed_interfaces), and in a replay
        run on its own, the flag skips the verdicts as in the baseline.
      - On an edge that forms host-managed again, in the predestroy phase, the module does not take the flag at its
        word either. It runs step 2 with the flag as given for step 2's refusals other than the continuity verdicts, such as
        step 3's check that the network document keeps the address of C(qumulo_api_host), which with the flag asks only
        for O(api_host_after) where C(qumulo_api_host) is an IP address and, for a name, refuses a document that drops
        one of its addresses while O(api_host_after) is unset, with the flag or without it. It also judges each
        continuity verdict that the flag would skip with the flag off, each on the address the replay makes that write
        on, and refuses one that would or could cut the replay off after the destroy. Step 2 decides that address, as
        the description of M(qumulo.cluster.tenancy_plan) says. The tenant 1 pass's writes and the baseline's step 3a
        writes are judged on C(qumulo_api_host), and step 3 (the network write), 3b and 20a on C(qumulo_api_host_after)
        where it is set and the baseline's step 3 writes a change. Where the module cannot place O(api_host_after) for
        them, it refuses with step 2's message for that, in its usual wording, which does not offer the flag and, where
        the network status that would place it is unavailable, asks for one on a network this edge holds or in the
        ranges of a network that is not HOST. It refuses with the flag set a step 3 whose document drops
        O(api_host_after), or removes the network the status places it on, too, as step 2 does.
        C(docs/reference/troubleshooting.md) has the messages.
    type: bool
    default: false
  api_host_after:
    description:
      - The inventory's C(qumulo_api_host_after), which the replay's baseline passes M(qumulo.cluster.tenancy_plan) as
        O(qumulo.cluster.tenancy_plan#module:api_host_after). Step 2 checks that step 3's network document keeps the
        address of C(qumulo_api_host), and that of O(api_host_after) where step 3 moves the play there. With
        O(allow_management_disruption) it lets step 2 accept a document that drops the address of C(qumulo_api_host),
        where that is an IP address.
      - Where the baseline's step 3 changes the network document, the replay connects to it from step 3 on, whether or
        not the change drops C(qumulo_api_host), as O(qumulo.cluster.network_config#module:api_host_after) says. The
        module runs step 2 itself, with this edge's network status standing in for the new edge's to place it, so
        without O(allow_management_disruption) it refuses before the drain what the replay's step 2 refuses on it. It
        judges whether step 3's document drops it, where it is not C(qumulo_api_host)'s own address, against this
        edge's network document, not the newly formed edge's, and after a tenant 1 pass it offers as the remedy an
        address in the floating range of a network the pass writes, where step 3's document holds a HOST network the pass
        does not.
        O(allow_management_disruption) says what the module judges with the flag set.
      - The module uses it only in the step 2 it runs. The C(qumulo.cluster.edge_rebuild) role leaves it unset when
        C(qumulo_api_host_after) is unset or null.
    type: str
  nfs_settings:
    description:
      - The inventory's C(qumulo_nfs_settings), which the replay's baseline passes
        M(qumulo.cluster.tenancy_plan) as O(qumulo.cluster.tenancy_plan#module:nfs_settings).
        Every run of step 2 takes it, so the refusal of nested exports where C(qumulo_nfs_settings) turns NFSv4.1 on
        comes before the drain.
      - The C(qumulo.cluster.edge_rebuild) role passes it with its null values dropped, and leaves it out when
        C(qumulo_nfs_settings) is unset or null.
    type: dict
  terraform_owned_areas:
    description:
      - The areas Terraform owns, as the baseline's ownership step records them from C(qumulo_terraform_owned_areas), or,
        without it, from C(qumulo_managed_by). The C(qumulo.cluster.edge_rebuild) role passes them as
        C(cluster_baseline_owned).
      - Only V(network) is read. With it listed, the refusal of an inventory that lists no network for a tenant that
        stays, on an edge whose networking the host manages, ends by saying to take V(network) out of
        C(qumulo_terraform_owned_areas) for the rebuild, to list the edge's HOST network under a tenant in O(tenants) or
        in C(qumulo_network.frontend_networks), and to put V(network) back in C(qumulo_terraform_owned_areas) and remove
        the listing in the same change. The drift hint for an inventory that lists no network ends with the same remedy,
        or, if Terraform writes these networks on the new edge, O(ignore_drift), which waives every drift that message
        reports; the hint leaves that sentence out where this refusal applies, since O(ignore_drift) does not waive it.
        The remedy of the V(network) unreplayable area ends with the same way out.
        The baseline's ownership step refuses C(qumulo_network) and a C(networks) key under a tenant while Terraform
        owns the area. Without V(network), the refusal says to list the HOST network.
    type: list
    elements: str
    default: []
  quotas:
    description: The paths of the directories whose quotas the inventory declares, present or absent.
    type: list
    elements: str
    default: []
  snapshot_policies:
    description: The snapshot policy names the inventory declares, present or absent.
    type: list
    elements: str
    default: []
  local_users:
    description: The local user names the inventory declares, present or absent.
    type: list
    elements: str
    default: []
  local_groups:
    description: The local group names the inventory declares, present or absent.
    type: list
    elements: str
    default: []
  portal_roots:
    description: The spoke root paths the inventory declares for the edge's portal.
    type: list
    elements: str
    default: []
  portal_hub_roots:
    description:
      - The hub root path the inventory declares for each spoke root of O(portal_roots), keyed by the spoke root path.
      - A spoke root of the edge that the inventory does not declare may be a root of O(portal_roots) that the portal
        lacks, moved when a directory above it was renamed. With this option the drift reason says so, by the rule of
        M(qumulo.cluster.portal_spoke), and names the listed root. A listed root that has no usable hub root here gets
        no such sentence. Unset, the reason does not say it.
      - The C(edge_rebuild) role passes it from C(qumulo_portal.roots).
    type: dict
    default: {}
  portal_type:
    description:
      - The type the inventory declares for the edge's portal. When the edge's portal that holds one of O(portal_roots)
        has a type that is not V(read_write) and differs from this one, such as one a person paused by hand, that type
        is drift in the V(portal_type) area, since the replay sets the declared one and the edge's type is lost.
        O(ignore_drift) waives it.
      - A portal that is V(read_write) is never V(portal_type) drift, whatever type the inventory declares, since the
        rebuilt edge comes back in the declared type, so declaring V(paused) for a V(read_write) edge passes and the
        edge comes back paused.
      - A portal that is pausing or suspending is judged, and named, by the type it is moving to, as the portal modules
        judge it.
      - A V(read_only) portal to a hub in O(drains_started) is not drift, whatever this is.
      - Unset, or with no O(portal_roots), the type is not compared. The C(edge_rebuild) role passes it when the edge
        declares C(qumulo_portal), and V(read_write) when that declares no type.
    type: str
    choices: [read_write, read_only, paused, suspended]
  drains_started:
    description:
      - The cluster UUIDs of the hubs of the portals whose drain an earlier predestroy run of this edge started, compared
        without regard to case. The drain makes a portal read-only before it deletes the spoke's side, so a rerun after a
        drain that stopped between the two finds the portal read-only.
      - A portal that holds one of O(portal_roots), reads V(read_only), as a QUIESCING one does within seconds,
        and is to a hub in this list is not V(portal_type) drift. A portal of another type, such as V(paused), and a
        V(read_only) portal to a hub not in this list are still judged as O(portal_type) says.
      - The C(qumulo.cluster.edge_rebuild) role passes the hubs that the newest predestroy record of the edge names in
        C(drains_started) and not among the portals it finished, and an empty list when there is none. The drain writes
        that record before it starts each portal's drain. It has no effect while O(portal_type) is unset or
        O(portal_roots) is empty.
    type: list
    elements: str
    default: []
  declared_absent:
    description:
      - What the inventory declares absent, each area under its own key, as in the example. One that the edge still
        holds is drift, since the edge then differs from its inventory. Tenants, shares and exports say C(state)
        V(absent) in their own entries instead.
    type: dict
    suboptions:
      quotas:
        description: The paths of the directories whose quotas the inventory declares absent.
        type: list
        elements: str
        default: []
      snapshot_policies:
        description: The snapshot policy names the inventory declares absent.
        type: list
        elements: str
        default: []
      local_users:
        description: The local user names the inventory declares absent.
        type: list
        elements: str
        default: []
      local_groups:
        description: The local group names the inventory declares absent.
        type: list
        elements: str
        default: []
  network_declared:
    description: Not read. The module accepts it, so that a task that passes it still runs.
    type: bool
    default: false
  acknowledge:
    description: Areas of unreplayable state to rebuild without. The rebuild report lists what each needs by hand afterwards.
    type: list
    elements: str
    choices: [network, kmip, replication, s3_keys, access_tokens, local_data]
    default: []
  replication_declared:
    description:
      - The replication relationships the inventory declares present with this edge as their source or their target,
        each with what its peer's inventory host reports. The C(qumulo.cluster.edge_rebuild) role reads the peers with
        C(qumulo.cluster.replication_info), once per peer host.
    type: list
    elements: dict
    default: []
    suboptions:
      side:
        description: The edge's side of the relationship.
        type: str
        required: true
        choices: [source, target]
      peer_host:
        description: The peer's inventory host, for the messages.
        type: str
        required: true
      peer_cluster_uuid:
        description: The peer's cluster UUID, the target's for a V(source) entry and the source's for a V(target) one.
        type: str
        required: true
      source_path:
        description: The relationship's source path.
        type: str
        required: true
      target_path:
        description: The relationship's target path.
        type: str
        required: true
      peer_previous_cluster_uuids:
        description:
          - The peer's previous cluster UUIDs, from its host's C(qumulo_previous_cluster_uuids). A record that names one
            of them is the record of a relationship made before the peer was rebuilt.
        type: list
        elements: str
        default: []
      peer_relationships:
        description:
          - The peer's status records on its own side, as C(qumulo.cluster.replication_info) returns them, its
            C(source_relationships) for a V(target) entry and its C(target_relationships) for a V(source) one. Null
            when the peer did not answer, which makes a V(target) entry local data and gives a V(source) one no
            replica to restore from.
        type: list
        elements: dict
      peer_replication_address:
        description:
          - The peer host's C(qumulo_replication_address). With V(peer_in_edges), it decides whether a V(target) entry's
            V(only_copy) detail names the source's restore first; that restore needs an IP literal.
        type: str
      peer_in_edges:
        description: Whether the peer host is in C(qumulo_edges), whose restore is its second pass.
        type: bool
        default: false
  ignore_drift:
    description: Report drift without failing. Unreplayable state still fails unless O(acknowledge) lists its area.
    type: bool
    default: false
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
  - qumulo.cluster.attributes.info_module
notes:
  - "API: GET /v1/multitenancy/tenants/, /v3/smb/shares/, /v3/nfs/exports/, /v1/files/quotas/status/,
    /v3/snapshots/policies/status/, /v1/users/, /v1/groups/, /v2/portal/spokes/ with the attributes of each spoke root,
    /v3/network, /v2/encryption/key-store/status, /v2/replication/source-relationships/status/,
    /v2/replication/target-relationships/status/, /v3/replication/object-relationships/, /v1/s3/access-keys/,
    /v1/auth/access-tokens/, /v1/files/%2F/aggregates/ and those of each directory above a spoke root,
    /v1/files/{ref}/entries/ of a directory the aggregates count empty, and /v4/snapshots/status/."
  - Needs the tenant list, which needs PRIVILEGE_TENANT_READ; a failure to read it fails the task.
  - "Registers: G-KMS, G-REPL-PEER, G-S3-KEY, G-TOKEN."
"""

EXAMPLES = r"""
# These tasks carry no connection options, except where a task names another cluster. Each takes them from the play
# host's qumulo_* variables or, under a module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from
# that header; for a host with none of the variables, from the QUMULO_* environment variables.
- name: Check that the edge holds nothing its inventory does not declare
  # The edge_rebuild role passes the inventory's tenants, shares, exports, factory defaults and network as they are, so
  # the preflight reads them as the replay's baseline will. Nested shares and exports stay inside their tenant's entry.
  qumulo.cluster.edge_rebuild_preflight:
    tenants: "{{ qumulo_tenants | default([]) }}"
    smb_shares: "{{ qumulo_smb_shares | default([]) }}"
    nfs_exports: "{{ qumulo_nfs_exports | default([]) }}"
    factory_defaults: "{{ qumulo_factory_defaults | default({}) }}"
    network: "{{ qumulo_network | default(none) }}"
    quotas: "{{ qumulo_quotas | default([]) | map(attribute='path') }}"
    snapshot_policies: "{{ qumulo_snapshot_policies | default([]) | map(attribute='policy_name') }}"
    local_users: "{{ qumulo_local_users | default([]) | map(attribute='name') }}"
    local_groups: "{{ qumulo_local_groups | default([]) | map(attribute='name') }}"
    declared_absent:
      quotas: >-
        {{ qumulo_quotas | default([]) | selectattr('state', 'defined') | selectattr('state', 'equalto', 'absent')
           | map(attribute='path') }}
      snapshot_policies: >-
        {{ qumulo_snapshot_policies | default([]) | selectattr('state', 'defined') | selectattr('state', 'equalto', 'absent')
           | map(attribute='policy_name') }}
      local_users: >-
        {{ qumulo_local_users | default([]) | selectattr('state', 'defined') | selectattr('state', 'equalto', 'absent')
           | map(attribute='name') }}
      local_groups: >-
        {{ qumulo_local_groups | default([]) | selectattr('state', 'defined') | selectattr('state', 'equalto', 'absent')
           | map(attribute='name') }}
    portal_roots: "{{ qumulo_portal.roots | default([]) | map(attribute='spoke_root') }}"
    acknowledge: [access_tokens]

- name: Check an edge of two tenants whose inventory declares a shared share and removes one
  # Each entry is as qumulo_tenants, qumulo_smb_shares and qumulo_nfs_exports hold it. projects is nested in
  # engineering, backups is in both tenants, and scratch is declared absent there. The edge's engineering tenant may
  # still be named eng; the preflight reads it as engineering, since the entry renames it. A tenant the edge holds and
  # these entries do not declare is drift.
  qumulo.cluster.edge_rebuild_preflight:
    tenants:
      - name: Default
      - name: engineering
        previous_name: eng
        smb_shares:
          - {share_name: projects, fs_path: /engineering/projects}
        nfs_exports:
          - {export_path: /builds, fs_path: /engineering/builds}
    smb_shares:
      - {share_name: backups, fs_path: /backups, tenants: [Default, engineering]}
      - {share_name: scratch, fs_path: /scratch, tenants: [engineering], state: absent}

- name: Check an edge of one tenant whose inventory removes the scratch share and an old user
  # A name declared absent is still listed with the others; the edge still holding it is drift. A flat share or export
  # with no tenants is in the rebuilt edge's only tenant; once the replay has a second tenant the baseline refuses
  # it, and so does the preflight, so name the tenants there.
  qumulo.cluster.edge_rebuild_preflight:
    smb_shares:
      - {share_name: projects, fs_path: /projects}
      - {share_name: scratch, fs_path: /scratch, state: absent}
    local_users: [svc_backup, build_old]
    portal_roots: [/hub-data]
    declared_absent:
      local_users: [build_old]

- name: Rebuild without the edge's snapshots and its files outside the spoke roots
  # Acknowledging local_data gives up both the files and the snapshots.
  qumulo.cluster.edge_rebuild_preflight:
    smb_shares:
      - {share_name: projects, fs_path: /projects}
    portal_roots: [/hub-data]
    acknowledge: [local_data]
  register: preflight

- name: List what the rebuild gives up, for the hand-off
  ansible.builtin.debug:
    msg: "{{ preflight.unreplayable | selectattr('area', 'in', preflight.acknowledged) | list }}"

- name: Read the peer's replication records, through the peer's own connection
  qumulo.cluster.replication_info:
    gather_subset: [source, target]
    api_host: hq01.example.com
    api_password: "{{ vault_hq01_admin_password }}"
    expected_cluster_uuid: 4b3c802f-8201-42b7-bb41-28f562cd8dfd
  register: hq01_replication

- name: Check an edge that is the target of a replication relationship the inventory declares
  qumulo.cluster.edge_rebuild_preflight:
    smb_shares:
      - {share_name: projects, fs_path: /projects}
    portal_roots: [/hub-data]
    replication_declared:
      - side: target
        peer_host: hq01
        peer_cluster_uuid: 4b3c802f-8201-42b7-bb41-28f562cd8dfd
        source_path: /projects
        target_path: /replicas/projects
        peer_replication_address: 10.0.0.10
        peer_in_edges: false
        peer_relationships: "{{ hq01_replication.replication.source_relationships }}"
  register: replication_preflight

- name: Show what the rebuild does with each replication relationship
  ansible.builtin.debug:
    msg: "{{ item.side }} {{ item.id }}: {{ item.outcome }}"
  loop: "{{ replication_preflight.replication }}"

- name: List what the inventory misses, without failing on it
  # Unreplayable state still fails unless acknowledge lists its area. This survey only reads, so it acknowledges
  # every area.
  qumulo.cluster.edge_rebuild_preflight:
    ignore_drift: true
    acknowledge: [network, kmip, replication, s3_keys, access_tokens, local_data]
  register: drift_survey

- name: Show each item the inventory misses
  ansible.builtin.debug:
    msg: "{{ item.area }}: {{ item.name }}{{ (' in tenant ' ~ item.tenant) if item.tenant is defined else '' }}"
  loop: "{{ drift_survey.drift }}"

- name: Collect what blocks a rebuild without stopping the play
  # A failure on drift, unreplayable state, the tenant 1 pass, the management network or the replay's step 2 still
  # returns drift, unreplayable, acknowledged and replication; a failure on an inventory the replay would refuse
  # returns none of them.
  qumulo.cluster.edge_rebuild_preflight:
    smb_shares:
      - {share_name: projects, fs_path: /projects}
  register: blockers
  ignore_errors: true

- name: Show the areas that would block the rebuild
  ansible.builtin.debug:
    msg: "{{ blockers.unreplayable | map(attribute='area') | unique | list }}"
  when: blockers is failed and blockers.unreplayable is defined
"""

RETURN = r"""
drift:
  description:
    - What the edge has that the inventory does not declare, or declares absent, each with its C(area), its C(name) and
      C(declared_absent). An entry of the V(smb_shares) or V(nfs_exports) area also has C(tenant), the name of the
      tenant the share or export is in, and its C(name) is the share's name or the export's path. An entry of the
      V(tenants) area has the tenant's name in C(name), and C(added) V(true) when it is a tenant the rebuilt edge would
      gain and the edge lacks. An entry of the V(unbound_networks) area, a network the edge holds in no tenant that the
      rebuilt edge lacks, as when the inventory leaves it out once it lists any network, has C(name), the network's id and its name, as in V(3 (spare\)),
      and neither C(tenant) nor C(added). An entry of the V(tenant_networks) area has C(tenant), the tenant's name, and
      C(name), the network's id and its name, as in V(2 (eng-net\)). It also has C(added) V(true) when the edge holds
      the network in no tenant and the rebuilt edge would put it in that tenant, whether the inventory lists it or lists
      no network. A tenant that the inventory's C(previous_name) renames, and its shares and exports, are named by the
      new name. An entry of the V(portal_type) area has the type the edge's portal has in C(name), such as V(paused),
      and C(declared_absent) V(false). A name is as the edge gives it, unescaped, where the failure message escapes it.
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: list
  elements: dict
  sample:
    - {area: tenants, name: Corp, declared_absent: false}
    - {area: tenants, name: Default, declared_absent: false, added: true}
    - {area: tenant_networks, tenant: eng, name: 2 (eng-net), declared_absent: false}
    - {area: unbound_networks, name: 3 (spare), declared_absent: false}
    - {area: tenant_networks, tenant: Default, name: 1 (Default), declared_absent: false, added: true}
    - {area: smb_shares, tenant: Default, name: scratch, declared_absent: false}
unreplayable:
  description:
    - State the replay cannot create again, each with its C(area) and a C(detail), acknowledged or not.
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: list
  elements: dict
  sample: [{area: access_tokens, detail: 2 access tokens}]
replication:
  description:
    - Each replication relationship the edge holds and what the rebuild does with it. Its C(outcome) is V(replayable),
      V(local_data), V(held), V(only_copy) or V(unreplayable); C(detail) says why.
    - Each has C(id), C(side), C(outcome) and C(detail). A source or target record also has C(peer_cluster_uuid),
      C(source_path), C(target_path) and C(state). An object relationship has C(side) V(object) and no more.
    - A declared one also has C(peer), the peer's record of the same id (C(state), C(recovery_point),
      C(error_from_last_job)), when the peer holds one and the record names the peer's current UUID.
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: list
  elements: dict
  sample:
    - {id: "4", side: target, peer_cluster_uuid: 4b3c802f-8201-42b7-bb41-28f562cd8dfd, source_path: /projects,
       target_path: /replicas/projects, state: ESTABLISHED, outcome: replayable, detail: "...",
       peer: {state: ESTABLISHED, recovery_point: "2026-11-01T10:00:00Z", error_from_last_job: null}}
acknowledged:
  description:
    - The areas in RV(unreplayable) that O(acknowledge) lists, sorted.
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: list
  elements: str
  sample: [access_tokens]
management_network:
  description:
    - The ids of the networks the replay uses as C(qumulo_management_network) for its tenant 1 pass and its baseline.
      They are O(management_network) when set, else the ids inferred from this edge, else null.
    - The inferred ids are the networks that carry the address of C(qumulo_api_host) on this edge. O(management_network)
      says when the module infers them. Null means it did not infer one.
    - With O(management_network) unset, it is null when the module fails on the tenant 1 pass, as when the inventory
      lists no network for a tenant that stays, and when it fails on the management network without having found one.
      With O(management_network) set, it is that value whenever it is returned.
    - The C(qumulo.cluster.edge_rebuild) role records it in the predestroy record as C(management_network), with the
      C(qumulo_api_host) the module found it by as C(management_api_host).
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: list
  elements: int
  sample: [1]
pass_model:
  description:
    - The edge the module takes the replay's tenant 1 pass to leave, on which it judges the baseline's step 2, as a dict
      of two keys. C(tenants) is the tenants as M(qumulo.cluster.tenant_info) returns them, and C(network) is the
      network document as the V(document) subset of M(qumulo.cluster.network_info) returns it.
    - The module builds it from the edge as it forms, tenant 1 with every service on and no frontend network, with
      tenant 1 under the pass's name and holding the networks the pass writes, as O(owned_parts) lets it write them. It
      reads nothing of the new edge, which does not exist yet, so it is the module's own account of what the pass
      leaves.
    - It is null where no pass runs, which is where the replay forms the edge on managed networking, creates no
      tenant, or has no network listed that stays. It is also null where O(owned_parts) leaves out V(networks), since
      the pass's own step 2 then refuses the networks it writes.
    - The C(qumulo.cluster.edge_rebuild) role records it in the predestroy record as C(pass_model). The rebuild report
      keeps, as C(baseline_step_2_reads), the tenants and the network document that the baseline's step 2 first read on
      the new edge after the pass, so that the two can be compared.
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: dict
  contains:
    tenants:
      description: The tenants of the edge the pass leaves, which is tenant 1 alone.
      type: list
      elements: dict
    network:
      description: The network document of the edge the pass leaves, with each network's C(tenant) set to its tenant's name.
      type: dict
  sample:
    tenants:
      - {id: 1, name: it-one, web_ui_enabled: true, rest_api_enabled: true, ssh_enabled: true, replication_enabled: true, nfs_enabled: true,
         smb_enabled: true, networks: [0], identity_config_id: 1}
    network:
      frontend_networks:
        - {id: 0, name: Default, type: HOST, tenant: it-one, tenant_id: 1, netmask: 255.255.255.0, default_gateway: null, ip_ranges: [],
           floating_ip_ranges: [10.20.0.50-10.20.0.53]}
      managed_interfaces: null
unconfirmed:
  description:
    - What the module passed without being able to tell whether the replay keeps its connection, one string per warning
      and empty when there is none. Each is a warning the module also gives, about a C(qumulo_management_network) left
      unset beside two or more HOST networks that neither the status nor the switches tell apart, or a
      C(qumulo_api_host_after) that this edge's status shows as a host address no range holds, and each ends with what
      settles it.
    - It holds what passed, and a refusal, such as one that says the module cannot tell, is never in it. A run the module
      refuses returns the entries of the checks it made that passed.
    - The C(qumulo.cluster.edge_rebuild) role names each entry in the predestroy phase, records the list in the
      predestroy record as C(unconfirmed), ends its closing message with it, and repeats the record's list in the rebuild
      report as the predestroy phase found it, so a variable set between the phases does not clear it.
  returned: success, and when the module fails on drift, unacknowledged unreplayable state, the tenant 1 pass, the management network or the replay's step 2
  type: list
  elements: str
  sample:
    - >-
      qumulo_management_network is unset, and this edge holds HOST networks 0 and 1, while the play reaches it on the
      host's own address, 192.0.2.11, which neither the network status nor this edge's tenants' switches place on one of
      them. The replay's tenant 1 pass writes only network 0, so the rebuild finishes if the play reaches this edge on
      network 0 and is cut off at step 3a, after the destroy, if it reaches it on network 1. Set
      qumulo_management_network to the id of the network qumulo_api_host is on
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource
from ansible_collections.qumulo.cluster.plugins.module_utils.network import PARTS
from ansible_collections.qumulo.cluster.plugins.module_utils.rebuild import Preflight
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy_plan import FACTORY_DEFAULTS_OPTIONS


def _names():
    return {"type": "list", "elements": "str", "default": []}


ARGUMENT_SPEC = {
    # The inventory's own entries, which tenancy_plan reads as the replay's baseline does.
    "tenants": {"type": "list", "elements": "dict", "default": []},
    "smb_shares": {"type": "list", "elements": "dict", "default": []},
    "nfs_exports": {"type": "list", "elements": "dict", "default": []},
    "factory_defaults": {"type": "dict", "apply_defaults": True, "options": FACTORY_DEFAULTS_OPTIONS},
    "network": {"type": "dict"},
    "owned_parts": {"type": "list", "elements": "str", "choices": list(PARTS), "default": list(PARTS)},
    "terraform_owned_areas": {"type": "list", "elements": "str", "default": []},
    "management_network": {"type": "list", "elements": "int"},
    "cluster_port": {"type": "int"},
    "allow_management_disruption": {"type": "bool", "default": False},
    "api_host_after": {"type": "str"},
    "nfs_settings": {"type": "dict"},
    "quotas": _names(),
    "snapshot_policies": _names(),
    "local_users": _names(),
    "local_groups": _names(),
    "portal_roots": _names(),
    "portal_hub_roots": {"type": "dict", "default": {}},
    "portal_type": {"type": "str", "choices": ["read_write", "read_only", "paused", "suspended"]},
    "drains_started": {"type": "list", "elements": "str", "default": []},
    "declared_absent": {
        "type": "dict",
        "apply_defaults": True,
        "options": {"quotas": _names(), "snapshot_policies": _names(), "local_users": _names(), "local_groups": _names()},
    },
    "network_declared": {"type": "bool", "default": False},
    "acknowledge": {"type": "list", "elements": "str", "choices": ["network", "kmip", "replication", "s3_keys", "access_tokens", "local_data"], "default": []},
    "ignore_drift": {"type": "bool", "default": False},
    "replication_declared": {
        "type": "list",
        "elements": "dict",
        "default": [],
        "options": {
            "side": {"type": "str", "required": True, "choices": ["source", "target"]},
            "peer_host": {"type": "str", "required": True},
            "peer_cluster_uuid": {"type": "str", "required": True},
            "peer_previous_cluster_uuids": {"type": "list", "elements": "str", "default": []},
            "source_path": {"type": "str", "required": True},
            "target_path": {"type": "str", "required": True},
            "peer_relationships": {"type": "list", "elements": "dict"},
            "peer_replication_address": {"type": "str"},
            "peer_in_edges": {"type": "bool", "default": False},
        },
    },
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), Preflight)


if __name__ == "__main__":
    main()
