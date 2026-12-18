<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Edges, hubs and portals

An edge holds a cache of data that lives on a hub, and a portal is what connects the two. This page explains the model
the collection implements: what a portal carries, why some paths on an edge are not the edge's to manage, how the cache
is sized, why the inventory declares every address by hand, and why a portal is drained before it is deleted. It also says why a
bridge, which shows a bucket's objects as files, is not a portal.

To pair an edge with its hub, see [Pair an edge with its hub through a portal](../how-to/pair-edge-with-hub.md). To
bring a hub and an edge you already run under one inventory first, see [Your first fleet](../tutorials/first-fleet.md).

## The model: a hub, its spokes and the roots between them

A hub is a cluster that holds data. A spoke is a cluster that reaches some of that data through a portal and caches
what it reads. An unprotected edge is a single-node cluster that is usually a spoke. The collection calls a spoke an edge. The portal
modules use the cluster's own terms, spoke and hub.

A portal links directories, not clusters as a whole. Each link is a root pair: a spoke root on the spoke and a hub root
on the hub. Under the spoke root the spoke shows the hub root's tree. Whether the spoke may write through the portal is
the portal's type: `read_write`, or `read_only`. The hub decides the type of an accepted portal, so changing it is a
hub-side change ([portal_hub](../../plugins/modules/portal_hub.py)), not a spoke-side one
([portal_spoke](../../plugins/modules/portal_spoke.py)).

