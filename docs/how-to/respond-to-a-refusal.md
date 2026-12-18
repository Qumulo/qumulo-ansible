<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Respond to a refusal

This page says, for each kind of refusal, what to read, what lifts it and how to give that for one run.
It recognises a message by a few words only; [Troubleshooting](../reference/troubleshooting.md) has the full text.
For why the collection refuses instead of guessing, see [Refusals and guards](../explanation/refusals-and-guards.md).

## Before you start

- You have run a playbook of this collection and it stopped with a refusal.
  [Your first cluster](../tutorials/first-cluster.md) shows the first one.
- You have the whole message. The way out is in it.

## What a refusal tells you

Every refusal works the same way:

- It comes before the write it guards. That write has not been sent; steps before it in the same run may have applied.
- It names what it found and why that stops it.
- It says what would lift it: a fix to the inventory, a consent flag, or a step to run first. Where nothing lifts it, it
  says so.

Find the kind in the table, then go to its section. The message text for each kind is in
[Troubleshooting](../reference/troubleshooting.md); the ids in the messages, such as `G-CLAMP-SHRINK`, are entries of
the [gap register](../reference/gaps.md).

| The message says | Kind | What lifts it |
|---|---|---|
| `identity guard: ...; no credentials were sent` or `identity guard: ...; the password was not sent again` | [The wrong cluster](#the-wrong-cluster) | A fix to `qumulo_api_host` or `qumulo_cluster_uuid`. No flag. |
| Names a flag to set: `set allow_...`, `..._allow_data_loss`, `set recreate=true`, `needs allow_decrease=true`; for a bridge, `set allow_data_loss=true to delete it`, `set allow_data_loss=true to start it` or `set allow_data_loss=true to delete the bridge` | [A consent flag](#a-consent-flag) | The named flag, for one run (for the clamp, see [Lower a clamp](#lower-a-clamp); for bridges, see [Delete a bridge that holds client changes](#delete-a-bridge-that-holds-client-changes), [Delete a Frozen bridge that holds files or a running job](#delete-a-frozen-bridge-that-holds-files-or-a-running-job) and [Start a Frozen delete](#start-a-frozen-delete)). |
| `<host>: the inventory sets <names>, which this role reads only from the run that needs it: ...` | [A consent in the inventory](#a-consent-in-the-inventory) | A change to the inventory: remove each variable the message names, and pass the `-e` it gives on the run that needs it. |
| `needs -e qumulo_rebuild=true`, `belong to Terraform by qumulo_terraform_owned_areas`, `belong to Terraform by qumulo_managed_by: terraform_provider`, `the bridge at <path> was created with <field> ..., and the task gives ...` | [A declaration](#a-declaration) | The declaration, or a change to the inventory. For a bridge, [a bridge's fixed configuration](#a-bridges-fixed-configuration). |
| `type paused requires Qumulo Core 7.11.0 or later`, `portal_pair_type is paused, which needs Qumulo Core 7.11.0 or later on the hub`, `its type can change to ... only once it is ACCEPTED`, `is still PAUSING after ...`, `is gone; the spoke deleted it while its type was changing`, `DISCONNECTED ..., so the hub cannot reach the spoke` | [A portal that cannot take its type yet](#a-portal-that-cannot-take-its-type-yet) | An upgrade of the hub, a declared type the release takes, a wait until the portal is ACCEPTED, or the link back when the hub reads the portal DISCONNECTED. No flag, or, for a decommission, `portal_pair_allow_data_loss` (`edge_rebuild_allow_data_loss` in a rebuild). |
| `Validation of arguments failed:`, then `<variable>[.<path>].<key>. Supported parameters include: ...` or a message about a value; at step 2, `... sets smb_settings.<key>, which smb_settings does not take`; from the upgrade plan, `the qumulo_upgrade_images entry ... sets <key>, which a mapping does not take` | [A key the variable does not take](#a-key-the-variable-does-not-take) | A fix to the inventory: correct the key or value, or remove the key. |
| `... would lose its connection`, `... carries this play's connection`, `The cluster's network status is unavailable`, `set qumulo_management_network` or `set qumulo_cluster_port`, `qumulo_management_network is ..., which is ...`, `Step 3's network document would drop ..., the address this play connects to ... from step 3 on`, `Step 3's network document would drop <name> (<addresses>), the address this play connects to, which would cut`, `Step 3's network document would drop <name> (<addresses>) and keep <addresses>; the play, which stays on <name>`, `Step 3's network document would remove network ..., on which the network status shows ...`, `Step 3's network document would change network ... from DHCP to STATIC, on which the network status shows ...`, `From step 3 on this play connects to qumulo_api_host_after, ..., which resolves to no address on the controller`, `... is on HOST network ..., which is not on the cluster yet`, `With qumulo_api_host_after set, that needs only -e qumulo_allow_management_disruption=true` | [A tenant or network write that would cut the play off](#a-tenant-or-network-write-that-would-cut-the-play-off) | A declaration, `qumulo_management_network` or `qumulo_cluster_port`, or a fix to the tenants' REST switches or bindings, or to `qumulo_api_host_after`. The consent `qumulo_allow_management_disruption` skips the rule, except in a rebuild's preflight ([Rebuilds](../reference/troubleshooting.md#rebuilds)), and the consent never lifts the "from step 3 on" drop, the removal of the network the status shows `qumulo_api_host_after` on, the drop of an address of a `qumulo_api_host` that is a name, a `qumulo_api_host_after` that resolves to no address, or one that only a HOST network step 3 adds holds. For `qumulo_api_host` on a network step 3 removes, the consent lifts the refusal only with `qumulo_api_host_after` set to an address step 3 keeps, and for a name only `qumulo_api_host_after` does. |
| `... holds ...; a release bound to ... naming O2 ...` | [A held record](#a-held-record) | A `release` entry for that record, for one run. |
| `Put the license document ... then run ...` | [A hand-off](#a-hand-off) | The step the message names. |
| `maybe_applied: true` in the result | [A run that stopped in the middle](#a-run-that-stopped-in-the-middle) | Run the task again. |

Refusals that belong to one task have their own sections of Troubleshooting:
[an upgrade](../reference/troubleshooting.md#upgrades), [a rebuild](../reference/troubleshooting.md#rebuilds),
[an adoption](../reference/troubleshooting.md#adoption).

## The wrong cluster

Every module reads the cluster's UUID before it sends a password. A refusal that starts `identity guard:` means the
address reached a different cluster than the inventory names, or a node that is not formed.

1. Compare the two UUIDs in the message: the one found, and the one expected.
2. Decide which is wrong. If the host entry's `qumulo_api_host`, or `qumulo_api_host_after` where the message names
   that address, points at the wrong cluster, correct the address. If the cluster is right and the inventory is stale,
   correct `qumulo_cluster_uuid`. For a rebuilt edge, apply the
   `host_vars_patch` from its rebuild report rather than editing the UUID by hand
   ([Rebuild an unprotected edge](edge-rebuild.md#work-through-the-report)).
3. Run the playbook again.

No flag lifts this refusal. If the message says `cannot read the node state`, check the address, the port and that the
cluster is up instead.

A host with no `qumulo_cluster_uuid` takes `QUMULO_EXPECTED_CLUSTER_UUID` when it is exported and the inventory holds one
cluster; in an inventory of several, an exported one refuses the host instead. With neither, it does not refuse: it warns `identity guard disabled`, and no task checks which cluster it reaches. Add the UUID.
[The identity guard](../explanation/authentication.md#the-identity-guard) explains the check.
The messages are in [Troubleshooting](../reference/troubleshooting.md#connecting).

## A consent flag

A change that loses something waits for you to say yes. The message names the flag.
A flag is an option of the module that refused, so how you give it depends on what ran the module.
In every case, read what the message says you lose, set the flag for the run that needs it, and remove it afterwards.
The messages are in [Troubleshooting](../reference/troubleshooting.md#refusals-that-wait-for-consent).

### Change the connection

A change that would cut the run off from the cluster names `allow_management_disruption`. The baseline takes it as the
run-level variable `qumulo_allow_management_disruption`. Pass it with `-e` to the one run that needs it, never in the
inventory, where it would apply to every later run too. The same flag covers a change to the password or role of the
user the run connects as. It does not cover the delete of that user: the baseline refuses it whatever the run sets,
because every later request would connect as the deleted user and fail. With an access token, or a login name the
baseline's opening check does not match, such as one qualified with the cluster's own name (`CLUSTER\svc`), the
refusal comes from `local_user` at step 13 and says to delete the user from a run that connects as another user, and
that `qumulo_allow_management_disruption` does not lift it. Run the baseline connected as another user
instead: set `qumulo_api_username` and `qumulo_api_password`, or `qumulo_api_token`, to another user's; that user needs
the privilege to delete local users.

A network change that drops `qumulo_api_host` also needs `qumulo_api_host_after`, the address later tasks connect to:

```sh
ansible-playbook qumulo.cluster.baseline -i inventory -l edge01 \
  -e qumulo_allow_management_disruption=true \
  -e qumulo_api_host_after=10.0.0.11
```

The same flag covers a certificate the pinned CA would not verify. For that, `qumulo_ssl.ca_path_after` naming the new
chain's authority is the alternative; see [Manage the cluster's TLS certificate](manage-certificates.md).

### A tenant or network write that would cut the play off

A write that leaves the network the play connects on in a tenant without REST is refused, and so is one the collection
cannot judge. With one tenant, turning REST off on the only tenant is refused too; with two or more, the network the play
connects on is looked up. The message says which, and what to set:

1. A message that names `qumulo_management_network` or `qumulo_cluster_port` asks for a declaration. Give the id of the
   network your play reaches the cluster on, or the port the cluster listens on for it
   ([Declare the management network and the cluster port](tenants.md#declare-the-management-network-and-the-cluster-port)).
   Put them in the host's file, since they describe the path to the cluster and stay true for every run.
2. A message that says a tenant would be left with REST off asks for a change to the inventory: keep
   `rest_api_enabled`, or `web_ui_enabled` where the cluster port is 443, on the tenant that holds the network, or list
   the network under a tenant that has it.
3. A message that names `qumulo_allow_management_disruption`, other than those in items 4 and 5, is the consent: the write
   drops the network that carries the play, and the message says to pass `-e qumulo_allow_management_disruption=true`
   on a run limited to this cluster, with `qumulo_api_host_after`, as in the section above.
4. A message that says "From step 3 on this play connects to qumulo_api_host_after" judged the write on that address,
   because step 3 changes the network document and the play moves there. Fix that address's network as the message says,
   or set `qumulo_api_host_after` to an address on a network that keeps the play's connection. Where the message says
   step 2 cannot judge step 3 or the writes after it, leave `qumulo_api_host_after` unset when the run's writes keep
   `qumulo_api_host`'s connection, or, on host-managed networking with the network status unavailable, run again once
   the status reads. A play behind NAT or a load balancer, or on host-managed networking with the status unavailable,
   with two or more tenants that needs the move can only pass `-e qumulo_allow_management_disruption=true` on a run
   limited to this cluster, which skips the rule for every write of the run. Where step 3's document also drops
   `qumulo_api_host_after`, item 5's message comes in place of the one that says step 2 cannot judge; follow item 5. Where step 3 removes the network that the network
   status shows `qumulo_api_host_after` on, item 7's message comes in its place. Where `qumulo_api_host_after` resolves to
   no address on the controller, set it to a name that resolves or to an IP address; where it is on a HOST network that
   step 3 adds, "which is not on the cluster yet", move it to an address on a network the cluster already has, and move
   the play to the new network in a later run. Neither is lifted by the consent.
   [Where the play connects from step 3](../explanation/multitenancy.md#where-the-play-connects-from-step-3) says why,
   and what to set in the inventory after a run that moves the play.
5. A message that says "Step 3's network document would drop" an address, "the address this play connects to ... from
   step 3 on", names `qumulo_api_host_after`, which step 3 would remove. `qumulo_allow_management_disruption` does
   not lift it. Set `qumulo_api_host_after` to an address that document keeps, or leave it unset where step 3 keeps
   `qumulo_api_host`. Where `qumulo_api_host_after` resolves to the addresses of `qumulo_api_host`, the message says
   the address is the one the play connects to "before step 3 and from step 3 on", and instead of leaving it unset
   offers to keep the address in the document. There, where `qumulo_api_host` is an IP address and
   `qumulo_allow_management_disruption` is not set, it also says to pass `-e qumulo_allow_management_disruption=true` on
   a run limited to this cluster.
6. A message that says "Step 3's network document would drop" a name with its addresses in parentheses, then either
   "the address this play connects to, which would cut" or "and keep" other addresses, names `qumulo_api_host`, a name,
   one of whose addresses step 3 would drop while `qumulo_api_host_after` is unset.
   `qumulo_allow_management_disruption` does not lift it. Set `qumulo_api_host_after` to an address that document
   keeps, which needs no flag, or keep the name's addresses in the document. The "and keep" form is for a document
   that keeps some of the name's addresses: it says that the play may try the dropped address first on every request
   and wait out `request_timeout` there, or reach whatever answers on it, and it is refused all the same. It offers a
   kept address as `qumulo_api_host_after`, or keeping the dropped one.
7. A message that says "Step 3's network document would remove network" with its id and name, or "would change
   network" with its id and name "from DHCP to STATIC", "on which the network status shows" an address, names a network
   that step 3 removes or retypes and that carries the play's address, which no range of the current document holds.
   Where the address is the one the play connects to "from step 3 on", it is `qumulo_api_host_after`, and
   `qumulo_allow_management_disruption` does not lift it. Where the removed network
   is a HOST network, keep it in the document: the message offers nothing else. Where it is a DHCP network, set
   `qumulo_api_host_after` to an address that document keeps, or keep the network in the document; the message also
   offers to leave `qumulo_api_host_after` unset where it is not on `qumulo_api_host`'s own addresses and step 3 keeps
   every address of `qumulo_api_host`. Where `qumulo_api_host_after` resolves to the addresses of `qumulo_api_host`, the
   message never offers to leave it unset. Where step 3 also drops `qumulo_api_host`, an IP address, or removes its
   network, while the flag is off, the first remedy starts with passing the flag. Where step 3's document also drops
   another address of `qumulo_api_host_after` from a range, the message follows the one of item 5. Where the address
   is the one the play connects to, with no "from step 3 on", it is `qumulo_api_host`: for a name, set
   `qumulo_api_host_after` to an address the document keeps; for an IP address, pass
   `-e qumulo_allow_management_disruption=true` on a run limited to this cluster and set `qumulo_api_host_after`; or keep
   the network. With `qumulo_api_host_after` already set to an address the document keeps, the message for an IP
   address says it needs only the flag. A run that has no network status to read, as one with one tenant, no tenant
   create and `qumulo_api_host_after` unset has none, is not judged.

A rebuild's preflight gives these after an opening of its own; [Rebuilds](../reference/troubleshooting.md#rebuilds)
has them.

Outside a rebuild's preflight, setting `qumulo_allow_management_disruption` for a tenant write skips the rule for the
whole run, and a mistake can end the connection. [Regain REST access](tenants.md#regain-rest-access) says how to
recover. Every message is in [Troubleshooting](../reference/troubleshooting.md#the-plays-connection).

### Change the password of admin

Changing the password of `admin` also changes the console and SSH password of every node
([G-ADMIN-OS](../reference/gaps.md)).
For `admin`, run `qumulo.cluster.admin_password_rotate`; it sets both flags the change needs.
[Rotate the admin password](rotate-admin-password.md) gives the steps.

To change it from the baseline instead, `allow_admin_password_change` is a key of the user's item in
`qumulo_local_users`:

```yaml
qumulo_local_users:
  - name: admin
    password: "{{ qumulo_api_password_after }}"
    update_password: always
    allow_admin_password_change: true
```

When the run connects as `admin`, also pass `-e qumulo_allow_management_disruption=true`, because `admin` is then the
user the run connects as.
The baseline switches to the new password only for the rest of that run. Afterwards make the new password the host's
`qumulo_api_password`, and remove `allow_admin_password_change` and `update_password: always`.

### Delete a portal that cannot drain

Deleting a portal the hub sees DISCONNECTED, or DEGRADED on a hub below Qumulo Core 7.10.3, discards spoke writes the hub
has not received, and so does deleting an accepted read-write portal the hub reaches on a hub below 7.10.3, where the
collection does not drain. A paused or
suspended portal loses none, since the pause or the suspension drained the spoke into the hub, and a read-only portal on a hub below 7.10.3 holds none, so there the flag stands for the check that the spoke is gone. The
role names `portal_pair_allow_data_loss`; `portal_hub` names `allow_data_loss`; a rebuild names `edge_rebuild_allow_data_loss`.
None is part of the baseline, which never removes a portal.

When the message says that the collection drains a portal only on Qumulo Core 7.10.3 or later, the hub's release stops
the drain. If the edge is up, the conditions of steps 1 and 2 do not apply: upgrade both clusters to 7.10.3 or later and
run again, and the role drains the portal; or, if the writes the hub has not received can be lost, pass the flag with
`-e` to the run that refused, as step 2 shows. If the edge is gone, delete only the hub's record, as [Pair an edge with
its hub](pair-edge-with-hub.md#remove-only-the-hubs-record-of-an-edge-that-no-longer-exists) shows.

Below 7.10.3 the `portal_pair` role, `portal_hub` and the replay of a rebuild take a DEGRADED hub portal as a spoke the
hub cannot reach, as they take DISCONNECTED on any release. The role's refusal for one says the hub sees the spoke
DEGRADED, and a rebuild's predestroy phase quotes it with its own flag. Qumulo Core 7.10.0.3 has no DISCONNECTED status: its hub reads a spoke it cannot reach DEGRADED, which is
also its status for a reachable spoke in trouble. When the message of `portal_hub` with `state: absent` says that
whether the spoke is lost is not known, decide by step 1, which looks at the spoke itself.
[Refusals and guards](../explanation/refusals-and-guards.md) says how long `portal_hub` waits before it refuses.

A message that a portal is paused or suspended and (still) DISCONNECTED, and that a forced delete loses no spoke
writes, means the portal is paused or suspended and a side reads it DISCONNECTED. Each side does so for a few seconds
as the pause starts and as it settles. "Still DISCONNECTED after <N>s" says the module waited <N> seconds for that to
stop: 60 at most, or `wait_timeout` if that is shorter, and up to `wait_timeout` for a record that is DELETING. "Is
paused and DISCONNECTED", with no wait, comes from `wait: false` or check mode. If the other side is up, run again; if
it is gone for good, pass the same flag as below: it loses nothing for such a portal.

1. Check that the edge is really gone. The status can be brief, or the hub's `spoke_hosts` can be wrong, so if the edge
   is up, run again later. On a hub below 7.10.3, a DEGRADED edge may be up: Qumulo Core 7.10.0.3 reads an edge it
   cannot reach, or one in trouble, DEGRADED, and the role's refusal for it says so. If it is up, fix that, and run again
   once the hub reads it ACTIVE.
2. If the edge is gone for good and its unreceived writes can be lost, pass the flag with `-e` to the run that
   refused:
   - The removal of a portal with `portal_pair_state: absent`, which is a direct run of `portal_pair`: add `-e portal_pair_allow_data_loss=true` to the removal play in [Pair an edge with its hub](pair-edge-with-hub.md#remove-a-portal).
   - A `portal_hub` task of your own: set `allow_data_loss: true` on it, as [Pair an edge with its
     hub](pair-edge-with-hub.md#remove-only-the-hubs-record-of-an-edge-that-no-longer-exists) shows.
   - The drain of a rebuild, after you fixed the cause and the phase failed again:

     ```sh
     ansible-playbook qumulo.cluster.edge_predestroy -i inventory -l edge01 -e edge_rebuild_allow_data_loss=true
     ```

   - The replay of a rebuild, which refuses to delete the hub's DISCONNECTED record of the old edge's UUID, or its
     DEGRADED record on a hub below 7.10.3. When the edge was reinstalled in place, the old edge is gone and step 1 does
     not apply. When the new edge runs on other hardware, do step 1 first. On a hub below 7.10.3 the refusal asks for
     that check, because Qumulo Core 7.10.0.3 also reads an old edge that is up and in trouble DEGRADED. Then run:

     ```sh
     ansible-playbook qumulo.cluster.edge_rebuild -i inventory -l edge01 -e qumulo_rebuild=true -e edge_rebuild_allow_data_loss=true
     ```

For the rebuild, see [Rebuild an unprotected edge](edge-rebuild.md#if-the-drain-fails).

### Lower a clamp

The baseline refuses a clamp below the stored one. No flag of the baseline lifts it, because provisioned capacity never
shrinks (`G-CLAMP-SHRINK`). Either put the stored value back in `qumulo_capacity.clamp`, or make the cache smaller by
the route `qumulo.cluster.edge_cache_resize` chooses. [Size and resize an edge's cache](edge-sizing.md) gives the steps.
On the `below_floor` route, set `qumulo_capacity.free_threshold` instead.

### A consent in the inventory

The `edge_rebuild` and `edge_cache_resize` roles refuse, at their start, a run whose `group_vars` or `host_vars`
give a consent or a declaration. `cluster_baseline`, `replication_failover` and three playbooks do the same at their
start, before they read the cluster or write anything:

```text
edge01: the inventory sets edge_rebuild_ignore_drift, which this role reads only from the run that needs it: a consent or a declaration in group_vars or host_vars would carry over to every later run. Remove each from the inventory. If this run needs one, give it with -e on a run limited to this edge (-l edge01): -e edge_rebuild_ignore_drift=true.
```

The message says `cluster` in place of `edge` when `cluster_baseline`, `replication_failover` or `capture.yml` refuses, and `this playbook` in place of `this role` when a playbook refuses. `clone_edge.yml` names its one target with `-e`, so its message gives the `-e` without a limit.

[A consent](../explanation/refusals-and-guards.md#a-consent) says why. The message names each one it found, with the
`-e` that gives it, except a release in the predestroy phase of a rebuild, which it says only to remove: remove each
from the inventory, and pass it with `-e` on the run that needs it. A list shows comma-joined, as
`-e edge_rebuild_acknowledge=local_data,kmip`, and `qumulo_replication_release` and
`replication_failover_allow_newer_writes` in their JSON form, as in [A held record](#a-held-record). The restore
playbook takes no release, so its message says only to remove one.
[Run-level variables](../reference/variables.md#run-level-variables) says which role checks which, and lists the values
that lift nothing and so pass.

The refusal does not depend on what the run gives. An inventory value is refused even when `-e` gives the same name,
with the same value or another: the run would read the `-e`, but the inventory's value would still be there for every
later run. `-e` alone passes.

The second pass, `playbooks/edge_license_complete.yml`, runs the baseline's check first in each edge's license play. The
refusal fails that edge, and the report play names it. On the `edge_cache_resize` playbook the refusal fails that edge
and the playbook goes on to the next ([the Rebuilds table](../reference/troubleshooting.md#rebuilds)). `portal_pair` and
`replication_pair` do not refuse: they set `portal_pair_allow_data_loss` and `replication_pair_release` in their vars,
so an inventory value has no effect and the decommission or the release is refused as if it were unset. Give
`portal_pair_allow_data_loss` as a role parameter, in the include's `vars` or with `-e`, and `replication_pair_release`
as a role parameter or in the include's `vars`. A rebuild refuses `portal_pair_allow_data_loss` given with `-e` or in the
inventory; [the Rebuilds table](../reference/troubleshooting.md#rebuilds) has the message.
[Refusals and guards](../explanation/refusals-and-guards.md#a-consent) says why a consent goes to one run.

### Replace a non-empty replication target

Authorizing a relationship into a directory that already holds entries replaces them with the source's content.
Set `allow_non_empty_target: true` on the relationship's entry in `qumulo_replication_relationships` only if that is
what you want. It counts only when the target host declares that directory in its `qumulo_directories`.
[Replace the content of a target directory](replicate-a-directory.md#replace-the-content-of-a-target-directory) has
the steps.

### Delete a bridge that holds client changes

[object_portal_bridge](../../plugins/modules/object_portal_bridge.py) with `state: absent` deletes a READ_ONLY bridge
without a flag: the delete loses only the owners, permissions and other metadata that were changed on the cluster, and
the data stays in the bucket.
A READ_WRITE_EXPORT bridge's delete is refused until the task sets `allow_data_loss: true`, before any write and in
check mode too:

```text
deleting the READ_WRITE_EXPORT bridge at <path> loses every change clients made on it that is not written back to the bucket, which without export to the bucket is every change; set allow_data_loss=true to delete it
```

Export to the bucket is not released, so no change a client made through the bridge reaches the bucket, and the delete
loses all of them.
To keep them, leave the bridge in place: a task with `state: present` and the bridge's own options changes nothing.
Set the flag on the one task that deletes the bridge, and remove it afterwards.
[Serve a bucket's objects through a bridge](bridges.md) shows the delete.

### Delete a Frozen bridge that holds files or a running job

[frozen_bridge](../../plugins/modules/frozen_bridge.py) with `state: absent` deletes only an empty bridge with no running
job and no running Frozen delete.
A bridge that holds anything is refused before any write, in check mode too, and the message names the first hold the
module finds, in this order:

| The message starts | What holds the bridge |
|---|---|
| `Frozen delete <id> is in progress on <path>` | A Frozen delete is running. |
| `Freeze job <id> is in progress on <path>` or `Thaw job <id> is in progress on <path>` | A freeze or thaw job is running. |
| `the Frozen bridge at <path> still holds files or folders` | The bridge holds files or folders. |

A fourth message is Qumulo Core's own, followed by `. Run the task again later; allow_data_loss=true deletes the
bridge now, ...`. Qumulo Core gives it when nothing is left on the bridge but the cluster is still deleting the data of
files deleted from it, which usually takes up to a few hours.

To delete the bridge without loss:

1. For a running Frozen delete or job, read it with [bridge_info](../../plugins/modules/bridge_info.py) and
   `gather_subset: [frozen_deletes]` or `[frozen_jobs]`, and wait until it ends.
   Instead of waiting for a freeze or thaw, cancel it with [frozen_job](../../plugins/modules/frozen_job.py) and
   `state: canceled`, and wait until it stops.
2. For files or folders, delete them with [frozen_delete](../../plugins/modules/frozen_delete.py), which needs its own
   consent ([Start a Frozen delete](#start-a-frozen-delete)), and wait until the delete finishes.
3. Run the bridge's delete again, and again for as long as it is refused while the cluster removes the deleted files'
   data.
   Each refusal in the meantime says to run the task again.

On AWS the removal leaves each archived object in the bucket as a noncurrent version, billed at its archive class until a
lifecycle rule on the bucket or the account's owner removes it.

`allow_data_loss: true` on the bridge's task deletes the bridge now, whatever it holds. Each of the three messages above
offers it, and names what it loses.
It cannot be undone. In brief:

- it loses every file not yet frozen, with its data, since a Frozen bridge keeps that data only on the cluster;
- it loses the owners, permissions and other attributes of every frozen file, which the bucket does not keep;
- it leaves the frozen files' objects in the bucket, still billed at their archive class, and no new Frozen bridge can
  take them back, since a Frozen create refuses a bucket that holds objects;
- it ends a running freeze, thaw or Frozen delete; a freeze can leave the objects it wrote in the bucket, and a restore
  AWS had already accepted can still be billed.

[Archive files with a Frozen bridge](frozen-bridges.md) lists the losses in full.
In check mode, the task with the flag does not delete, and notes what the bridge holds.

### Start a Frozen delete

[frozen_delete](../../plugins/modules/frozen_delete.py) with `state: started` needs `allow_data_loss: true` on every
start, and refuses without it before anything is sent:

```text
frozen_delete removes the files and folders at paths and everything under them, whether their data is online or archived, without checking file permissions, and the delete cannot be undone; set allow_data_loss=true to start it
```

The flag stands for what the message says: the delete removes everything at and under each path, archived files included,
whatever the files' permissions, and a cancel does not bring back what it already removed.
`state: canceled` and `state: absent`, which remove no file, need no flag.
A path cannot be the bridge's own path: the refusal says to give its top-level files and folders in `paths`, up to 256,
or to delete the bridge with its files by the bridge's forced delete, whose losses the section above lists.

## A declaration

Some runs go ahead only when you declare what you mean.

- Rebuilding an edge replaces a cluster, so the replay refuses until the run carries `-e qumulo_rebuild=true`. The
  message lists whatever else the replay needs. Give the declaration for that run only, and follow
  [Rebuild an unprotected edge](edge-rebuild.md).
- The baseline refuses to manage an area that Terraform owns: one that `qumulo_terraform_owned_areas` lists, or, with
  no such list, on a provider-formed cluster of kind `cnq` or unset, the floating addresses. Remove the variables or
  keys the message names, or remove the area from the list when there is one. For `audit`, `dns.fqdn` or
  `network.floating_ips`, the message also offers `qumulo_take_over_from_terraform: true`, which hands the baseline
  the audit destinations, `dns.fqdn` and the floating addresses together. With no list and no `qumulo_cluster_kind`,
  it also offers the kind: an edge or bare-metal cluster declares it, which leaves the floating addresses to the
  baseline.
  [Who owns which area](../explanation/terraform-ownership.md) explains the choice.
- A `floating_ip_ranges` in `qumulo_network` that Terraform owns has its own message, which names where each range is
  declared and the owner. Remove the ranges, or `network.floating_ips` from the list when one is given, or set
  `qumulo_take_over_from_terraform: true` as above, or, with no list and no kind, declare an on-premises cluster's
  kind. A list that leaves `network.floating_ips` out gives the floating addresses to the baseline, so the message
  does not arise.
- A provider-formed `cnq` host whose list leaves out `network.floating_ips` is refused, as the Terraform inventory
  plugin refuses the same output. Add the area to the list, or set `qumulo_managed_by: none` when the provider did not form the cluster.
- A bridge's configuration is fixed when it is created, so [object_portal_bridge](../../plugins/modules/object_portal_bridge.py)
  and [frozen_bridge](../../plugins/modules/frozen_bridge.py) refuse a task whose options differ from the bridge's.
  See [A bridge's fixed configuration](#a-bridges-fixed-configuration).

The messages are in
[Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree).

### A bridge's fixed configuration

Every field of a bridge is fixed when the bridge is created, and no route changes one.
[object_portal_bridge](../../plugins/modules/object_portal_bridge.py) and
[frozen_bridge](../../plugins/modules/frozen_bridge.py) read the bridge at `mount_path` first, and a task that gives
another value for a field fails before any write, in check mode too.
The message names each field that differs, in the option order, with the bridge's value and the task's:

```text
the bridge at <path> was created with key_prefix 'results/', and the task gives 'archive/'; metadata_import 'OFF', and the task gives 'AUTO'; a bridge's configuration is fixed when it is created, and this module never deletes and recreates one: ...
```

The text after the last field says which way out the module has, as below.
A value the bridge holds none of reads `(none)`.
A key the task leaves unset stands for the field's absence, so leaving out a key prefix, a key vault or a queue that the
bridge has is a changed field too.
Read the bridge with [bridge_info](../../plugins/modules/bridge_info.py), and either declare what it holds or take
the way out for the configuration you want.

When `bucket_uri` names the bucket the bridge has, in another spelling, such as a path-style AWS URI, the message adds
`give bucket_uri as the cluster spells it, '<stored>'` before the last clause.
Give the URI as the message quotes it; nothing else needs to change.

The module never deletes a bridge and creates it again, since the delete can lose data.
To change the configuration:

- For `object_portal_bridge`, delete the bridge with `state: absent` (and `allow_data_loss: true` for a
  READ_WRITE_EXPORT bridge, which [Delete a bridge that holds client changes](#delete-a-bridge-that-holds-client-changes)
  explains), then create it again with the options you want.
- For `frozen_bridge`, create the changed Frozen bridge over a new empty bucket, since Qumulo Core refuses a Frozen
  create over a bucket that holds objects or that another bridge uses.
  Remove the old bridge with a Frozen delete of its files and then the empty delete, or with the forced delete and its
  losses, as [Delete a Frozen bridge that holds files or a running job](#delete-a-frozen-bridge-that-holds-files-or-a-running-job)
  shows.
  A forced delete leaves the frozen files' objects in the old bucket, so the old bucket cannot take the changed bridge.

## A portal that cannot take its type yet

A `portal_hub` task or the `portal_pair` role names a type that the portal cannot take at this moment.
The `portal_hub` task has written nothing when it fails, except when the refusal of a pending change (6) or of a finished pause (7) comes from the wait after one of its own writes, such as its change of type, where the result has `changed: true`. In the role, the version refusal comes before any write, but the "still PAUSING" and DISCONNECTED messages come from the hub step, after the spoke step may have proposed roots or changed `hub_hosts`. The pending refusal can also come from a decommission's wait for a PAUSING or SUSPENDING portal, where nothing has been written before it. Earlier baseline steps may have written too.

1. A message that says `type paused requires Qumulo Core 7.11.0 or later; <host> runs <version>` comes from `portal_hub`,
   and `portal_pair_type is paused, which needs Qumulo Core 7.11.0 or later on the hub, and the hub runs <version>: ...
   declare read_write or read_only` from the role, the baseline's step 16, and the `edge_rebuild` role, which makes
   the same check before its predestroy phase drains anything and before its replay forms the edge.
   Both mean the hub runs a release below 7.11.0, which takes neither `paused` nor `suspended`.
   Upgrade the hub and the spoke to 7.11.0 or later, or declare `read_write` or `read_only`.
2. A message that says the portal is `QUIESCING`, `PAUSING` or `SUSPENDING`, on its way to a type, and that its type can change only
   once it is ACCEPTED, comes from a `portal_hub` task that names another type with `wait: false`.
   Run the task with `wait: true`, the default, which waits until the portal is ACCEPTED and then sends the change, or
   run it again once the portal is ACCEPTED.
3. A message that says the portal is `still PAUSING after <N>s` (or `still QUIESCING`, `still SUSPENDING`) means the task waited `wait_timeout` seconds for the
   change to end; when its last poll read nothing, the message says `is not answering (...) after <N>s; its type changes once it is ACCEPTED`, or `is not ready (...)` in place of `is not answering (...)`, instead.
   Read the portal on the hub with `portal_info`, find why it does not settle, and run again; raise `wait_timeout` if
   the drain is only slow.
4. A message that says the portal `is gone; the spoke deleted it while its type was changing` means the
   spoke's portal was deleted during the wait.
   Nothing was written.
   The next run of the edge's baseline, or of the role, proposes the portal again.
5. A message that says the portal `is still DISCONNECTED after <N>s, so the hub cannot reach the spoke` (`is
   DISCONNECTED` in a check run or with `wait: false`) comes from a `portal_hub` task, the role or the baseline's step 16
   that names `paused` or `suspended` for an accepted portal of another type that the hub reads DISCONNECTED.
   With the link down, Qumulo Core 7.11.0 takes the pause or the suspension, but the hub's record stays PAUSING or SUSPENDING and DISCONNECTED and drains nothing until the spoke is back.
   Restore the link and run again once both sides read the portal ACTIVE.
   If the edge is gone for good, delete the portal instead, with `portal_hub` `state: absent` and `allow_data_loss: true`, or the `edge_rebuild` role.
   A change back to `read_write` or `read_only` on a settled portal is not refused.
   When `wait_timeout` (`portal_pair_wait_timeout` in the role) runs out within the grace that the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) describes, the wait ends with a timeout instead, which says `wait_timeout ran out within the 60s grace`.
   The task, or the role's hub step, wrote nothing; run again with a `wait_timeout` well above 60, such as the default 600.
6. A message that says the portal `is PAUSING and still DISCONNECTED after <N>s` (`SUSPENDING` and `the suspension` for a suspension; `is PAUSING and DISCONNECTED` in a check run or with `wait: false`), and that the pause it took is pending, means an earlier change, or another client's that the task read while it waited, left the portal PAUSING or SUSPENDING with the link down, and a task that waits would have waited `wait_timeout` for it. In a check run or with `wait: false` it can also mean a pause or a suspension only seconds old, or about to settle.
   A task with `state: present` that names a type, or names none and waits outside check mode, gets it, from `portal_hub`, the role or the baseline's step 16, and so does a task whose link drops while it waits for the portal, once the grace has run.
   The change completes once the link is back.
   Restore the link and run again once the change has completed, or delete the portal if the edge is gone for good.
   When `wait_timeout` (`portal_pair_wait_timeout` in the role) runs out within the grace, a task that finds the change under way before any write fails with a timeout instead, which says `wait_timeout ran out within the 60s grace`, with nothing written; run again with a `wait_timeout` well above 60, such as the default 600.
   Outside check mode, the role's decommission of such a portal gets the same message after the grace, or a timeout in its place if `portal_pair_wait_timeout` runs out first, unless the run gives `portal_pair_allow_data_loss`, which deletes the portal without a drain and loses the spoke writes the hub has not received.
7. A message that says the portal `is ACCEPTED, paused and still DISCONNECTED after <N>s, so the hub cannot reach the spoke` (`ACCEPTED, paused and INACTIVE, and not ACTIVE since it read DISCONNECTED <N>s ago` when the last read is not DISCONNECTED, such as INACTIVE), and that the pause has drained the spoke into the hub, comes from a task that waits for a paused portal to read ACTIVE after a pause that finished during the task, from `portal_hub`, the role or the baseline's step 16; the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) says which pauses those are.
   The pause finished, and the spoke was lost afterwards: the hub still reads the portal DISCONNECTED when the grace ends.
   Restore the link and run again once both sides read the portal ACTIVE.
   If the spoke is gone for good, delete the portal, with `portal_hub` `state: absent` and `allow_data_loss: true`, or the `edge_rebuild` role; a forced delete of a paused portal loses no spoke writes.
   The failure has `drained: true`.
   The role does not fail on that: it takes the portal as paused and goes on to the deletes, as the [portal_pair](../../roles/portal_pair/) role says.
   A pause that finished before the module's first read gets the same grace when the wait starts within 120 seconds of the time the role notes just before its read of the hub's portal, which the role passes as `pause_seen_at`.
   A wait that starts later gets no grace and runs to `portal_pair_wait_timeout`, and `portal_hub`'s failure ends with `; pause_seen_at <time> is <age>s old, older than the 120s the module trusts, ...`, as the `pause_seen_at` option of [portal_hub](../../plugins/modules/portal_hub.py) says.
   The [portal_pair](../../roles/portal_pair/) role says when the wait starts later.
   The role takes that failure the same way and goes on to the deletes; its note of the drained wait says why no grace was given, as the [portal_pair](../../roles/portal_pair/) role says.

The messages are in [Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree).

## A key the variable does not take

The baseline, `portal_pair` and `replication_pair` check each variable's keys and values against their argument
specification before their first task, `cluster_upgrade` checks its two variables against the baseline's in its first
tasks, and the baseline checks a tenant's `smb_settings` and
`nfs_settings` keys at step 2. The baseline's checks stop the run before it writes. Each entry point makes these
checks at its start, before it writes, for the variables of other hosts it hands to a role as well; the
[troubleshooting row](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) says which and where.
The rebuild runs the baseline's check before it drains the edge. A `qumulo_upgrade_images` entry that is a mapping is
checked by the upgrade plan instead, which refuses a key other than `version`, `image`, `kind` and `build`
before any write.

1. Find the key in the message. The first kind starts `Validation of arguments failed:` and gives the dotted path to the
   key, then the keys taken where the key sits; for a value it cannot convert to the option's type or outside a key's choices, it names the
   option and the variable it sits in, such as `argument 'rest_api_enabled' is of type str found in 'qumulo_tenants'`.
   The second names the tenant and says `sets smb_settings.<key>`. For `qumulo_upgrade_images` the message names the
   entry and says `sets <key>, which a mapping does not take`, with `(did you mean <key>?)` after a key close to one it
   takes.
2. Search the inventory for the key. A message about a list does not say which entry holds it.
3. Correct the key, to one the message lists or suggests, or remove it; correct a value to the option's type or one of
   its choices. A connection option such as `request_timeout` is not a key of an entry, since the connection
   comes from the host's `qumulo_*` variables.
4. Run the playbook again.

No flag lifts this refusal. The messages are in
[Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree), and for a tenant's settings in
[The inventory's tenants](../reference/troubleshooting.md#the-inventorys-tenants).

## A held record

When another object already holds what you asked for, the collection names the holder and stops.
The usual case is a replication relationship: authorizing into a directory that another relationship holds is refused
with that relationship's id, and every unmet row is in the result's `unmet`.

1. Read the holder and the row the refusal names. A release lifts only the rows it names.
2. Copy the release the refusal prints. Its form is `<target host>:<target path>@<record id>:<rows>`, bound to the
   record's id. It lifts the refusal only while that record exists.
3. Give it for one run with `-e`, never in the inventory. To the baseline it is a list. Run it on the source host, the
   one whose `qumulo_replication_relationships` declares the relationship:

   ```sh
   ansible-playbook qumulo.cluster.baseline -i inventory -l edge01 \
     -e '{"qumulo_replication_release": ["hub01:/replicas/edge01-projects@4f0e...:O2"]}'
   ```

   A playbook of your own passes it to the `release` option of `qumulo.cluster.replication_target`.

   Give it as the JSON list. A string, as `-e qumulo_replication_release=<entry>` gives it, fails the baseline's check of the
   release's form, before its guard and before any write, with `qumulo_replication_release must be a list of release entries`. An empty one is no
   release.

An entry for a target host this run reaches must name one of the run's relationships, or the run fails.
Some rows no release lifts, such as a live relationship at a path that contains the target path or lies inside it:
remove that relationship first, or change the paths.
A relationship from a rebuilt source is held rather than refused, and the message names the restore; see
[Restore a rebuilt edge's data from its replica](restore-replica.md).
The overwrite rows and what a release is are in [Replication](../explanation/replication.md); the message is in
[Troubleshooting](../reference/troubleshooting.md#refusals-that-wait-for-a-release).

## A hand-off

Some steps need something only a person can supply, such as a license document Qumulo issues to the cluster.
The collection then says what to get, where to put it and what to run next, and goes on without it, or stops that host
and goes on with the others.

Do what the message says, then run the playbook it names.

- A license document: [License an edge](licensing.md).
- An edge's cache on the `blocked_license` or `rebuild` route: [Size and resize an edge's cache](edge-sizing.md).
- The report of a rebuild lists what is left to do by hand under `hand_offs`; see
  [Rebuild an unprotected edge](edge-rebuild.md).

The messages are in [Troubleshooting](../reference/troubleshooting.md#hand-offs).

## A run that stopped in the middle

A write whose connection drops after the request was sent may or may not have reached the cluster. When the task fails
with `maybe_applied: true` in its result:

1. Read the task's result. If the cluster could not be read back, check the object on the cluster.
2. Run the task again. It reads first, and writes only what still differs.

A task that reads the change back and finds it took effect succeeds, and most modules note `write reconciled after a
lost connection`; some name the write, and some, such as `ad_domain` and `license`, add no note.
For a registration with a join key, a single-use key is spent: follow the message's last clause.
[State management](../explanation/state-management.md#maybe-applied) says why the collection
never resends such a write, and
[Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) lists the messages.

## Verify

Run the playbook that refused again with `--check` (and `--diff` where the playbook shows one). The refusal is gone when
that task predicts a change or reports none, instead of failing. The example is for the baseline:

```sh
ansible-playbook qumulo.cluster.baseline -i inventory -l edge01 --check --diff
```

A flag you gave with `-e` is not in the next run unless you pass it again.

## See also

- [Troubleshooting](../reference/troubleshooting.md): every message, with what to do.
- [Gaps](../reference/gaps.md): the operations the REST API does not let the collection make idempotent.
- [Refusals and guards](../explanation/refusals-and-guards.md): why a module refuses.
- [Rotate the admin password](rotate-admin-password.md), [Size and resize an edge's cache](edge-sizing.md) and
  [Replicate a directory to another cluster](replicate-a-directory.md): the pages the consent sections point to.
