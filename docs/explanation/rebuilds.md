<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Rebuilds

A rebuild replaces an unprotected edge with a newly formed one that has the same name and the same inventory entry.
It is not a repair of the old edge: the [edge_rebuild](../../roles/edge_rebuild/) role drains the old edge, which is then
destroyed and formed again, and the new edge is configured from the inventory.
This page explains why a rebuild is a replay of the inventory and not a copy of the edge, what a formation takes with it,
why the role checks and refuses as much as it does, and why it ends with a list of things for a person to do.

To rebuild an edge, see [Rebuild an unprotected edge](../how-to/edge-rebuild.md).
The variables, files and report fields are in [Playbooks and roles](../reference/playbooks-and-roles.md), and the
message texts are under [Rebuilds](../reference/troubleshooting.md#rebuilds) in the troubleshooting reference.

## Rebuild, clone and resize

Three operations can look alike, and each answers a different need.

- A rebuild replaces an edge that you keep running under the same name.
  It is needed when the cache has to shrink, because provisioned capacity never shrinks (G-CLAMP-SHRINK), when the edge
  needs a new platform, or when it needs a larger disk, because once the edge is formed its disk cannot be resized and
  no disk can be added.
- A [clone](../how-to/clone-edge.md) adds a second edge beside one you run.
  It is a separate cluster with a name and a UUID of its own, and it never claims to be the source: the source's UUID is
  never copied, nor are the UUIDs the source took over in a rebuild.
  It copies configuration only, no data.
- A [resize](../how-to/edge-sizing.md) raises the capacity clamp within the disk the edge already has, and forms
  nothing.
  A resize that would shrink the cache is a rebuild, and the `edge_cache_resize` role can start one.
  [Licensing and capacity](licensing-and-capacity.md) explains why the clamp is the lever and why an edge starts with a
  small one.

The rest of this page is about the first of the three.

## A formation makes a new cluster

[unprotected_edge_create](../../plugins/modules/unprotected_edge_create.py), the module that forms an unprotected edge,
accepts no UUID, so every formation gives the cluster a new one (G-UUID).
A "rebuilt edge" is therefore a different cluster that carries the old edge's name.
Everything the rest of the system keyed on the old UUID does not follow it.

| Keyed on the old UUID | What the rebuild does | Why |
|---|---|---|
| The hub's record of the edge's portal | Predestroy drains the portal and deletes both records. The replay deletes any record of the old UUID that the declared hub still holds, then the baseline pairs the new edge again and sets the declared `qumulo_portal.type`, `paused` or `suspended` included. | The hub keys the record on the spoke's UUID, never on a name, which its portals need not keep unique. The new edge has a different UUID, so it cannot take over the old record. |
| The license | The replay is the first of two passes, and the license for the new UUID comes in the second. | A license is bound to one UUID and only Nexus issues it (G-LICENSE). See [Licensing and capacity](licensing-and-capacity.md). |
| The Nexus registration | Predestroy removes it and, with `qumulo_nexus_api_token`, retires the old UUID. The replay retires it again, and the baseline registers the new edge. | A registration belongs to one cluster, and a join key is single-use (G-NEXUS-KEY). |
| The domain's computer account | Predestroy leaves the domain. The replay joins under the same name. | The cluster name is the account name, and it does not change. See [A computer account that outlives the edge](#a-computer-account-that-outlives-the-edge). |
| Access tokens | They are dead on the new edge. The preflight makes you acknowledge them, and the report lists them. | A token is bound to one cluster, and its secret was shown only once (G-TOKEN). |
| S3 access keys | The baseline makes a new key for each declared one. The report names each, with the file of its secret. | The cluster makes both the key's id and its secret and shows the secret once, and no route imports a known key (G-S3-KEY). |
| Replication relationships | A relationship the inventory declares is kept or held. One it does not declare is lost. | The target's UUID is part of the source's key (G-REPL-PEER). See [What a rebuild does to replication](#what-a-rebuild-does-to-replication). |
| Terraform's state of the edge | It still names the old UUID unless Terraform formed the new edge. | Terraform records the UUID when it forms the cluster (G-TF-STALE). See [Terraform forms the new edge](#terraform-forms-the-new-edge). |

A formation also creates things the old edge had no say in: the factory `/` export, the `Files` share, and the built-in
users and groups.
The replay cannot ask the formation to skip the export and the share (G-FACTORY), so the inventory has to say whether
each one stays, and a rebuild requires `qumulo_factory_defaults` to say it.
A rebuild never counts them as lost state, because every formation brings them back.

Every client of the edge's S3 keys then needs the new secret, and the report is where it is found.
A secret can only be handed over once, which is why the role writes it to a file and names the file, and does not
try to carry the old one across.
[State management](state-management.md#values-the-cluster-shows-once) explains the values the cluster shows once.

### How the inventory learns the new UUID

The inventory names the old edge by `qumulo_cluster_uuid`, and every record the role keeps is keyed on it.
After the formation the same variable has to name the new edge, so the replay ends by writing a report whose
`host_vars_patch` holds the new UUID and the old edge's UUID added to `qumulo_previous_cluster_uuids`.
The role does not edit `host_vars`.
It switches the play to the new UUID in memory, so that the rest of the run is checked against the right cluster, and the
file change is yours to apply.

The previous UUIDs are the memory of the rebuild.
A replication record made before the rebuild names the old UUID of its peer, and the role finds it by that list, at
whatever address the peer now has.
Until the patch is applied, a source host whose relationship points at the edge fails at the edge's identity guard,
because it still expects the old UUID.

Because one variable is the old edge before the patch and the new edge after it, a replay refuses a cluster whose UUID
is the one `qumulo_cluster_uuid` names: with the patch applied, that is the new edge, and replaying onto it would retire
it in Nexus and report it as replaced.
A replay that failed after the edge formed is finished by the baseline instead.

## The replay model: the inventory, never the edge

The role replays the inventory, never the state of the edge it destroys.
Three things make that the right model.

- The edge is gone by the time the replay runs.
  Whatever the replay reads has to come from somewhere that survives the reinstall, and the inventory is the place the
  collection treats as the source of truth.
- Some of what the old edge holds cannot be read back.
  Passwords, token secrets and S3 secrets are shown once or never, so a copy from the edge would be incomplete in the
  same places that matter most.
- A capture is a one-time import, and nothing replays one.
  After an [adoption](../how-to/adopt-a-cluster.md) the inventory leads, and an edge you may rebuild must declare every
  tenant, share, export, quota, snapshot policy and portal root it holds, as a fresh adoption does.

The consequence is a rule, and the role checks it before it drains anything: everything the edge holds must be in the
inventory first.

### The preflight

[edge_rebuild_preflight](../../plugins/modules/edge_rebuild_preflight.py) runs on the old edge before the drain.
It only reads, and it fails the rebuild, naming what it found, in two cases.

- **Drift** is state the edge holds that the inventory does not declare, or declares absent.
  The edge and the inventory disagree, and a rebuild would settle the disagreement by destroying the edge's side.
  The check makes you look first.
  The inventory can settle it by declaring the item or applying its absence, and `edge_rebuild_ignore_drift` accepts the
  loss.
  A portal's type is drift too when the rebuild would end it: the replay sets the declared `qumulo_portal.type`, so a
  pause made by hand while the inventory says `read_write` would end with the rebuild, and the preflight reports it in
  the `portal_type` area. A `read_write` portal loses nothing to another declared type, so an inventory that declares a
  pause for it passes and the rebuilt edge comes back paused. A `read_only` portal is not drift when the edge's newest
  predestroy record names its hub in `drains_started` and not among the portals it finished, a drain that record's run
  started and did not finish: the drain made it read-only, as
  [What survives: the drain](#what-survives-the-drain) says.
- **Unreplayable state** is state the replay cannot create again.
  Nothing waives it except naming its area in `edge_rebuild_acknowledge`.
  `edge_rebuild_ignore_drift` never covers it.

Both waivers, like the rest of the role's consents, are given with `-e` for the run that needs them, never in
`group_vars` or `host_vars`: the role ignores an inventory value and refuses a run whose inventory gives one.
[How long a consent lasts](refusals-and-guards.md#a-consent) says why.

The two have separate switches because they mean different things.
Drift is something the inventory could have said and did not, and one switch says you accept the loss, or a gain the
preflight reports: a tenant 1 the old edge lacked, or a network the old edge holds in no tenant that the rebuilt edge
puts in tenant 1.
Unreplayable state is something the inventory cannot say, so the acknowledgement is by area, and each acknowledged area
reaches the report as a hand-off.
A blanket flag would lose the names.

Tenant 1's factory `Files` share and `/` export, whatever tenant 1's name, the built-in `admin` and `guest` users and
the built-in `Users` and `Guests` groups are never drift, since every formation creates them again. A `Files` share or
`/` export in another tenant is drift like any other.

Tenants need care in a rebuild because the rebuilt edge is not the old one. Every formation creates tenant 1 as
`Default`, and the replay renames it only for a `qumulo_tenants` entry with `previous_name: Default`, so tenant 1
renamed by hand is drift until the inventory says so. Tenant ids are numbered again in the order the replay creates the
tenants, so the inventory names a tenant by its name. Release 0.3.0 removed `tenant_id`. The preflight refuses an
inventory that sets it, naming a tenant only for id 1, the one tenant the newly formed edge holds; a replay on its own
refuses it too, in its preconditions and before anything changes, and names no tenant. The preflight reads
`qumulo_tenants`, `qumulo_smb_shares`, `qumulo_nfs_exports`, `qumulo_factory_defaults` and `qumulo_network` as the
baseline will on a newly formed edge, matches each share and export within its tenant, and, before it reads the edge,
refuses an inventory that the baseline's tenancy step would refuse by its inventory rules, network rules that need no
read among them, and, where the run owns interfaces, a VLAN that `qumulo_network.managed_interfaces.frontend_vlans`
declares twice or declares with a network that `backend_bond_config` carries too. The preflight cannot tell how the
rebuilt edge applies either, the cluster's network validation does not reliably refuse them, and the replay would write
them at step 3, after the destroy, so it refuses rather than guess. One network rule needs a read of the edge's network
document, which tells how the edge forms again: the preflight refuses a network sent with no tenant that the newly
formed edge does not hold, once the replay has more than one tenant, as [A network sent with no
tenant](#a-network-sent-with-no-tenant) describes. From the same read it refuses a listing of a network that the replay
would fail on after the destroy or that the preflight cannot judge, as [What cannot be
replayed](#what-cannot-be-replayed) lists. Most continuity checks need the new edge's addresses. On an edge that forms
host-managed again, the preflight makes the other checks of step 2 by running it, as [Step 2 on the edge the pass
leaves](#step-2-on-the-edge-the-pass-leaves) says, and on one that forms on managed networking it runs the stages of
step 2 up to step 3's network document and the continuity verdicts on writes that leave one tenant, as [Step 2 on
managed networking](#step-2-on-managed-networking) says.

The replay also decides which tenant each network is bound to. A network listed under a `qumulo_tenants` entry's
`networks` is that tenant's. One in `qumulo_network.frontend_networks` is the tenant its `tenant` names. A listed
network sent with no tenant comes back in tenant 1, or the preflight refuses it; [A network sent with no
tenant](#a-network-sent-with-no-tenant) says which. When the inventory sets neither `qumulo_network.frontend_networks`
nor `networks` on any present `qumulo_tenants` entry, not even as an empty list, the replay keeps the newly formed
edge's networks, which are all tenant 1's, and does not replay a network the formed edge lacks; the preflight reports
each such network as drift, as [A network sent with no tenant](#a-network-sent-with-no-tenant) says. Once any network is
listed, an empty `networks` included, the replay keeps only the listed networks and removes the rest, so the listing has
to hold every network the edge keeps, and once a present tenant declares `networks`, every present tenant does, `[]` for
none. A network the old edge binds to a tenant the replay builds again, that the replay would not bind to it, is drift
in the `tenant_networks` area, since the inventory does not declare that binding; a tenant that is itself drift is
reported without its networks. A network the old edge holds in no tenant, one on the backend bond included, whose id the
listing leaves out is drift in the `unbound_networks` area, since the replay drops it and the inventory does not declare
that. A network on the old edge's backend bond counts as held in no tenant, since a backend network takes no tenant,
even where a cluster of one tenant shows it in its only tenant, so with networks listed it is never `tenant_networks`
drift. On a replay of one tenant at step 3, a network a tenant holds on the old edge's frontend that
`qumulo_network.managed_interfaces.backend_bond_config` puts on the backend bond is not `tenant_networks` drift either,
since the cluster shows it in its only tenant. That count is the replay's, not the old edge's: the newly formed edge's
tenant 1, under any rename and even when the inventory declares it absent, since the replay deletes it only at the end,
and the tenants the inventory creates. The id decides, because the rebuilt edge takes its network ids from the
inventory, so a network listed under another id is a different network and the old edge's id is the one reported. The
drift reason ends with where to list each, and for a network this edge carries on a frontend VLAN, on a run that owns
interfaces, to list it under its tenant with that `vlan_id`, and its `mtu` where the VLAN has one, so the replay derives
the VLAN as this edge has it. The reason writes each network's name escaped, as the `network` area's details do. The
replay leaves every frontend network in a tenant, as [A network sent with no tenant](#a-network-sent-with-no-tenant)
explains, and a backend one takes none. [Rebuild an unprotected
edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) has the keys.

An edge on host-managed networking forms again with no frontend network, and the baseline creates tenants before it
writes the network document, so on its own it would refuse the second tenant: with two tenants and no frontend network,
REST would listen on no network. So when the replay creates a tenant on such an edge, it first runs the baseline's
tenancy step with tenant 1 alone, holding tenant 1's own networks. Those are its entry's `networks` and the networks in
`qumulo_network.frontend_networks` that step 2 resolves to tenant 1 or to no tenant. Each is sent with no tenant, so
each lands in tenant 1. The baseline then creates the other tenants, and its step 3 adds their own networks and binds
each network to its tenant. Step 2 places the play on the one HOST network the pass leaves, from the newly formed edge's
network status, so tenant 1 on HOST 0 beside a second tenant on its own HOST 1 needs nothing inferred from the old edge
when the play reaches the edge on tenant 1's network. A play on the second tenant's network is not on the network step 2
places it on, and step 2 can't see that. The preflight reads this edge's tenants' REST switches to find the play's
network, refuses a play on a network the pass does not write, and warns where it cannot tell. [A play on a network the
pass does not write](#a-play-on-a-network-the-pass-does-not-write) has the rule and the ways through, and the
troubleshooting reference's [Rebuilds](../reference/troubleshooting.md#rebuilds) has the messages. Where the newly
formed edge doesn't answer its network status (G-NET-APPLY), step 2 cannot place the play and refuses the create after
the destroy unless `qumulo_management_network` is set. The preflight judges that case from this edge's status, as the
same section says. A host-managed cluster with two tenants declares the variable anyway
([Multitenancy](multitenancy.md)), and a rebuild keeps it when it names a network the pass writes.

Only when tenant 1 holds no network, as when it is declared absent, left undeclared or given `networks: []`, does the
pass send every network the inventory lists for a tenant that stays: those in `qumulo_network.frontend_networks` that
belong to no tenant or to a tenant that stays, and each present tenant's own `networks`. Every network then exists
before any create, and step 3 only binds each to its tenant. Tenant 1 is the tenant that holds them in the pass: the
entry renamed by `previous_name: Default`, or, when no present entry names it, as when it is declared absent, the
`Default` the edge forms with, which step 20a deletes, when the inventory declares it absent, after step 3 has bound the
networks. So an inventory that declares tenant 1 absent needs no rename. An inventory that lists no network for a tenant
that stays leaves the pass nothing to write, so the preflight, which decides with the replay's own rule, refuses it
before the drain, whatever `edge_rebuild_ignore_drift` says.

The pass writes two or more networks only when tenant 1 holds two or more, or holds none while the inventory lists two
or more. With two or more networks in tenant 1 after the pass, each is HOST, and the baseline's step 2 on the newly
formed edge may not be able to place the play's address among them. Then it needs `qumulo_management_network`. The old
edge can answer what the new one cannot, so, with the variable unset, the preflight reads the old edge. Where the pass
writes two or more networks, the replay creates a tenant and the edge forms host-managed again, the preflight places the
play's address on the old edge as the tenancy continuity rule does ([Multitenancy](multitenancy.md)): on the network
whose ranges hold the address, or, from the network status, on the document's one HOST network. Where the status cannot
place it among two or more HOST networks and the old edge holds two or more tenants, the old edge's tenants' REST
switches can, as [A play on a network the pass does not write](#a-play-on-a-network-the-pass-does-not-write) says. A
pass that writes one network on an old edge of two or more HOST networks, with the variable unset, is placed the same
way, but only to judge whether the play is on the network the pass writes: the replay needs no variable there, and the
record's `management_network` stays null. Where the variable is declared, the same reading also checks the declaration,
as [A play on a network the pass does not write](#a-play-on-a-network-the-pass-does-not-write) says.

That covers an old edge with one HOST network where the inventory adds a second, as long as the old edge answers its
network status (G-NET-APPLY), and an old edge of two or more tenants whose switches leave one HOST network for the play.
It does not cover an old edge that doesn't answer its network status, nor one that holds two or more HOST networks, is
reached on the host's own address, and either holds one tenant or has switches that leave the play no network, or two or
more that include one the pass writes. There the variable is still needed, apart from a pass of one network on an old
edge that answers its status, which the preflight passes with a warning that the variable clears. A floating
`qumulo_api_host` doesn't escape the refusal. A rebuild reaches the newly formed edge at `qumulo_api_host` before the
pass, and a host-managed edge that is newly formed or UNCONFIGURED has no Qumulo network, so it serves no floating
address; `qumulo_api_host` is a host address in a rebuild.

The network the preflight finds on the old edge is the one the replay needs because two things carry over to the rebuilt
edge. The rebuilt edge's ids are the inventory's, which the pass and the baseline's step 3 write. The host associates a
HOST network id with an interface when the node starts, and that association holds while the reinstall keeps the host's
interface setup. The preflight's binding-drift check holds the inventory's ids to the old edge's for every tenant that
stays.

The module returns it as `management_network`, which is `qumulo_management_network` when the inventory sets it, else the
inferred ids, else null. A null or `""` `qumulo_management_network` counts as unset, as the baseline reads it, so the
inferred network is used. The predestroy record keeps it as `management_network`, with the address the inference used
as `management_api_host`, which is `qumulo_api_host`. The replay takes the recorded network as
`qumulo_management_network` for the tenant 1 pass and the baseline when the inventory sets none or sets it to null or
`""`, and only while `qumulo_api_host` is still the recorded `management_api_host`. A reinstall that changes the address
may land the play on another network, and a wrong id could pass step 2's check on the wrong network. With another
address, or a record without `management_api_host`, the
replay passes no network and step 2 decides, as it does for a baseline. The report's `host_vars_patch` carries the
network when the inventory lacked it, so later baseline runs have it too. The variable overrides the inference. When the
two disagree, the preflight warns and the replay uses the variable, unless this edge puts the play on a network the
pass does not write, which is refused as [A play on a network the pass does not write](#a-play-on-a-network-the-pass-does-not-write)
says.

The preflight refuses when it has neither, before the drain and whatever `edge_rebuild_ignore_drift` says, because step
2 would refuse the create after the old edge is gone. The refusal gives the reason it cannot tell, which is one of
these:

- The old edge may not answer its network status (G-NET-APPLY), or its network status read failed.
- The old edge may hold two HOST networks while the play reaches it on the host's own address, which no network's ranges
  hold. The rule places that address from the status only on the document's one HOST network, since it does not read
  the network ids the status reports. For an address the status doesn't show, it places the address on no network.
- The HOST network it would name may be one the status shows served on no device, as step 2 would refuse it.
- `qumulo_api_host` may resolve to no address.

Where the pass writes two or more networks, the play may instead reach the old edge on a network the pass does not
write: network 0, say, which the inventory lists for no tenant that stays, or lists under a second tenant. The
baseline's step 2 judges the first create against the document the pass leaves, and step 3 adds the other networks only
after that create, so step 2 would refuse the create of the tenant after the destroy. The preflight refuses this with a
message of its own, not one of the reasons above, because setting `qumulo_management_network` to 0 would meet the
refusal of a variable that names a network the pass does not write. Where the inventory lists network 0 under a second
tenant, listing it under tenant 1 would instead be `tenant_networks` drift for a network the old edge binds to another
tenant. The [Rebuilds](../reference/troubleshooting.md#rebuilds) rows of the troubleshooting reference give each message
and its remedy.

Whenever the pass runs and the replay creates a tenant, the preflight also refuses a `qumulo_management_network` that
names a network the pass does not write, however many networks the pass writes. Step 2 judges the first create against
the document the pass leaves, so a network that is not in it is not on the cluster there. There are two cases:

- An id that no tenant lists, such as a typo, or the old edge's id for a network the inventory lists under another id.
- An id that step 3 adds later, such as a second tenant's own network, which step 3 adds only after the create.

The preflight refuses one declared with no network as well, `qumulo_management_network: []`, which step 2 refuses at the
create after the destroy. Each case has its own message, and its remedy, under
[Rebuilds](../reference/troubleshooting.md#rebuilds) in the troubleshooting reference.

Renaming tenant 1 to the tenant that holds the HOST network, with `previous_name: Default`, is still valid, and it keeps
that network, the one the play reaches REST on, in tenant 1 through the rebuild instead of moving it at step 3. A rename
leaves no `Default` entry to carry claims on the factory share and export, so the claims move to
`qumulo_factory_defaults`, which says for each factory item, a share named `Files` in any letter case and an export at
`/`, whether the renamed tenant keeps it. [Rebuild an unprotected
edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) says how to set each.

On that same edge the replay refuses a tenant network that takes a VLAN or has STATIC addressing, since the host manages
the networking and a tenant network is HOST. That is the baseline's step 2, which would refuse it only after the old
edge is destroyed, so the preflight makes the same check as soon as it has read the edge's network document, before
drift, and `edge_rebuild_ignore_drift` does not waive it. The replay's own rules cannot make it, since they model a
newly formed edge, and only the old edge's network document says whether the new one forms host-managed. The check
waits for the replay when `qumulo_network` declares `managed_interfaces` and the tenant 1 pass runs, since the pass
writes them first.

Terraform ownership can make that refusal impossible to satisfy as it stands. With `network` in
`qumulo_terraform_owned_areas`, the baseline's ownership check refuses `qumulo_network` and a `networks` key under a
tenant, so the inventory cannot list the HOST network the pass needs while Terraform owns the area. The preflight, which
the role gives the areas Terraform owns, ends its refusal with the way out. The way back has an order: the ownership
check refuses the listing as soon as `network` is in `qumulo_terraform_owned_areas` again, so the listing and the
ownership have to change together. [Rebuild an unprotected
edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) has the steps.

An old edge can lack tenant 1, as after its owner deleted it. A newly formed edge always has tenant 1, `Default`, with
the factory `Files` share and `/` export, and the replay keeps it unless the inventory declares it `state: absent`.
Capture declares a missing tenant 1 absent: it writes `Default` with `state: absent` and the factory share and export as
`absent`, so a rebuild from that inventory drops them. On host-managed networking it can write the rename above instead,
`previous_name: Default` on the one tenant that holds a network and no `Default` entry, which keeps the HOST network in
tenant 1 through the rebuild, where with `Default` absent the pass puts it in `Default` and step 3 moves it. A factory
key of that capture is `present` where the capture writes the item for that tenant, since the rebuilt edge's tenant 1 is
that tenant and `absent` would claim the item twice. A `/` export that capture leaves out, as one whose mapped user is
gone, shows as drift under either form. The rename, though, would have the rebuilt tenant 1 keep the factory `/` export
in its place, so a rebuild that waives the drift with `edge_rebuild_ignore_drift` would end with the factory export,
which the preflight does not report. Capture therefore writes `Default` absent, and a rebuild that waives the drift ends
with no `/` export. Capture writes no entry when another tenant is named `Default` or a replay of what it wrote could
not delete `Default`. Its `tenant 1` note in `left_out` says which of these it did; [What capture and clone read and
write](../reference/capture-and-clone.md) and the `capture_info` module's `tenants` area give the cases. A network no
tenant holds always gets the entry, so the preflight refuses the inventory until the network has a tenant that stays,
since the rebuilt edge would otherwise refuse it at its baseline's step 2, after the old edge is gone. An inventory
written by hand, or captured before this rule, can lack the entry too. Deleting a tenant is its entry's `state: absent`,
and the role removes the tenant's declared and claimed content first. So for an inventory without the entry, the
preflight treats the tenant the rebuilt edge would gain as drift, with `added: true`, and `edge_rebuild_ignore_drift`
accepts the gain as it accepts a loss. The inventory clears it by saying what becomes of the tenant the rebuilt edge
would gain: `Default` declared absent, its factory share and export claimed for removal, and each network listed under a
tenant that stays. [Rebuild an unprotected edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) has the
keys.

### A play on a network the pass does not write

The guard, the preflight and the drain connect at `qumulo_api_host`. The tenant 1 pass runs on the newly formed edge
with one tenant, where REST listens on every network, and writes only the networks the pass sends. Step 3a then creates
the second tenant, and with two or more tenants REST listens only on the networks of a tenant that has its switch on
([The second tenant changes how every service listens](multitenancy.md#the-second-tenant-changes-how-every-service-listens)).
A second tenant's own network is not on the newly formed edge until step 3 adds it, so a play that reaches the old edge
on it is cut off at step 3a, after the destroy. Step 2 can't see that, because it places the play on the one HOST
network the pass leaves.

The preflight asks this edge instead. Where this edge's network status cannot place the play's host address among two or
more HOST networks, and this edge holds two or more tenants, it takes as candidates the HOST networks held by a tenant
that has on a switch the play's REST needs: `rest_api_enabled`, or `web_ui_enabled` where `qumulo_cluster_port` is 443,
and either of the two on port 443 with no `qumulo_cluster_port` ([The web UI port, and the port 443
case](multitenancy.md#the-web-ui-port-and-the-port-443-case)). A tenant that gives no switch counts as on. One candidate
is the play's network. Two or more, none of which the pass writes, mean the play is on a network the pass does not
write, and the preflight refuses it. This runs for a pass of two or more networks and for a pass of one network on an
edge of two or more HOST networks, with `qumulo_management_network` unset or declared. One candidate that the pass writes lets a pass
of two or more networks go on where it was refused as unable to tell, and one that it does not write is refused as
above. A `qumulo_management_network` that names a network the pass does not write is refused as before, and one that
names a network the pass writes is refused, with the same remedies, where this edge's ranges, network status or these
candidates put the play on a network the pass does not write and the inventory lists that network under that same id,
since step 3a cuts the play off whatever the variable names. Where the inventory does not list that id, as when it
renumbers the network, the declaration may be the play's network under its new id, so it passes.

For a one-network pass with `qumulo_management_network` unset, where the play reaches this edge on the host's own
address and neither the status nor the switches place it, the preflight passes the rebuild and warns, and does not
refuse: when two or more candidates include the network the pass writes, when there is no candidate, or when this edge
holds one tenant, since the switches then say nothing. The rebuild finishes if the play is on the written network and is
cut off at step 3a if it is on another one, and the preflight can't tell which. The warning comes only where the network
the pass writes is one of this edge's HOST networks. Setting `qumulo_management_network` to the id of the network
`qumulo_api_host` is on clears the warning. A pass of two or more networks is refused there instead, as unable to
tell.

The second warning is about `qumulo_api_host_after`. After a one-network pass on an edge of two or more HOST networks, a
`qumulo_api_host_after` that step 3 moves the play to, that is not `qumulo_api_host`'s own address, that this edge's
status shows as a host address, and that no range of this edge's network document or of step 3's holds, is placed on the
pass's network, which keeps the play only if the address is there. The preflight warns, and an address in the pass
network's floating range, or leaving the variable unset, clears the warning.

The module returns each warning as an entry of `unconfirmed`, and as a warning of its own. A refusal never goes in it,
though a run that is refused returns the entries of the checks it made that passed. The role names each
entry in a task under the preflight, in a check run too, writes the list to the predestroy record beside
`management_network`, adds it to the "safe to destroy" message, and repeats the record's list in the report as the
predestroy phase found it, so a variable set between the phases does not clear it. A run with
`edge_rebuild_phase: all` is not stopped by a warning, so a replay that is cut off at step 3a leaves a report that
points back to the likely cause. [Check the inventory against the
edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) says when to settle each line.

Where the play is on a network the pass does not write, the refusal offers only what keeps the play's connection, which
depends on what this edge does with each network the pass writes. [Rebuilds](../reference/troubleshooting.md#rebuilds)
says which message gives which of these ways, and [If the play reaches the edge on a network the pass does not
write](../how-to/edge-rebuild.md#if-the-play-reaches-the-edge-on-a-network-the-pass-does-not-write) has the steps of
each.

- **The `networks: []` way.** It applies where this edge holds the play's network in a tenant other than tenant 1. It
  keeps the play on its own network throughout, so it works whatever the controller's route and whether this edge's
  tenant 1 has REST on or off: at the replay the pass writes every listed network into tenant 1, where one tenant serves
  REST everywhere, step 3a creates the play's tenant, and step 3 moves every network to it, so step 2 refuses nothing.
  The cost is that the networks the pass writes, and their clients, are in the play's tenant
  afterwards: from step 3 until a later baseline run moves the networks back, tenant 1's clients reach the play's
  tenant's shares and exports and not tenant 1's. Where this edge's tenant 1 holds a network, the run also needs
  `edge_rebuild_ignore_drift`, since the preflight reports each network moved out of tenant 1 as `tenant_networks`
  drift.
- **The switch-on way.** It applies where this edge holds a network the pass writes in a tenant with the switch off. A
  baseline run on this edge first turns the switch on, with the play on its own network, so step 2 judges that write
  without a cut. The rebuild then runs from the network the pass writes, where this edge now serves REST, so the guard,
  the preflight and the drain reach it there. The cost is a route from the controller to that network, the tenant's REST
  on there from the first run to the last, and two baseline runs beside the rebuild.
- **Binding first.** It applies where this edge holds the network the pass writes in no tenant, beside two or more
  tenants, so REST listens on it for no tenant. A baseline run binds it to the tenant the inventory lists it under, with
  the switch on where the run, or the replay that creates that tenant, would otherwise leave it off, and the rebuild
  runs from it. It has the same route and cost as the switch-on way.
- **Listing the network under tenant 1.** It applies where this edge's tenant 1 holds the play's network, or where the
  inventory lists the play's network under another id. Listing it under tenant 1, or naming the other id in
  `qumulo_management_network`, makes it a network the pass writes, and needs no route. Where the inventory lists the
  play's network under another tenant, the cost is that the network and its clients stay in tenant 1 through the
  rebuild, as they are on this edge, until a later baseline run with the inventory as it was and
  `qumulo_management_network` set to that network moves it to that tenant.

### Step 2 on the edge the pass leaves

The replay runs the baseline's tenancy step twice where the pass runs. The pass runs it on the newly formed edge, which
holds tenant 1 as `Default` with every service on, the factory share and export, and no frontend network. The baseline
runs it again once the pass has written tenant 1's networks, so step 2 judges the creates on an edge whose tenant 1,
under the name the pass gave it and with every service still on, holds every network the pass wrote and no other, a
backend-bond one included, since with one tenant the network write puts every network in it (G-TENANT-BACKEND). Where
the replay creates no tenant it runs no pass, and the baseline runs step 2 once, on the newly formed edge as it forms.
Step 2 refuses what would cut the play off or leave a network in no tenant, and a refusal at the replay comes after the
destroy, when the inventory is all that remains of the edge.

Step 2 also refuses a HOST network that the network status shows on no device, and the status shows a HOST network on a
device only once the edge has applied it. So where the pass wrote a HOST network, the replay does not read the status
for step 2 at once: it reads it every `edge_rebuild_pass_network_delay` seconds, 5 by default and at least 1, until a
frontend device shows a HOST network, which the [`carries_host_network`](../../plugins/test/carries_host_network.yml)
test judges as step 2 does. The wait ends at the first read to return once 60 seconds, a bound no VM edge has measured
yet, have passed since the whole second it started in, so up to a second early, and a read the edge does not answer
takes up to `request_timeout` of its own. A status the edge does not answer before any read has answered ends the wait
at once, since step 2 then makes no device check: the 500 of G-NET-APPLY, and a status the cluster does not offer. Once
a read has answered, such a status is waited through, since the edge may be applying the network. A read that got no
answer, a cluster that is not ready and a server error other than 500 or 501 are waited through. A wait that runs out
goes on, and step 2 refuses, with its own message, where a HOST network it checks is still on no device. A check run
writes nothing, so it waits for nothing. The rebuild report's `pass_network_wait` records what the wait saw, and the
README in the [role's directory](../../roles/edge_rebuild/) lists its fields, so a run on a VM edge gives the figure the
bound is settled from.

The preflight can't ask the new edge, which doesn't exist yet, so it runs step 2 itself on each of those edges, built
from what the pass and the formation leave.
[edge_rebuild_preflight](../../plugins/modules/edge_rebuild_preflight.py) and the baseline call the same code (the plan
behind [tenancy_plan](../../plugins/modules/tenancy_plan.py)) with the inventory's `qumulo_api_host` and port, the
role's `cluster_baseline_owned_parts`, `qumulo_cluster_port`, `qumulo_allow_management_disruption`,
`qumulo_api_host_after` and `qumulo_nfs_settings`, and the management network the replay passes. It leaves out
`qumulo_cluster_kind`, since an edge is never a cloud cluster. The pass's run takes the pass's own tenant 1 and the
networks it writes, with no shares, exports or factory defaults, and without `qumulo_api_host_after`, which the role
leaves unset for the pass, whether it is set in the inventory or given with `-e`, so that the play stays on
`qumulo_api_host` through the pass's network write. The baseline's run also takes `qumulo_tenants`, `qumulo_network`,
`qumulo_smb_shares`, `qumulo_nfs_exports` and `qumulo_factory_defaults`. Each run reads its tenants and networks as
the `tenancy_plan` module's argument spec does, so a switch of `"false"` or 0 is off. So what step 2 would refuse after the destroy, the preflight refuses before the drain, the NFSv4.1 refusal of nested exports among it.
The role's check against the baseline's argument specification refuses first any value that `tenancy_plan`'s spec
refuses ([the troubleshooting reference](../reference/troubleshooting.md#rebuilds) says when the preflight's own
refusal shows). The preflight runs step 2 whole only on an edge that forms host-managed again, and where the replay creates a
tenant, only when none of the management-network refusals above fired. Drift, a gained tenant or network and
unreplayable state don't stop it, and the preflight joins their reasons with its message.
`edge_rebuild_ignore_drift` does not waive it.

Four cases show it. In the first, the inventory turns off the REST switch that the play's connection needs on tenant 1
([The web UI port, and the port 443 case](multitenancy.md#the-web-ui-port-and-the-port-443-case) says which switch the
continuity rule judges). The pass leaves the play's network in tenant 1 with REST on, as the edge forms, and step 3b
would then turn tenant 1's switch off, so the play would lose its connection and step 2 refuses it. [Check the
inventory against the edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) has the two remedies. The
second, giving tenant 1 `networks: []` and listing the play's network under a tenant that has REST on, works because
the pass then writes every listed network into tenant 1, and step 3 moves the play's network to its tenant before step
3b turns tenant 1's switch off, so step 2 has nothing to refuse. It changes the edge's bindings, though: a network the
old edge binds to tenant 1 is bound to the other tenant on the rebuilt edge, for good, with tenant 1's clients on it, so
the preflight reports it as `tenant_networks` drift. Only an old edge whose tenant 1 holds no network rebuilds this way
with no change.

In the second, the same inventory runs with `-e qumulo_allow_management_disruption=true`. In the baseline the flag skips
the continuity rule's verdicts, and the run goes on past a write that cuts its connection. In a rebuild the run would go
on past a cut after the destroy, when the inventory is all that remains of the edge, so the preflight does not take the
flag at its word: it judges each verdict the flag would skip with the flag off, on the address the replay makes that
write on. The tenant 1 pass runs without `qumulo_api_host_after`, so the play stays on `qumulo_api_host` through the
pass's network write, and the replay connects to `qumulo_api_host_after` only at the baseline's step 3, and only when
step 3 writes a change to the network document, whether or not the change drops `qumulo_api_host`. Without the flag
the baseline's step 2 judges those writes on `qumulo_api_host_after` as well ([Where the play connects from step
3](multitenancy.md#where-the-play-connects-from-step-3)), so the preflight's own step 2 refuses them before the drain.

In a rebuild the preflight judges whether step 3's document drops `qumulo_api_host_after`, where it is not
`qumulo_api_host`'s own address, against this edge's network document, since the newly formed edge's holds none of this
edge's ranges, so an address that only this edge's ranges hold, and step 3's document does not, is refused before the
drain. After a tenant 1 pass, where step 3's document holds a HOST network that the pass does not write, the refusal's
first remedy is an address in the floating range of the network the pass writes, because a network step 3 adds is not on
the cluster when step 3 moves the play to it.

With no tenant 1 pass, as for a one-tenant host-managed edge, the newly formed edge has no frontend network, so every
HOST network in step 3's document is one step 3 adds. A `qumulo_api_host_after` that only such a network's floating
range holds, such as a floating address of the edge's own network 0, is refused before the drain, as the replay's step 2
would refuse it after the destroy, though the same inventory converges on the live edge, which holds the network. So is
a `qumulo_api_host_after` that resolves to no address. Leave `qumulo_api_host_after` unset for the rebuild run.

The option `allow_management_disruption` of
[edge_rebuild_preflight](../../plugins/modules/edge_rebuild_preflight.py) has the rule, and
[Troubleshooting](../reference/troubleshooting.md#rebuilds) has the message.

In the third, the inventory lists one network for the pass to write, `qumulo_management_network` is unset, and the old
edge doesn't answer its network status (G-NET-APPLY). Step 2 places the play's host address on the one HOST network the
pass writes only from the status, so the replay would refuse the create after the destroy with a message that asks for
`qumulo_management_network`. The new edge's status can only be read after the destroy, so the preflight takes this
edge's in its place, and this edge's says nothing of a HOST network it does not hold, as when the old edge holds no
frontend network, so for that network the status counts as unavailable. The description of
[edge_rebuild_preflight](../../plugins/modules/edge_rebuild_preflight.py) says when the preflight reads the status.
Setting `qumulo_management_network` works whatever the reason.

In the fourth, the replay creates no tenant, so one tenant, and runs no pass, and the inventory turns off a REST switch
on that tenant. The baseline's step 2 still judges the newly formed edge, where the tenant is the only one, and would
refuse turning REST off on it. The preflight runs that step 2 once, on the edge as it forms, with no status for the writes made on `qumulo_api_host`.

Some checks still wait for the replay. On managed networking the continuity verdicts of step 2 on writes that leave two
or more tenants wait, since they need the new edge's addresses, and so does all of step 2 where this edge has no managed
interfaces. A replay run on its own runs no preflight, so the preflight never judges, before the destroy, an inventory
changed since the predestroy phase, or a replay after the old edge was lost; the replay's own step 2 judges it only
after the destroy, with the flag as given. In all three, `qumulo_allow_management_disruption` skips the continuity rule
as in the baseline, and the replay can make a tenant or network write that cuts its connection; [Regain REST
access](../how-to/tenants.md#regain-rest-access) says how to recover, and [What the preflight does not
cover](../how-to/edge-rebuild.md#what-the-preflight-does-not-cover) says what to run and check beforehand. The preflight
makes no cloud refusal, since an edge is never a cloud cluster, and can't tell whether the controller has a route to
tenant 1's networks. It can't tell a newly formed edge that doesn't answer its network status while this edge does.
Where `qumulo_management_network` is declared or inferred it passes step 2 no status, so the device check of that HOST
network trusts the set, and at the replay, which reads the new edge's status after the wait that follows a pass that
wrote a HOST network, step 2 can still refuse with "Status shows HOST network ... on no device".
[Rebuilds](../reference/troubleshooting.md#rebuilds) in the troubleshooting reference has each message with its fix, and
[Check the inventory against the edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) has the steps for
each case.

### Step 2 on managed networking

On managed networking the edge forms with network 1 on DHCP, in tenant 1, and the preflight runs step 2's stages up to
step 3's network document on a model of that edge: network 1 alone on the frontend bond, no VLAN, and this edge's bond
settings. The formed edge's backend bond is not known before it forms, so the model leaves it empty. That misses a
network the edge forms with there, which tenant 1 would hold, and on which step 2 then refuses a second tenant's create
(G-TENANT-BACKEND). Those stages refuse what step 3's document would break on the interfaces and the
network rules: a VLAN that `qumulo_network.managed_interfaces.frontend_vlans` declares and a tenant network gives as its
`vlan_id`, a VLAN two tenants' networks share, two networks of one address family on a VLAN, more than two networks on
one VLAN, two `mtu` values for one VLAN, and the other network rules of that stage, such as two default gateways of one IP version. The same stages make
step 2's NFSv4.1 refusal of nested exports, which the preflight otherwise makes only on an edge that forms
host-managed. They also refuse, where step 3 changes the network document and the run has two or more tenants at step
3, a network that the document binds to a tenant but puts on no frontend bond, frontend VLAN or HOST network, since such
a network aborts every node (G-TENANT-BACKEND). In a rebuild this comes up for a VLAN the rebuilt edge loses: the
newly formed edge has no VLAN to keep a network on, so a network that this edge carried on a VLAN, acknowledged as lost
and listed flat with its tenant, is on no interface. The way out is to list the network under its tenant with the
`vlan_id` of the VLAN that is to carry it, or to declare that VLAN carrying it, or, where the frontend bond carries no
other tenant's network, with no `vlan_id`, which puts it on the frontend bond. The stages also refuse a listed network
that step 3 would send as STATIC with no `ip_ranges`, or as HOST with a `netmask` and no floating range, which the
cluster refuses at step 3's network write after the tenants are created; the preflight's own refusals of those shapes
come first. The refusal comes after
drift and `edge_rebuild_ignore_drift` does not waive it. It is made only where this edge's network document has managed
interfaces, since a model with interfaces this edge lacks could refuse what the real edge accepts, and not on an edge
that forms host-managed, where the preflight runs step 2 whole. [Rebuilds](../reference/troubleshooting.md#rebuilds) in
the troubleshooting reference has the message, and [The inventory's
tenants](../reference/troubleshooting.md#the-inventorys-tenants) has step 2's own messages with their fixes.

The model also serves for the continuity verdicts of step 2 on a write that leaves one tenant. Such a verdict asks only
that tenant's switches, whatever address the play is on, so the model's unknown addresses cannot change it. Three
inventories show it: the only tenant turns `rest_api_enabled` off; the only tenant turns `web_ui_enabled` off while the
play connects on port 443 with no `qumulo_cluster_port`; and the inventory deletes `Default` so that a created tenant is
left alone, which has REST off unless its entry turns it on. The preflight judges these with
`qumulo_allow_management_disruption` off, and refuses them as step 2 would. With the flag set it does not take the flag
at its word for them either, as on host-managed networking, since nothing in the replay connects again after a tenant
write: it refuses with what step 2 says with the flag off, and adds that the flag would let step 2 accept the write while
the replay would lose its connection at the step that makes it, or could. A verdict on a write that leaves two or more tenants needs the new edge's
addresses, so it waits for the replay, and the flag still skips it there.

### A network sent with no tenant

A network in `qumulo_network.frontend_networks` is sent with no tenant when it has no `tenant`. The baseline's step 3
then sends the network document without a tenant for it, and the cluster keeps the tenant it already gives that network.
On a newly formed edge that is tenant 1, for a network the edge holds when step 2 runs. A network it does not hold is
new, and step 2 refuses a new network with no tenant once the run has more than one tenant, counting the tenants it
creates and those it deletes only at the end, since the cluster would hold it in no tenant.

Step 2 runs after the old edge is gone, so the preflight refuses the same inventory before the drain. It needs to know
which networks the formed edge holds, so it reads the old edge's network document first, and the refusal comes straight
after that read, before any other read and before drift. The message is step 2's, "... is a new network with no tenant,
but this run has more than one tenant ...", with the prefix "the replay onto the rebuilt edge would refuse the
inventory", and `edge_rebuild_ignore_drift` does not waive it.

The formed edge holds two kinds of network:

- The formation network, which is network 1 on managed networking and none on host-managed networking, where the edge
  forms with no frontend network.
- Each network the replay's tenant 1 pass writes before step 2. The pass runs only on host-managed networking today, and
  it writes every network sent with no tenant, so nothing is refused there; the check is a guard on what the pass sends.

A network that `qumulo_network.managed_interfaces` puts on the backend bond is not refused here, since the role's
`cluster_baseline_owned_parts` always holds `interfaces`. Only a direct call of `edge_rebuild_preflight` can leave it out; step 2 then
keeps the formed edge's own interfaces, the inventory's backend bond does not apply, and such a network is refused like
any other. Listed under a tenant or with a `tenant` in `qumulo_network.frontend_networks`, a network on that bond is
refused before any read with the baseline's own message (G-TENANT-BACKEND), since a backend network takes no tenant,
where step 2 would refuse it after the destroy.

Where the refusal does not fire, a frontend network comes back in tenant 1 of the rebuilt edge. That is the case for
network 1 on managed networking, for any such network on host-managed networking, and for any such network when the
replay has one tenant at step 3. The old edge may have held the network in no tenant, and the preflight reports that
change as drift in the `tenant_networks` area, with `added: true`, `tenant` the name tenant 1 has after the replay's
renames, and `name` the network's id and name. A network on a backend bond, the old edge's or the inventory's, takes no
tenant and is not reported there, nor is a listed network the old edge lacks. Its `tenant` decides where it lands,
tenant 1 or another tenant; [Rebuild an unprotected
edge](../how-to/edge-rebuild.md#check-the-inventory-against-the-edge) says how to name one. The network cannot stay in
no tenant on the rebuilt edge: the formed edge holds network 1 in tenant 1, the tenant 1 pass writes into tenant 1, and
a network sent with no tenant keeps the tenant the cluster gives it.

With no network listed, under a present tenant's `networks` or in `qumulo_network.frontend_networks`, the replay sends
no frontend network and keeps only the networks the formed edge holds, all in tenant 1: network 1 on managed networking,
none on host-managed networking. A `qumulo_network` that has only `managed_interfaces` lists no network. When the old
edge holds network 1 in no tenant, the preflight reports it in the same `tenant_networks` area, with `added: true`, and
its message says that the inventory lists no network. Every other network the old edge holds is lost, and the
preflight reports it as drift that `edge_rebuild_ignore_drift` waives: in `tenant_networks`, under the kept tenant that
holds it, tenant 1 included, or in `unbound_networks` when no tenant holds it. Any other network on the old edge's
backend bond is `unbound_networks` drift, as it is with networks listed, and a tenant that is itself drift is reported
without its networks. Once the inventory lists a network the replay keeps only the networks it lists, so a listing has
to hold network 1 too on managed networking. With `network` in `qumulo_terraform_owned_areas` the preflight cannot tell
whether Terraform writes the networks on the new edge, so it reports them all the same.
[Rebuilds](../reference/troubleshooting.md#rebuilds) in the troubleshooting reference has the drift reason's hint and
the way out.

A network the old edge holds in no tenant that the inventory leaves out, once it lists any network, is not one of these
cases. The replay writes only the listed networks, so the network comes back nowhere, and the preflight reports it in
the `unbound_networks` area, as [The preflight](#the-preflight) says. On an edge of two or more tenants, a network no
tenant holds serves no client, and once listed under a tenant it serves that tenant's clients.

### What cannot be replayed

| Area | What it is | Why the replay cannot create it again |
|---|---|---|
| `network` | What the rebuilt edge keeps but forms differently. It keeps the networks the inventory lists, by id, and with none listed the networks the newly formed edge holds: network 1 on managed networking, none on host-managed networking. For a kept network, each field the inventory's listing leaves unset takes the newly formed edge's value: network 1 on DHCP named `Default` with no ranges on managed networking, and for any other network nothing, so unset means empty. The area reports each field this edge sets that the rebuilt edge loses that way, with this edge's value, as `network 1 'corp' loses its name, netmask 255.255.255.0 and floating_ip_ranges [10.0.0.20-29]`. The fields are `name` and `type` where nothing is listed; a STATIC network's `netmask`, `default_gateway` and `ip_ranges` where it stays STATIC or nothing is listed; and `floating_ip_ranges`, with a DHCP or HOST network's `netmask` beside floating ranges this edge gives, only where the run owns `floating_ips`, as the role's does unless Terraform owns the floating ranges. A part Terraform owns is not compared: with `network.floating_ips` in `qumulo_terraform_owned_areas`, and no `qumulo_take_over_from_terraform`, neither the floating ranges nor the netmask beside them are compared. With `network` in it nothing is listed, and only a STATIC network 1 is compared, for its `type`, `netmask`, `default_gateway` and `ip_ranges` but not its `name`. The area also holds a frontend VLAN of this edge that the replay does not create again and that carries a kept network or none, as `VLAN 42 (network_id 3 'tagged', mtu 1500)` (`VLAN 42 (no network, mtu 1500)` for one that carries none), a VLAN that step 3 derives again from listings that give no `mtu` where this edge's VLAN has one, as `VLAN 42 loses mtu 9000`, and a kept network the old edge holds on its backend bond when the inventory's owned `qumulo_network.managed_interfaces.backend_bond_config` does not carry it, as `network 5 'backend' on the backend bond`. A name in a detail is escaped: a quote or a backslash with a backslash, and a character that does not print, such as a newline, as `\n`; a field's address ranges name the first ten and count the rest, as `[10.0.0.1, 10.0.0.3, 10.0.0.5, 10.0.0.7, 10.0.0.9, 10.0.0.11, 10.0.0.13, 10.0.0.15, 10.0.0.17, 10.0.0.19 and 90 more, which qumulo.cluster.network_info lists]`. A network the rebuilt edge lacks is not in this area, however the inventory lists networks: it is drift only, in `unbound_networks`, `tenant_networks` or `tenants`, and so is a VLAN that carries only such networks. A VLAN that carries a network the rebuilt edge keeps and one it lacks is judged on the kept network alone, so it comes back from that network's listing, the other network is reported as drift only, and the VLAN's remedy names only the kept networks. The addresses of a network the rebuilt edge lacks are not in the report, which names it only by id and name, so the capture file the predestroy phase writes before the drain holds them, under its `network` key, which holds every subset of `network_info` the edge returns, such as the document, interfaces, DNS and status, with the tenants, S3 and FTP settings beside it. A listing the preflight cannot judge, or that the replay would fail on after the destroy, is refused before drift instead, and neither `edge_rebuild_ignore_drift` nor `edge_rebuild_acknowledge` waives it: a STATIC network with no `ip_ranges`, a STATIC network with no `netmask` unless this edge holds it so, floating ranges without the netmask this edge gives the network, a HOST network with a `netmask` and no floating range, a DHCP network with a `netmask` and no floating range where the run owns the floating ranges and this edge gives the network some, and, on an edge that forms on managed networking, a HOST network, unless this edge already holds that network as HOST. [Rebuilds](../reference/troubleshooting.md#rebuilds) in the troubleshooting reference has each message with its fix | The replay writes a listed network at step 3, and at the tenant 1 pass on an edge that forms host-managed, by merging the listing over the newly formed edge's network of that id, or over nothing, so a field the listing leaves unset is not carried from the old edge, and with no network listed the replay sends none and the formed network 1 stays as it forms. That is why a field this edge sets, such as a name, a netmask or a floating range, is lost when the listing does not give it, and why it is reported with its value: give it in the listing, or acknowledge the area and set it by hand afterwards. The cluster refuses a STATIC network without an address for each node and a HOST network with a netmask and no floating address, so a listing that sends either fails at the replay after the destroy, and the baseline's step 2 refuses both before any write, after the preflight's own refusal in a rebuild; the preflight refuses the other shapes because whether the cluster takes them is not measured, and that includes a HOST network on managed networking, where how the cluster takes one is not measured either. A VLAN comes back only on a run that owns interfaces, as the role's does, when step 3 derives it from the tenants' networks, each of those the rebuilt edge keeps listed under a tenant with its `vlan_id`, or the inventory declares it in `qumulo_network.managed_interfaces.frontend_vlans` with each such network, so a declared `qumulo_network` that leaves it out loses it. A tenant network's `mtu` is its VLAN's, so a VLAN that step 3 derives takes the `mtu` its listings give, none where they give none, and this edge's `mtu` is lost unless a listing gives it; a declared VLAN keeps what it declares. The rebuilt edge puts a network on its backend bond only where the inventory's `backend_bond_config` does, and takes any other kept network off it: onto the frontend bond when the network is listed under a tenant with no `vlan_id` on a run that owns interfaces, or when the inventory's `frontend_bond_config` lists it, and otherwise onto no interface. |
| `kmip` | A key store other than the local one | The replay does not configure a key store, and the report lists it. G-KMS records that every write of the key store rotates the key, even when nothing changed. |
| `replication` | A relationship the inventory does not declare, any object relationship, and a declared one out of the edge whose record is ENDED or pending | The inventory cannot recreate what it does not name, and each peer keeps its own record of it (G-REPL-PEER). |
| `s3_keys` | Any S3 access key | The secret was shown once (G-S3-KEY). |
| `access_tokens` | Any access token | The secret was shown once, and the token dies with the cluster (G-TOKEN). |
| `local_data` | Any file, link or other object outside the portal's spoke roots, and any snapshot that is not being deleted | The drain moves only the spoke roots' writes to the hub. The rebuild destroys the rest. |

Acknowledging `local_data` gives up the files and the snapshots together.

## What survives: the drain

The drain sends the writes in the portal's spoke roots to the hub.
It makes the hub's portal read-only until the edge's outstanding writes reach the hub, and then deletes both records.
Everything else on the edge, its local directories, the files in them and their snapshots, is destroyed with it.

That is why the preflight counts local data as unreplayable.
The check reads the edge at one moment, so a file a client writes to a local directory after the check is lost without a
word.
The clients that write there have to be stopped before the predestroy phase for the check to hold.

The role drains every portal the edge holds, declared or not, since the rebuild destroys the edge's writes either way.
A paused or suspended portal needs no drain of its own, since that change drained the edge, and one still PAUSING or SUSPENDING is waited for until the change is done.
When the hub reads it PAUSING or SUSPENDING and DISCONNECTED, as it does for a few seconds as the change starts and settles and for as long as the link is down, the module gives the status the grace that the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) describes, and refuses if it has not cleared; otherwise it waits for the change to end, up to `edge_rebuild_drain_timeout`.
A change still pending when the grace ends has not finished draining the edge, so the phase stops with the hub's refusal that the change is pending, having deleted nothing on the edge.
A link that drops during the drain's wait is refused the same way, unless `edge_rebuild_drain_timeout` comes first.
A pause that finishes during `portal_hub`'s wait, with the edge lost afterwards, so that the hub reads the portal ACCEPTED, paused and DISCONNECTED, ends the wait the same way, with a message that says the pause drained the spoke into the hub, unless `edge_rebuild_drain_timeout` runs out first, and `portal_hub` returns `drained: true` with it.
The `portal_pair` role does not fail on that, so the run that gives `-e edge_rebuild_allow_data_loss=true` records the portal `drained: true` and `forced: true`; the pause drained the edge, so forcing the delete loses none of its writes. A run without the flag stops before anything is deleted, with the message that says the forced delete loses nothing, and records the portal only if the spoke's delete went through, `drained: true` and `forced: false`. [If the drain fails](../how-to/edge-rebuild.md#if-the-drain-fails) says what the phase's message and the record say.
The phase's message says to fix the cause and run the phase again, or to pass `-e edge_rebuild_allow_data_loss=true`, which forces the delete on both sides (the record says if the hub's is left) without a drain and records it `drained: false` and `forced: true`, losing the edge's writes that the hub has not received; on a run that gives it, a link down through the grace during the drain's wait leads there too, in the same run, so restore the link before such a run when the link can come back.
Otherwise the role then deletes it and the predestroy record shows it `drained: true` and `forced: false`.
A portal that was still pausing or suspending and settles as another type, as when someone changes it back, is drained as any read-write portal.
A paused or suspended portal can read DISCONNECTED for a few seconds as the pause starts and as it settles, so the portal modules wait before they delete a portal that reads paused or suspended and DISCONNECTED, for the grace that the `allow_data_loss` option of `portal_hub` describes. The hub's record after the spoke delete reads DELETING, and the module waits for it up to `edge_rebuild_drain_timeout`, 3600 seconds by default. One still pausing or suspending is waited for first, as above. In check mode the modules do not wait, and the predestroy phase's check run includes this step, so a check run in those seconds is refused at once.
If it still reads DISCONNECTED, the phase stops, saying that the other side may be lost and that the pause drained the edge into the hub, and says to pass `-e edge_rebuild_allow_data_loss=true` to force the delete, which loses nothing, since the pause drained the edge (the suspension, for a suspended portal); the record then shows it `drained: true` and `forced: true`.
When the phase fails after the spoke portal is deleted, the failure message says that the pause or the suspension drained the edge, and that forcing the delete of the hub's record loses nothing.
A portal whose hub no host in the `qumulo_hubs` group names by `qumulo_cluster_uuid` cannot be reached, so its drain cannot run.
The role stops before it changes anything, unless the run gives `-e edge_rebuild_allow_data_loss=true`, which deletes it without a drain.
The collection drains a portal only on a hub that runs Qumulo Core 7.10.3 or later, and Qumulo Core 7.10.0.3 refuses making a portal read-only.
On a hub below 7.10.3 the role stops before it changes an accepted read-write portal the hub reaches.
It also stops for a portal the hub reads DEGRADED there, which it takes as a lost spoke, as it takes DISCONNECTED on any release, since Qumulo Core 7.10.0.3 reads a spoke it cannot reach DEGRADED; the flag deletes such a portal without a drain, a read-only one included.
Upgrading the hub and the edge to 7.10.3 or later lets it drain; `edge_rebuild_allow_data_loss` deletes the portal without a drain ([Removing a portal](edges-and-portals.md#removing-a-portal-drain-then-delete)).

A declared `paused` or `suspended` portal needs Qumulo Core 7.11.0 or later on the hub, and the replay's baseline would refuse either only at step 16, after the drain, the destroy and the formation.
So the predestroy phase reads the declared hub's release before it drains anything, and the replay before it forms the edge, and each refuses a hub below 7.11.0 with the `portal_pair` role's own message.

The drain can fail halfway, so the role records its progress.
It writes the predestroy record before each portal's drain starts, naming the portal's hub in `drains_started`, and
after each portal finishes, with `safe_to_destroy: false` until the phase ends, so a run that fails later still records
a drain that finished, and a run that stops anywhere in a drain leaves a record that names it.
A drain that stops before it changes anything leaves a record too, without that portal among those finished.
A rerun counts a portal as drained when any earlier record of the edge shows it drained.
The drain makes the hub's portal read-only before it deletes the spoke's side, so a rerun after a run that stopped
between the two finds the portal read-only, and the preflight takes that for the drain's, not for drift, because the
newest record names the hub in `drains_started` and not among the portals it finished.
It does so for as long as the newest record names the hub that way, also after a drain that stopped before it made the
portal read-only, so a `read_only` type set by hand on that portal before the rerun is not reported either.
A paused portal, or a read-only one to a hub the record does not name, is still drift where its type differs from the declared one.
If the drain finished and only the hub's record remains, in state DELETING, the writes are on the hub and a rerun only
waits for the record to go.
`edge_rebuild_allow_data_loss` forces the deletion of whatever is left, and what it loses is only the writes the hub
had not received.

## The first pass runs on a floor

A rebuilt edge forms unlicensed, with the smaller of its platform's capacity and 1 TB, and provisioning never shrinks
(G-EDGE-FLOOR, G-CLAMP-SHRINK).
The formation provisions that capacity before any clamp can be set.
So the baseline can never write a clamp more than a rounding tolerance below `min(1 TB, edge_cache_resize_floor_bytes)`,
whatever the license value is, and the role refuses such a clamp instead of failing to write it later.

The role refuses such a clamp as early as it can check it.
In a rebuild in one run, it comes before the drain.
In a rebuild in two runs, the predestroy run drains and destroys the edge and checks none of this, so the refusal comes
in the replay, before the formation.
Nothing is lost when it does, since the hub holds the data from the spoke roots.
`edge_cache_resize_floor_bytes` exists to describe a platform smaller than 1 TB.

The same reasoning explains the shape of the license step.
The replay is the first pass: the edge forms with its new UUID and registers with Nexus, and it holds no license for
that UUID yet.
The baseline therefore leaves the clamp for the license, and the second pass applies the license and sets the clamp.
An edge that declares `qumulo_capacity.license: none` expects no license, so its replay writes the clamp itself, and
[Licensing and capacity](licensing-and-capacity.md) explains that case.
[Licensing and capacity](licensing-and-capacity.md) explains why a license is a hand-off and not a step.

## The guard on the new edge

The replay writes the whole inventory to a cluster, so the first thing it needs is certainty about which cluster that is.
[cluster_guard](../../plugins/modules/cluster_guard.py) in `rebuilt` mode passes only a node that is UNCONFIGURED, or an ACTIVE unprotected edge that has the
new UUID and the inventory's name, no portals, and no SMB share or NFS export other than the factory ones.
That is the definition of a newly formed, empty edge, and nothing else is let through.
A working edge that someone pointed the playbook at, or the old edge that was not destroyed, fails the guard.

The replay connects as `admin` with the password the edge forms with, `edge_rebuild_admin_password` or else
`qumulo_api_password`, and with no token.
A new edge has exactly one user, and a token or another user in the inventory belongs to the old edge.
The new edge also serves a factory certificate nothing can verify (G-FACTORY-TLS), so the role can switch verification off
for the new edge only, until the baseline installs `qumulo_ssl`.
[Authentication](authentication.md#the-factory-certificate) explains why that is safer than `-e qumulo_validate_certs=false`.

The per-request identity guard keeps running under all of this.
It checks the old UUID during predestroy and the new one after formation, before any credentials are sent.
[Refusals and guards](refusals-and-guards.md#why-a-rebuild-refuses-so-much) lists the refusals this adds up to and why
none of them is optional.

### Terraform forms the new edge

When a Terraform root forms the edge, Terraform forms the new one too, and the inventory plugin then reads the new UUID
from the root's output.
The replay takes that UUID as the new edge's because it differs from the old one, and the guard checks it as it would a
typed `qumulo_new_cluster_uuid`.
A typed `qumulo_new_cluster_uuid` still wins over the inventory's.

On this path the report's patch holds only the previous UUIDs, because a UUID or a replication address in `host_vars`
would outrank the plugin's from then on, so the role leaves both to the plugin.
Terraform's state needs no fix here (G-TF-STALE), since Terraform made the cluster.

The same variable can carry a stale answer.
If the saved output still names the old UUID after the reinstall, the replay has no new UUID to check the formed edge
against, so the guard refuses it and says to save the output again.
Running the whole rebuild again at that point would run the predestroy phase against the new edge.
The way on is a replay on its own once the output is saved again, which
[A Terraform-formed edge](../how-to/edge-rebuild.md#a-terraform-formed-edge) describes.

A replay on its own, whose inventory UUID no predestroy record names, finds the old edge the other way: from the newest
predestroy record that says the edge was safe to destroy, of a UUID that no rebuild report has already replaced.
The report names that record as `previous_record`.

## A computer account that outlives the edge

With `qumulo_ad`, the cluster name is also the edge's computer account in the domain, and the name does not change in a
rebuild.
Two facts follow.

A join under a name that a live old edge still uses resets the account's password and cuts that edge off from the
domain.
So the replay refuses to join under the old name unless a predestroy record shows the old edge left with credentials, or
`edge_rebuild_old_edge_destroyed` says it is gone.
In a rebuild in one run, the role checks this before it drains anything.

A leave without credentials does not delete the account (G-AD-JOIN).
Only a leave with `join_user` and `join_password` set, neither of them empty or null, deletes it, and only then does the record say the old edge left.
The report tells you which happened.
If the leave deleted the old account, its group memberships and delegations went with it and have to be granted again.
If it was reused, they may be intact, and the report says to check them.

[Identity](identity.md) covers what the collection can see of the domain.

## What a rebuild does to replication

A rebuild keeps every replica the inventory declares.
Before the drain, the role reads each peer's record of every relationship the edge holds, through the peer's own
inventory host, and the predestroy record lists each relationship with what the rebuild will do with it.
[Replication](replication.md) explains relationships, releases and the overwrite table.
These are the parts that belong to the rebuild.

- **The edge is a target.**
  A relationship from another host into the edge is replayable while the edge's record is ESTABLISHED, its directory is
  read-only, and the source's record of the same id is ESTABLISHED.
  The target directory and its snapshots are then not local data, because the second pass creates the relationship
  again from its source and a full sync fills the new edge.
  In any other state the directory is local data, and the preflight refuses until you acknowledge it.
- **The replay creates no relationship into the edge.**
  A full sync must not start into an edge whose license and clamp do not apply yet, and the first pass ends unlicensed.
  Each such relationship is a hand-off of the second pass, and until then its source has no replica.
  An edge that declares `license: none` is the exception: its replay writes its clamp, so a source's baseline run after
  the replay creates the relationship.
- **The edge is a source.**
  The rebuild destroys the source directory, so the replica on the target may be the only copy of its data.
  The target's record of the relationship is the server's own lock on that replica, and the collection keeps it.
  The replay's baseline holds the relationship and writes nothing on either cluster, and `edge_rebuild_allow_data_loss`
  never lifts the hold.
  The way out is a restore, a copy back and a release, or a release that keeps the replica as plain data, and
  [Restore a rebuilt edge's data from its replica](../how-to/restore-replica.md) covers each.
- **A record from before a peer's own rebuild.**
  A record that names a previous UUID of the peer was made before the peer was rebuilt.
  With the edge as its source, the relationship is held, and there may be no replica to restore from.
  With the edge as its target, its replica may be the only copy of the data the source had before.
  The edge's record is also the hold that keeps the source's own relationship held, and rebuilding the edge destroys
  both.
  The preflight calls this outcome `only_copy`, lists the directory as local data whatever it holds, and requires both
  `local_data` and `replication` to be acknowledged.
  When the edge's record still allows the source's own restore, the preflight names that restore first, and once it is
  done the relationship is replayable.
  Otherwise the second pass creates the relationship from the source directory as it is, so copy back first any copy of
  that data you need.
- **A peer whose UUID the inventory does not hold.**
  This happens on the Terraform path before the peer's own patch is applied.
  A record whose peer UUID the peer's inventory host does not hold, current or previous, needs `replication`
  acknowledged, and the preflight says to apply that patch.

## Why the order is what it is

Most of a rebuild's checks and writes sit where a mistake first becomes irreversible.
These are the placements that are not obvious.

| Placement | Why |
|---|---|
| The inventory-only checks run before the drain in a rebuild in one run. | They read only the inventory and the records on the controller. A refusal there leaves the old edge untouched. |
| The baseline's opening checks, which read only the inventory, run in the predestroy phase and in the replay's preconditions. | The replay's baseline would refuse such an inventory at step 2, after the old edge was destroyed. In the predestroy phase the refusal comes before the drain, and before the phase reads the edge or writes a file. In a replay on its own it comes before the replay contacts or forms the new edge. The checks send no request, and take the connecting user to be `admin` with a password, as the replay's baseline connects, while the predestroy phase still connects to the old edge as the inventory says. So a delete of another user that the inventory reaches the old edge as is not refused, and `admin`, which the cluster never deletes, is refused as a built-in user. |
| The hub's record of the old UUID is deleted before the edge forms. | A refusal leaves the node UNCONFIGURED, so the replay can run again. |
| The old UUID is retired in Nexus before the edge forms. | A formation that fails then leaves no old UUID behind in Nexus. |
| The replay writes the report as soon as the edge has its new UUID, and again at the end. | A replay that fails later still leaves the UUID and the patch behind. |
| The report is written however the baseline ends. | A failed step still leaves it naming each S3 key the last step made, with its secret's file, and each key entry that failed. |
| The role retires the old UUID in Nexus twice when it has a token. | Retiring, which [nexus_cluster](../../plugins/modules/nexus_cluster.py) does by marking the UUID decommissioned in Nexus, needs the credentials of a reachable cluster, even when the cluster that had the UUID no longer exists (G-NEXUS-RETIRE). Predestroy has the old edge. The replay has the new one. |

The hub's record of the old UUID is treated by its state, because the replay has to tell a lost edge from one that is
still up.
A PENDING record was never accepted and holds no writes, so it goes at once.
A DELETING record goes at once when a predestroy record shows its portal was drained.
An ACCEPTED record that is paused or suspended goes at once too: the pause or the suspension drained the old edge into the hub before it settled, so deleting the record loses nothing, and the run says so.
A record still PAUSING or SUSPENDING drained nothing, so it is handled as any other accepted record: it must read DISCONNECTED, and its delete needs `edge_rebuild_allow_data_loss`.
A DISCONNECTED record needs `edge_rebuild_allow_data_loss`.
The replay reads the hub's release and takes a DEGRADED record below 7.10.3 as it takes DISCONNECTED on any release, so
that record needs `edge_rebuild_allow_data_loss` too.
Qumulo Core 7.10.0.3 has no DISCONNECTED status: its hub reads an old edge it cannot reach DEGRADED.
The replay's refusal says so, and the check that the old edge is gone is the reader's.
An accepted record in any other status, such as ACTIVE, means the hub still reaches the old edge, so it is up, and the
replay stops.
Qumulo Core 7.10.0.3 reads an old edge that is up and in trouble DEGRADED, not ACTIVE, so on it the replay does not
stop for that edge, and with the flag it deletes the record.
Right after a lost edge is reinstalled, the hub may still show its portal connected, so the replay stops until the hub
reports it DISCONNECTED, or DEGRADED below 7.10.3.
A paused record reads DISCONNECTED from about 15 seconds after the link goes, so the replay refuses it until then as well.
A suspended record is the exception.
It reads ACCEPTED, suspended and INACTIVE whether the old edge is up or down, and never DISCONNECTED, so no wait would bring the status the first check needs, and the replay deletes it whatever its status.
That means the replay cannot tell a lost old edge from a live one.
For a suspended record that does not read DISCONNECTED, the run says so, and that an old edge still up drops its own record of the portal once it next reaches the hub.
The check that the old edge is gone is the reader's.

## What the report hands off

The replay ends with a report, `rebuild-<UTC>.yml`, whose `hand_offs` list is what a person has to do.
Each item is there because the collection either cannot do it or must not guess.

| Hand-off | Why it is left to you |
|---|---|
| `host_vars_patch`, applied first | Until it is applied, the inventory names the old UUID, or none of the edge's previous ones. The role switches the UUID in memory only. |
| The license for the new UUID, and the second pass | The collection never creates a license and never waits for one (G-LICENSE). |
| A capacity cap that waits for a quorum formation | A raised cap applies at the next quorum formation (G-LICENSE), and the report says so. |
| A spent Nexus join key, and the old UUID in Nexus | A join key registers one cluster only (G-NEXUS-KEY). Without an API token the rebuild cannot retire the old UUID (G-NEXUS-RETIRE). |
| The edge's DNS A and PTR records | They live outside the cluster, and the role does not manage them. |
| Terraform state that still names the old UUID | The collection does not edit another tool's state (G-TF-STALE). |
| The computer account's group memberships and delegations | They belong to the domain. The leave deleted them with the account, or the old account was reused and they may still stand (G-AD-JOIN). |
| A hub record of the old UUID that predestroy could not reach | The replay deletes only the declared hub's record. The record on any other hub is deleted by hand, with `portal_hub`, `state: absent` and `allow_data_loss` (G-PORTAL-STALE). |
| Each relationship into the edge, and each held one | They wait for the second pass or for a restore. |
| The source hosts whose replication fails until the patch is applied | The sources still expect the old UUID. |
| `admin`'s password on the new edge, when `edge_rebuild_admin_password` differs from `qumulo_api_password` | The new edge formed with it, and an inventory that connects as `admin` must use it. |
| Each lock key the old edge held | A rebuild does not carry a key: the cluster registers one only with its name signed by its private key, and returns neither. Register each again with `security_key`, from its private key or a signature of its name. |
| The old edge's key store, when the predestroy phase could not read it | The record then names no lock key, and the report says so. Register each key the inventory's snapshot policies declare. |
| Each snapshot policy the baseline applied without its lock key | The key was not registered when step 20 ran, and `qumulo_allow_deferred_policy_lock_keys` accepted the policy without it. Its snapshots are not locked until you register the key and run the baseline again, which sets it. |
| The directories, ACLs, shares and exports declared under the spoke roots of an edge declared paused or suspended | The spoke refuses them under its roots while the portal is paused or suspended (G-PAUSED-SPOKE-ROOTS), so the replay's baseline does not apply them. The directories and ACLs stay on the hub as they were, and the shares and exports are missing from the new edge until the type is set back and the baseline runs. The report's line names each, a share or an export with its tenant or tenants, and says to set `qumulo_portal.type` back to `read_write` or `read_only` and run the baseline, which applies them. A portal resumed with `portal_hub` or the UI needs that baseline run too. A replay in the same `ansible-playbook` process as a baseline that already printed the warning does not print it again, since Ansible prints a repeated warning once per process. |
| Each acknowledged area | Tokens to issue again to their consumers (G-TOKEN), S3 keys to hand to theirs (G-S3-KEY), replication the inventory does not declare (G-REPL-PEER), the key store (G-KMS), the network, and local data. |

The list is the other half of the acknowledgements: what you agreed to lose before the drain comes back as a thing to
do after it.

## Why the records persist

The role keeps its records in the edge's artifacts directory, beside the inventory
([The artifacts directory](architecture.md#the-artifacts-directory) says where and why).
They are the continuity between phases that may run hours or jobs apart.

- The predestroy record says an edge is safe to destroy, and a replay on its own reads it for the old edge's UUID.
- The report's `held` list names the relationships the replay held, and the restore reads it.
- The baseline and the second pass write stamps that retire those holds, and the second pass writes a restore record and a lock while it restores.

Losing the directory is not neutral.
A runner discarded after a restore deleted the old record and before its last step strands the pair, with the record that
says how to finish it gone.
A lost stamp leaves the report's claim armed, so a later second pass fails where it would only warn.
A runner without the directory has no report, so it warns where a stranded restore should fail.
So the directory has to persist across every job that runs the replay, the baseline or the second pass.
[Run the playbooks from a pipeline](../how-to/pipeline.md) says how.

## Learn more

- [Rebuild an unprotected edge](../how-to/edge-rebuild.md) gives the steps, including the Terraform variant.
- [Restore a rebuilt edge's data from its replica](../how-to/restore-replica.md) covers the relationships a rebuild
  holds.
- [License an edge](../how-to/licensing.md) and [Size and resize an edge's cache](../how-to/edge-sizing.md) cover the
  second pass and the clamp.
- [Licensing and capacity](licensing-and-capacity.md) and [Replication](replication.md) explain the two subjects this
  page touches.
- [Refusals and guards](refusals-and-guards.md) explains why the rebuild refuses so much.
- The [gap register](../reference/gaps.md) lists the ids cited above.