The type can also be `paused` or `suspended`, from Qumulo Core 7.11.0 on; [Paused and suspended
portals](#paused-and-suspended-portals) covers them.

Both clusters keep a record of the portal. The spoke's record holds the hub's addresses and the hub's record holds the
spoke's, and neither holds its own ([G-PORTAL-HOSTS](../reference/gaps.md)). The collection identifies a portal by the pair of
cluster UUIDs, one portal per pair, and each root by its path on its side, never by a server id. [State management](state-management.md#keys-not-ids)
explains why identity is built from keys the inventory can state.

The inventory mirrors this. The edge declares the pairing in `qumulo_portal`: its hub, an inventory host, and the root
pairs. The hub declares only its own addresses. The edge declares the pairing because the baseline run on the edge is
the run that pairs: it names both clusters' inventory hosts to the [portal_pair](../../roles/portal_pair/) role, so the
role reaches the hub from the edge's play.

Which hosts are hubs is a fact about your fleet, not about a cluster, so `qumulo_hubs` is a group you fill. The
Terraform inventory plugin groups a host by its kind and by who formed it, and never puts a host in `qumulo_hubs`.
The edge rebuild requires the hub to be in that group and finds each portal's hub there by UUID. The baseline's portal
step and the upgrade plan read `qumulo_portal.hub` from the host entries, whatever group the hub is in. A hub may itself
be another hub's spoke. The upgrade plan treats a hub and every cluster that reaches it through `qumulo_portal.hub`, its
spokes and theirs, as one portal component.

## Paused and suspended portals

Qumulo Core 7.10.3 does not offer the two types, and 7.11.0 does. Below 7.11.0 the collection refuses both. It decides
by release and not by probing: 7.10.3 answers a request for either with "not enabled", a feature switch, and its
request enum may list the types, so the API document is no guide. On a hub below 7.11.0, `portal_hub` and the
`portal_pair` role refuse either type before any write.

The two types serve different maintenance:

- A paused portal reads ACCEPTED and ACTIVE on both sides, with client access to the spoke root off. The
  portal resumes at once when the type is set back. Choose `paused` for short maintenance during which the edge and the
  link stay up and clients must stop and come back at once.
- A suspended portal reads ACCEPTED and INACTIVE on both sides, and its spoke's refusals say it "takes no part in portal
  quorum". It stays so until the type is changed back. Through a link cut a settled suspended hub record stayed ACCEPTED
  and INACTIVE, not DISCONNECTED, for the 300 seconds it was watched on Qumulo Core 7.11.0, so the hub-side refusals of
  an unreachable portal do not fire for it. Choose `suspended` when the edge or its link will be down or unreliable for
  a while, and set it before then, while both sides read the portal ACTIVE: `portal_hub` refuses to suspend an accepted
  portal the hub reads DISCONNECTED (below).

A pause or a suspension sent while the edge or its link is already down neither drains the spoke nor completes until the
link is back: on 7.11.0 the hub takes it, but the hub's record stays PAUSING or SUSPENDING and DISCONNECTED until the
spoke is back, and then completes. So `portal_hub` refuses to pause or suspend a portal it reads DISCONNECTED, and
refuses one that already reads PAUSING or SUSPENDING and DISCONNECTED rather than wait on it. The first refusal says to
restore the link and run again once both sides read the portal ACTIVE. The second says to restore the link and run again
once the change has completed, which it does by itself once the link is back, a pause ending ACTIVE and a suspension
INACTIVE. Both say, when the spoke is gone for good, to delete the portal instead (`state: absent` with
`allow_data_loss: true`, or the [edge_rebuild](../../roles/edge_rebuild/) role).

A client that lists or creates under the spoke root of either gets HTTP 403 `fs_unavailable_error`. So does a read or a
write of anything at or under the root, and the create or any change of an SMB share or an NFS export whose path is, or
would be, there; moving one out of the root and deleting one are taken.

Either change drains the spoke first, as a change to `read_only` does. The portal reads PAUSING or SUSPENDING until it
settles ACCEPTED. With the link up, one that was read-write reads `read_only` within seconds of the change; with the
link already down when the change is sent (above), the hub reads it PAUSING or SUSPENDING with the type still
`read_write`. Once settled, a paused portal reads ACTIVE and a suspended one INACTIVE until its type is changed back.
Each side reads a paused portal INACTIVE or DISCONNECTED for a few seconds as the pause settles. A spoke cannot propose
either type: 7.11.0 answered a spoke's create of a suspended portal with HTTP 400 "Cannot create a portal of type
PORTAL_SUSPENDED: create it read-write or read-only, then change its type on the hub once the hub accepts it". A spoke
proposes `read_write` or `read_only`, and the hub sets the other two once it has accepted.

Pausing is routine maintenance, so the collection treats all four types as declared state that the roles set and keep.
That is the reason a captured paused portal replays, and a rebuilt edge comes back in its declared type.

- `portal_spoke` never changes a portal's type, and for these two its note says that the hub sets the type.
- `portal_hub` sets any of the four types on an accepted portal by a hub PATCH, from any of the others. With `wait`, it
  waits through PAUSING and SUSPENDING to the settled state: ACCEPTED and ACTIVE for `paused`, which includes the few
  seconds above, and ACCEPTED and INACTIVE for `suspended`. A PENDING portal with either type is accepted and then set in
  the same run, because a spoke cannot propose either.
- `portal_hub` refuses to pause or suspend an accepted portal that it reads DISCONNECTED. Under `wait` it first gives the
  grace that its `type` option describes, because each side reads a portal DISCONNECTED for a few seconds after a
  change of type settles, and with `wait: false` or in check mode it refuses at once. Without the refusal the portal would stay PAUSING or
  SUSPENDING, draining nothing, until the spoke is back, and a later decommission could not finish its wait on it (the
  next item). A change back to `read_write` or `read_only` on a settled portal is not refused, since that is how a pause
  ends.
- `portal_hub` also refuses a portal that reads PAUSING or SUSPENDING and DISCONNECTED, as an earlier PATCH or another
  tool leaves it with the link down, instead of waiting `wait_timeout`, an hour by default in a rebuild, for a change
  that ends only once the link is back. The `type` option of [portal_hub](../../plugins/modules/portal_hub.py) holds the
  rule: the grace, when it starts and ends, which waits apply it, when the refusal has `changed` true, and what happens
  when the deadline comes first. It applies the same grace to a pause that finished during the task and whose spoke was
  lost afterwards, which reads ACCEPTED, paused and DISCONNECTED, with a refusal of its own.
  - A read of INACTIVE, or of any status but ACTIVE, does not end the grace, since a portal with its link down was seen
    to read INACTIVE once among DISCONNECTED reads.
  - After the task's own accept or change of `spoke_hosts`, the grace starts only once the portal has read ACTIVE. A
    pause or a suspension sent just after the accept read DISCONNECTED or INACTIVE, with no ACTIVE read, for 14 to 20
    seconds on a 7.11.0 pair while the new link came up, a third of the grace, so that a slower link would be refused
    for a change that is not stuck.
  - The decommission of `portal_pair` and the drain of `edge_rebuild` wait for a pause or a suspension under way to
    settle, through `portal_hub` with no type, so the grace ends their wait with the refusal rather than at
    `wait_timeout`, whether the portal read so when the wait started or the link dropped during it. They take the
    failure of a pause that finished during the wait and whose spoke was lost afterwards as a settled pause, as the
    paragraph on paused and suspended portals below says.
  - Outside check mode a decommission of such a portal fails with this refusal, or with a timeout in its place if
    `portal_pair_wait_timeout` runs out first, unless the run gives `portal_pair_allow_data_loss`, which skips the wait
    and deletes the portal without a drain, losing the spoke writes the hub has not received.
- A portal that is QUIESCING, PAUSING or SUSPENDING is a change under way. The hub reads it `read_only` within seconds
  when it was read-write and the link is up, and otherwise its old type, until it settles, and no pair tried a PATCH
  during the transition, so a task that names another type waits for the transition to end, before it reads the portal's
  roots, and then sends its change. A task that names the type the portal is moving to, or none, sends no type change
  and waits for the transition; a root it authorizes or a `spoke_hosts` change it makes is still sent.
- The [cluster_baseline](../../roles/cluster_baseline/) role skips what a paused or suspended spoke refuses under its
  roots. The run that pauses a portal, and every run until the type is set back, would otherwise fail at step 17, 18 or
  19 on a directory, an ACL, a share or an export declared there. So while `qumulo_portal.type` is `paused` or
  `suspended`, steps 17 to 19 leave those entries out and warn of each, a share or an export with its tenant or tenants
  (G-PAUSED-SPOKE-ROOTS); the run that sets the type back applies them. A portal resumed with `portal_hub` or the UI
  needs that baseline run too. A share or an export that declares no `fs_path`, or `fs_path: null`, is held when the
  `fs_path` the cluster gives it lies under a root. A directory declared `state: absent` there is skipped too; the
  removal of a share or an export is not, since the cluster deletes those. An entry outside the roots is applied.
  `cluster_baseline_paused_hand_offs` holds the warning's line, which the rebuild's report hands off, since the rebuilt
  edge lacks those shares and exports until the type is set back and the baseline runs. The directories and ACLs stay on
  the hub as they were.
- The [portal_pair](../../roles/portal_pair/) role names its declared type to `portal_hub` on every run, so a portal
  paused by hand while the inventory says `read_write` is returned to `read_write` by the next run
  ([why](state-management.md#a-declared-portal-type-is-applied-on-every-run)). With no accepted portal and a declared
  `paused` or `suspended`, the spoke proposes it `read_write` and the hub step accepts it and sets the declared type in
  the same run.
- A decommission deletes a paused or suspended portal without a drain of its own and without `portal_pair_allow_data_loss`.
  [Below](#removing-a-portal-drain-then-delete) says why.

## Spoke roots hold the hub's data

A path inside a spoke root looks like a path on the edge, but the data in it belongs to the hub. The spoke serves it
from its cache and passes writes to the hub.

| On an edge, for a path inside a spoke root | What the collection does | Why |
|---|---|---|
| An ACL change | Refuses unless the entry sets `allow_data_loss: true`, in check mode too | The spoke passes the write to the hub, so it replaces the hub's ACL whole. The hub's own inventory may declare another one. |
| A quota or a snapshot policy | The baseline fails before it writes anything | The cluster refuses both ([G-SPOKE-PATHS](../reference/gaps.md)). Without the preflight the refusal would come at step 20, after the portal and every earlier step had applied. |
| A snapshot | The snapshot module refuses | The cluster takes no snapshot on or under a spoke root (G-SPOKE-PATHS). |
| An S3 bucket | Refused by the baseline's preflight and by the bucket module | A bucket there would serve the hub's data from the spoke's cache. |
| Capture and clone | Capture notes the path as the hub's, which the hub's capture declares; a clone leaves it out and leaves out `qumulo_portal` | The clone has no portal of its own yet, and the data is not the source's. The hub's record of the portal is keyed on the source's UUID, so the clone declares a portal of its own. |
| An edge rebuild | The drain moves exactly this data to the hub; nothing else survives | Everything outside the roots exists only on the edge. |
| A replication target | The replication step's preflight refuses a target path inside a portal root, on the spoke that owns the root and on the hub that a spoke's root links. It checks once, before any relationship, so every refusal comes before any write on either cluster. | Authorizing a relationship makes the target read-only and replaces its content with the source's. Inside a spoke root that content is the hub's; inside a hub root it is what the spokes read and write through the portal. |

The refusals leave the declaration to a place where it works. Declare ACLs, quotas, snapshot policies and buckets on the
hub, whose paths they are, or on a directory of the edge outside every spoke root. A hub's own roots may carry quotas
and snapshot policies.

The same boundary is why a rebuild says "local data". A directory outside the spoke roots, and its snapshots, exist
only on the edge. The portal can't carry them to the hub, so the rebuild stops until you pass
`-e edge_rebuild_acknowledge=local_data` and accept losing them. See [Rebuilds](rebuilds.md).

### Why a root has to be absent, and its parent present

The server creates a spoke root when the spoke proposes it, so the path must not exist beforehand and its parent must.
`portal_spoke` checks both on the spoke before it proposes. The hub root must be an existing directory on the hub,
which the spoke-side module can't see, so the order of runs has to guarantee it ([below](#why-the-hub-goes-first)).
Creating a spoke portal and proposing a root fail when repeated, and a failed proposal leaves an orphaned root on the hub
([G-PORTAL-ONESHOT](../reference/gaps.md)). The modules therefore read and match first, and check the paths before sending, so that a retry
finds nothing to repeat.

### A root moves when a directory above it is renamed

The server refuses a file-system delete or rename of a spoke root's directory, and a tree delete of a directory above it
stops on the root. Renaming a directory above it works, and it moves the root: the spoke then reports the root under the
new path, with the same name and the same hub root. A task or inventory that still lists the old path lists a root the
portal lacks.

For a listed root the portal lacks, `portal_spoke` looks for the moved root before it checks the path. A candidate is a
root of the portal that the spoke still finds by path, with the same last path component as the listed root, the same
hub root, and not listed in the task, and neither it nor the listed root lies directly under `/`: a move renames a
directory above the root, never `/`. When there is one, the module refuses whether or not the listed path could be
proposed, in check mode too. With one candidate Y:

```text
spoke root X is new, and this portal's spoke root Y maps to hub root H too: if it is X, moved when a directory above it
was renamed, list Y in its place, or list both to keep both
```

With several, Y1, Y2 and so on in path order, the refusal names them all:

```text
spoke root X is new, and this portal's spoke roots Y1 and Y2 map to hub root H too: if one is X, moved when a directory
above it was renamed, list it in its place, or list them all to keep them
```

The ending is `, or list them all to keep them` also when there is one candidate but the task already lists another root
with the same name and hub root. The message ends with `, or rename the directory back` only when the server answers
that nothing is at X's parent path. A file at the parent, or above it, gets the refusal without it.

With no such root, the module checks the path as for any new root: a path that exists gets the refusal `spoke root X
already exists on this cluster; the server creates it, so choose a path that does not exist`, a missing parent gets the
plain refusal, `the parent of spoke root X, P, is not a directory on this cluster`, and when X does not exist and its
parent is a directory it proposes X. The spoke reports a root's hub root only once the hub has, and never on Qumulo Core
7.10.0.3. Until then the module does not find the moved root, so a path that exists or a missing parent gets the same
refusals, and when the listed root does not exist and its parent is a directory it proposes the listed root beside the
moved one.

The module refuses rather than propose beside the moved root, because:

- On Qumulo Core 7.10.3, when the hub already authorizes a hub root, it authorizes another root of it at once, with
  nothing pending, so the proposal would take effect unreviewed.
- The collection has no module that removes a single root, so undoing a proposal that was a mistake takes the server's
  route below.
- Once the root is proposed, later runs find the listed root known and report no change, so nothing flags the second
  root again.

A task that lists every root of that name and hub root is how to ask for a second root: the new root is then checked
like any other and proposed.

When the listed path is the moved root as it was before the rename, there are two ways on. Renaming the directory back,
while nothing is at its old path, moves the root back to the listed path, and the spoke then reports it under that path
again. Otherwise the inventory must list the root's new path, and every other path under the renamed directory too,
because the baseline's data step makes the old path again as a plain local directory: the
[directory](../../plugins/modules/directory.py) module creates missing parents, and so does a share, export or S3 bucket
with `create_fs_path`. [Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) has the
steps and the paths to change.

The server's `DELETE /v2/portal/spokes/{id}/roots/{dir}` removes a single root; Qumulo Core 7.10.3 and 7.11.0 both have
the route. `{id}` is the spoke portal's id, which the collection does not report, and `{dir}` the root directory's file
id, which [filesystem_info](../../plugins/modules/filesystem_info.py) gives for the root's path in `found_files`;
`GET /v2/portal/spokes/` gives both, as the entry's `id` and its root's `local_root`. What was seen of it was on 7.11.0
only: it removes the root and its directory on the spoke, and another root of the same hub root stays authorized. A file
written through the moved root just before was on the hub, and the spoke reached it through the other root of the hub
root. After the last root of a hub root was deleted, the hub dropped the hub root's authorization, and its files stayed
on the hub. The route was not tried on a busy read-write root with writes the hub has not received, so do not rely on it
to keep such writes. Removing a moved root this way and proposing its old path again was not tried either.

## The edge's cache and its size

On a spoke the file system is the cache for the hub's data. Three things set how much of the hub's data an edge holds: the
capacity clamp, the eviction threshold and the disk the edge was formed on. The clamp and the disk are capacity
questions, and [Licensing and capacity](licensing-and-capacity.md#the-clamp) explains them: writing the clamp re-forms
quorum, provisioning never shrinks, and a larger disk is a rebuild. The eviction threshold,
`qumulo_capacity.free_threshold`, is the portal's own lever, and the one that needs neither a clamp change nor a
rebuild. It is the fraction of capacity the cluster keeps free by evicting data it caches for its spoke portals.

The eviction setting is one value per cluster ([portal_eviction_settings](../../plugins/modules/portal_eviction_settings.py)).
Every cluster has it and it takes effect on one that hosts spoke portals. A newly formed cluster stores 0.05 ([QUIRK-009](../reference/quirks.md)).
The baseline applies it at step 11, after the license and the clamp. The cache the cluster uses for spoke data is
readable through `portal_info`'s `cache` subset, which reports it in bytes.

Eviction is also how a cache smaller than the formation floor is kept. A new edge provisions the smaller of its
platform's limit and 1 TB at formation, before any clamp can be written
([G-EDGE-FLOOR](../reference/gaps.md)), so a cache below that is kept by telling the cluster to evict until the rest is
free. [The 1 TB floor](licensing-and-capacity.md#the-1-tb-floor) explains the floor. To act on any of this, see
[Size and resize an edge's cache](../how-to/edge-sizing.md).

## Addresses are declared, never derived

Each side of a portal reaches the other at IP addresses, and the inventory declares them. A hub gives `qumulo_portal_hosts`
as the addresses its spokes reach it at, and an edge gives its own as the addresses its hub reaches it at. Each is a
list of items with an `address` and an optional port, 3713 by default. A replication target adds
`qumulo_replication_address`, one address, and `qumulo_replication_port`, 3712 by default. None of them is
`qumulo_api_host`, which may be a name and is the address your controller uses, and none is an FQDN: the portal modules
and a relationship's target address take IP addresses only.

The collection reads none of them from the cluster's network status, and does not translate or second-guess what you
declare. There are two reasons:

- No cluster reports the address it is reached at. A portal record holds the peer's addresses only (G-PORTAL-HOSTS), so
  there is nothing on either cluster to read them back from.
- The right address depends on the path between the two clusters, which neither can see. A cluster's network status
  lists its own addresses, not the ones a peer reaches it at through NAT or a load balancer, and the address your
  controller uses is not the one the peer uses.

Making the addresses reachable is yours to do. Behind NAT, declare the addresses that reach the cluster from the other
side. The collection does nothing about NAT.

A hub host holds one address list for all its spokes. Spokes that reach the hub at different addresses can't each have
their own, so declare the one that all of them reach.

### Which address to choose

Floating IPs are the recommended addresses. A floating IP moves to another node when its node goes down, so the other
side keeps reaching the cluster. A node's own IP goes with the node. A bare-metal cluster or an edge without floating
IPs gives its node IPs, which is the best it has. A multi-AZ cluster in AWS has no floating IPs, and its targets are
the IPs of its network load balancer, covered [below](#addresses-behind-a-load-balancer).

Floating addresses are also what the cluster's own DNS name answers with. With authoritative DNS on, each answer gives
one node's floating address, which spreads clients across the nodes. A record TTL of 0, the cluster's default, makes a
resolver ask again each time so that it never hands one cached address to many clients. That spreading is for clients.
A portal peer is given the fixed list above, not a name. To turn the DNS server on, see
[Declare common settings in the inventory](../how-to/inventory-recipes.md#answer-dns-queries-for-the-clusters-own-name).

### Where the values come from

You can write them in `host_vars`, or let the Terraform inventory plugin ([terraform](../../plugins/inventory/terraform.py))
set them from the output's `portal_hosts` and `replication_address`. A value in `host_vars` outranks the plugin's. The
plugin publishes what the output gives, or what a `load_balancer_name` resolves to, and derives nothing from the
cluster. It sets `qumulo_portal_hosts` from the list and `qumulo_replication_address` from a single address.

### Addresses behind a load balancer

A multi-AZ cluster in AWS has no floating IPs. Its node IPs don't move when a node goes down, so publishing them gives
the other side an address that dies with its node. Its targets are the network load balancer's IPs. The provider forms
no load balancer, and a root's `aws_lb` exports a DNS name and no IP address. The portal modules and a relationship
take IP addresses only, so a name has to become addresses before the collection sees it ([G-TF-NLB-ADDRESS](../reference/gaps.md)).

There are two ways to do that, and they differ in what the addresses mean:

- The root reads the load balancer's network interfaces, one in each of its subnets, and publishes their IPs. They are
  every zone's IP, whatever the health of its targets when the inventory is read, and each stays the same for the load
  balancer's life. This is a fixed, complete list.
- The root publishes the name as `load_balancer_name`, and the plugin resolves it on the controller each time it reads
  the output, a cached read included. This is a snapshot of what the name answers at that moment.

The snapshot can be shorter than the fixed list. AWS documents that, with cross-zone load balancing off, a load
balancer's name stops answering with a zone's IP while that zone has no healthy target. With cross-zone load balancing
on, AWS keeps every zone's IP in the name while any target is healthy. A run during an outage would publish fewer
addresses. The portal modules would then take the missing zone out of the portal's host list until a
later run put it back, and `replication_address` could move to another zone and back.

The plugin guards against this where it can. With the inventory cache on, it fails the source when a name resolves to
fewer addresses than the cache recorded, and it names the missing ones. Publishing the interfaces' IPs avoids the
snapshot altogether, and the portal's host list holds every zone through an outage, so Ansible leaves it alone.

Neither way is failover for a connection. The portal's host list and a relationship's target address are stored as IP
literals, and the collection never resolves a name per connection, so what matters is that the stored list is complete
and stable. A relationship takes one address, so it reaches one zone's node either way. An outage of that zone stalls
replication until the zone recovers or you change `replication_address`.

A load balancer formed again comes back with other IPs. The next run publishes them, the portal modules change their
hosts in place, and the baseline's replication step changes the relationship's address in place.

To publish the addresses in either form, or to clear a failed source, see
[Use a Terraform root's output as the inventory](../how-to/terraform.md).

## Why the hub goes first

A pairing is two records made by two calls: the spoke proposes the portal and its roots, and the hub accepts them and
authorizes the roots. Accepting is one-shot, so the hub-side module accepts only a PENDING portal. The `portal_pair`
role also asserts that both clusters run the same Qumulo Core version before it proposes
([below](#one-release-one-writer-at-a-time-on-the-hub)). Accepting a portal, or changing its type, makes both clusters unavailable briefly. The modules
wait through that, reading until the portal is ACCEPTED and ACTIVE.

Each hub root must exist when the edge proposes. Directories come after the portal in the baseline's order of areas, so
that a directory may lie under the roots the portal authorized ([the order of
areas](architecture.md#the-order-of-areas)). With Ansible's linear strategy, the default, every host finishes the
portal step (step 16) before any host starts the directories (step 17). A `hub_root` that the same run declares would
therefore not exist yet when its edge pairs. So bring the hub to its baseline first, and then its edges.

Under `--check` the role predicts each side's change and waits for nothing, and the hub-side module predicts the accept
of a proposal that an earlier task in check mode would have made, with a note. [State
management](state-management.md#check-and-diff) says what a check run can and can't tell you.

## One release, one writer at a time on the hub

A portal connects only clusters on one release, which is why the `portal_pair` role asserts, before it proposes, that
both clusters run the same Qumulo Core version.

Only the hub-side calls take turns. Hub portal writes carry no ETag ([G-PORTAL-ETAG](../reference/gaps.md)), so two edges
pairing with the same hub at once could overwrite each other without either noticing. The role sends the hub-side calls
one host at a time, and that protects only within a single play.

The same-release rule reaches into upgrades. A portal is down from its component's first commit to its last, and a
spoke serves nothing from its portal roots meanwhile. The upgrade plan therefore commits a component in waves, with
every spoke before its hub, and refuses a hop that would leave members that began on one release on two.
[Upgrades](upgrades.md) covers the ordering.

## Removing a portal: drain, then delete

A read-write portal can hold writes that the spoke has accepted and the hub has not. The collection drains the
portal before it deletes it, on a hub that runs Qumulo Core 7.10.3 or later, so that the writes reach the hub before the
delete, rather than relying on the delete to flush them.

The drain is a type change on the hub. Setting the portal to `read_only` stops the spoke's clients writing through it,
and the portal reports QUIESCING until the writes already accepted reach the hub. The hub-side module waits for that by
default, and so does the `portal_pair` role, which also waits until the spoke shows the portal read-only. Only then
does the role delete the spoke portal, and after that it waits until the hub's record is gone too. A record that stays
on the hub keeps occupying one of the hub's portal slots.

A portal needs no drain in four cases:

- **PENDING.** The hub has not accepted the portal, so it holds no spoke writes.
- **DELETING.** The spoke portal is already deleted by an earlier run, and the hub refuses a type change on it. The role
  skips the drain and waits for the record to go.
- **DISCONNECTED.** The hub can't reach the spoke, so nothing can be drained. Deleting the portal loses whatever the
  spoke accepted that the hub did not receive.
- **Paused or suspended.** The change to either type drains the spoke first, as the drain here does, so a settled paused
  or suspended portal has no spoke write left to lose, and the role deletes it without a drain of its own. A portal that
  is still PAUSING or SUSPENDING has not finished its drain, so the role first waits for it, through `portal_hub` with
  no type, and then acts on what it settled as, unless the hub refuses it after the grace, which refuses the
  decommission as below. Settled paused or suspended, it is deleted without a drain. Settled
  as anything else, as when someone changes the type back, the spoke writes again, so the role drains it as any
  read-write portal first; deciding from the first read would delete it with no drain and no consent. A wait that fails
  without `drained: true` fails before any delete. A delete without force removes both records of such a portal. This
  holds for a pause or a suspension that the role saw settle, ACCEPTED and paused or suspended. The hub alone cannot
  tell a suspended spoke that is up from one that is down, since it reads the record ACCEPTED, suspended and INACTIVE
  either way.

  Each side reads a pause or a suspension DISCONNECTED for a few seconds as it starts and again as it settles, and a
  delete during the transition is refused by the server. The role does not refuse the portal for that status: it waits
  for one under way to settle, which for a paused portal ends once it reads ACTIVE, after that window. `portal_spoke`
  and `portal_hub` then wait while a portal that reads paused or suspended also reads DISCONNECTED, for the grace that
  the `allow_data_loss` option of `portal_hub` describes before the delete, which it already gives a DEGRADED hub portal
  below 7.10.3, and up to
  `wait_timeout` for the hub's record after the spoke's delete, which reads DELETING. They refuse it only if it still
  does, saying that the other side may be lost. The wait keys on the type the portal reads. A portal still PAUSING or
  SUSPENDING from read-write reads `read_only` within seconds of the change while the link is up, and `read_write` with
  it down, so a delete by the modules of one that reads DISCONNECTED is refused at once, as any DISCONNECTED portal is.
  The DISCONNECTED case above, where a forced delete does lose the writes, is for any other portal. A settled suspended
  hub record reads INACTIVE, not DISCONNECTED, whether or not its spoke is up, so it does not produce this refusal.
  `portal_pair_allow_data_loss` skips the wait, and for a PAUSING or SUSPENDING portal the hub reads DISCONNECTED it
  deletes without waiting for the pause to settle and without a drain, losing the spoke writes the hub has not received.
  No pair tried a forced delete of a hub record still PAUSING or SUSPENDING, so the hub's delete may fail; the role's
  task for it then fails with the module's message, after the spoke portal is already deleted. Without it, outside check
  mode, the decommission of a portal that is PAUSING or SUSPENDING and DISCONNECTED waits through `portal_hub` and is
  refused with the refusal above after the grace, or with a timeout in its place if `portal_pair_wait_timeout` runs out
  first. A portal that was PAUSING, settles as paused and then reads DISCONNECTED because the spoke was lost, ends the
  wait the same way, and `portal_hub` returns `drained: true`
  with its refusal, as its `RETURN` says. The role does not fail on that. It takes the portal as settled paused, or
  suspended for a suspension, as it takes one it found paused, and goes on to the deletes without a drain. Without
  `portal_pair_allow_data_loss`, the spoke portal's delete comes first and refuses after its grace while the spoke
  reads its record DISCONNECTED, saying that the pause drained the spoke, or fails to connect when the spoke does not
  answer; either way nothing is deleted on either side. When the spoke reads itself ACTIVE, its delete goes through, and
  if the hub's record is left, the hub's delete refuses it after its own wait, as for a portal found paused at the
  start. With the flag both deletes are forced and lose nothing when the spoke answers; when it is gone, [remove only
  the hub's record](../how-to/pair-edge-with-hub.md#remove-only-the-hubs-record-of-an-edge-that-no-longer-exists).

One more case refuses the delete instead of skipping the drain. The collection drains a portal only on a hub that runs
Qumulo Core 7.10.3 or later, and Qumulo Core 7.10.0.3 refuses making a portal read-only. On a hub below 7.10.3 the
`portal_pair` role reads the hub's release and fails before any change for an accepted read-write portal the hub reaches.
A portal the hub reads DEGRADED there is not one: Qumulo Core 7.10.0.3 reads an edge it cannot reach DEGRADED, so below
7.10.3 the role takes DEGRADED as it takes DISCONNECTED on any release, as the next paragraph says.
For an edge that is up, upgrading the hub and the spoke to 7.10.3 or later lets the hub drain it;
`portal_pair_allow_data_loss` instead consents to deleting the portal without the drain. For an edge that is gone, only
the hub's record is left, and `portal_hub` with `allow_data_loss` deletes it. A PENDING, DELETING, DISCONNECTED or
already read-only portal, or a DEGRADED one below 7.10.3, is not refused for the release. A rebuild's predestroy phase
stops the same way, and `edge_rebuild_allow_data_loss` is its flag.

A DISCONNECTED portal is the one the collection refuses to guess about, and below 7.10.3 so is a DEGRADED one. The spoke
refuses its own delete only when it sees itself disconnected, so a hub that sees the spoke DISCONNECTED while the spoke
sees itself ACTIVE would let a read-write spoke go without a drain. The role checks the hub's view first and fails before any change, unless
`portal_pair_allow_data_loss` consents to the loss, and deletes the portal without the drain, a read-only one included.
For a DEGRADED portal the message names the hub's release. The status can be brief, or the hub's address for the spoke can be
wrong, so the failure advises running the role again later before consenting. See [Refusals and
guards](refusals-and-guards.md) for why a loss waits for consent.

A rebuilt edge leaves a hub record that no drain can reach. A rebuild gives the edge a new UUID, and the hub's record is
keyed on the old one. The hub has no marker for a record whose spoke is gone, and a delete without force never finishes
([G-PORTAL-STALE](../reference/gaps.md)). Removing it takes `allow_data_loss` on the hub-side module, which forces the
delete. The rebuild deletes the stale record before the edge forms. It forces it without asking only when the record
holds no writes: a PENDING record, a DELETING one whose predestroy record shows the portal was drained, or an ACCEPTED
one that is paused or suspended, since the pause or the suspension drained the old edge into the hub before it settled.
A DISCONNECTED record, left by an edge that was lost without a drain, needs `edge_rebuild_allow_data_loss`, and the
writes the hub had not received are lost. A record still PAUSING or SUSPENDING drained nothing, so it is handled as any
other accepted record: it must read DISCONNECTED, and its delete needs `edge_rebuild_allow_data_loss`. A suspended
record reads ACCEPTED, suspended and INACTIVE whether its spoke is up or down, so no read of it shows that the old edge
is gone. Below Qumulo Core 7.10.3 `portal_hub` and the replay take a DEGRADED record as they take DISCONNECTED on any
release. Qumulo Core 7.10.0.3 has no DISCONNECTED status and reads a spoke it cannot reach DEGRADED, as it reads a
reachable spoke in trouble, so its status does not tell a lost spoke from one in trouble. On it, a delete without force
leaves such a record DELETING and DEGRADED, so deleting it needs the same consent, and only the reader's check that the
old edge is gone guards it. An accepted record in any other status, such as ACTIVE, means the hub still reaches the old
edge, so it is up, and the replay stops. A paused record has to read DISCONNECTED too. A suspended record is the
exception. It reads ACCEPTED, suspended and INACTIVE whether the old edge is up or down, and never DISCONNECTED, so the
replay deletes it whatever its status, says that it cannot tell a lost old edge from a live one, and says that a live
one drops its own record once it next reaches the hub. The check that the old edge is gone is the reader's.
[Rebuilds](rebuilds.md) has the whole sequence.

## Bridges are not portals

A bridge is a directory on a cluster that shows the objects of a cloud bucket as files. No second cluster takes part, so
a bridge has nothing to do with `portal_hub`, `portal_spoke` or an edge. No portal module reads or writes a bridge, and
no bridge module reads a portal. Bridges are a preview feature of Qumulo Core, and
[Serve a bucket's objects through a bridge](../how-to/bridges.md) says what that means for your cluster.

The two share the privileges PORTAL_SPOKE_READ and PORTAL_SPOKE_WRITE, which Qumulo Core's bridge routes check, and
machinery that Qumulo Core built for spokes. That machinery is why a bridge, like a spoke root, moves when a directory
above it is renamed, and the bridge's path then differs from the one an inventory lists ([A root moves when a directory
above it is renamed](#a-root-moves-when-a-directory-above-it-is-renamed) describes what the portal modules do about a
moved root). It is also why creating or deleting a bridge pauses file access across the whole cluster briefly.

An edge cannot hold a bridge. A bridge needs an object-backed cluster, such as Cloud Native Qumulo, and an unprotected
edge is not one.

## What the collection leaves alone

- It does not derive, translate or second-guess an address, and it does not manage NAT.
- It does not change a root in place. A listed spoke root that the spoke reports mapped to another hub root fails before
  any write, since the server can't change it. The spoke reports a root's hub path only once the hub has, and never on
  Qumulo Core 7.10.0.3. Until then `portal_spoke` takes the listed hub root as matching and changes nothing for that
  root, so an inventory `hub_root` that differs from the one the root was proposed with does not show there: the task
  adds no note and makes no write for it. It shows at the `portal_pair` role's `portal_hub` step, which refuses the
  inventory's hub root with "is not proposed by spoke" and names the hub roots the spoke proposed that the task does
  not list. A spoke root cannot change in place, so the remedy is either to name in the inventory the hub root the
  spoke root was proposed with, or to delete the spoke portal and propose it again, as that refusal says.
- It does not let a spoke change an accepted portal's type. `portal_spoke` applies its `type` only when it creates the
  portal, and a different value later adds a note and changes nothing. The hub decides.
- It does not touch roots that the spoke proposed outside `qumulo_portal.roots` (the
  `portal_pair` role's `portal_pair_roots`), or wait for them.

## Learn more

- [Pair an edge with its hub through a portal](../how-to/pair-edge-with-hub.md) declares, applies, checks and removes a
  portal.
- [Size and resize an edge's cache](../how-to/edge-sizing.md) and [Rebuild an unprotected edge](../how-to/edge-rebuild.md)
  act on the cache and the drain described here.
- [Use a Terraform root's output as the inventory](../how-to/terraform.md) publishes the addresses, and [The Terraform
  inventory plugin](../reference/terraform-inventory.md) lists the output fields and the expression for each resource.
- [Replication](replication.md) covers the relationship that shares the addresses above, and [Upgrades](upgrades.md) the
  order in which a hub and its spokes commit.
- [Variables](../reference/variables.md) lists `qumulo_portal`, `qumulo_portal_hosts` and
  `qumulo_replication_address`, and the [gap register](../reference/gaps.md) holds the G- entries and the
  [quirk register](../reference/quirks.md) QUIRK-009.
- `portal_pair` is the role that pairs and decommissions, and
  [portal_info](../../plugins/modules/portal_info.py) reads each side's record.
