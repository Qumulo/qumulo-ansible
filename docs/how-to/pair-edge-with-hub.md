<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Pair an edge with its hub through a portal

Declare a portal from an edge to its hub in the inventory, apply it in the right order, check that both clusters show it,
and remove it.
When you finish, the edge links the hub directories you named as roots, and both sides report the portal ACCEPTED and
ACTIVE.
A portal is what lets an edge cache a hub's data ([the model](../explanation/edges-and-portals.md)).

## Before you start

- Put the edge and the hub in the inventory, each with `qumulo_api_host` and `qumulo_cluster_uuid`, and bring both to a
  state where the baseline runs against them:
  [Set up an inventory for your clusters](set-up-inventory.md), or the walk-through in
  [Your first fleet](../tutorials/first-fleet.md).
- Check that both clusters run the same Qumulo Core version.
  The `portal_pair` role refuses to pair clusters on different versions.
- Choose the root pairs.
  Each `hub_root` is a directory on the hub. Step 3 creates it if it doesn't exist yet.
  Each `spoke_root` is a path that does not exist on the edge, inside a parent that does.
  The portal creates it.
- Put the hub in the `qumulo_hubs` group and the edge in `qumulo_edges`.
  Steps 3 and 4 select them by group, and an edge rebuild finds the hub in `qumulo_hubs`.
  The Terraform inventory plugin never puts a host in `qumulo_hubs`:
  [Put a host in `qumulo_hubs`](terraform.md#put-a-host-in-qumulo_hubs).
- Have no quota, snapshot policy or S3 bucket declared under a spoke root.
  The cluster refuses quotas and snapshot policies there ([G-SPOKE-PATHS](../reference/gaps.md)), and the baseline
  refuses a bucket there, which would serve the hub's data.
  The baseline fails before it writes anything when it finds one.
  Declare them on local directories on the edge, or on the hub.

## Choose the addresses

Each side of a portal reaches the other at IP addresses that you declare.
The collection does not read them from the cluster's network status, and it does not translate them.

| Cluster | Address to declare |
|---|---|
| Has floating IPs | The floating IPs, which the collection recommends. |
| Bare metal or edge without floating IPs | Its node IPs. |
| Multi-AZ CNQ cluster in AWS | Its network load balancer's IPs
([why](../explanation/edges-and-portals.md#addresses-behind-a-load-balancer);
[the task](terraform.md#publish-a-multi-az-cluster-in-aws)). |

- Give them as `qumulo_portal_hosts`, a list of items with an `address` and an optional `port` (3713 by default).
- Never use `qumulo_api_host` for this, since it may be a name.
  A portal takes IP addresses only.
- Behind NAT, making the addresses reachable from the other side is your job.
  The collection does nothing about NAT.
- If you use the `qumulo.cluster.terraform` inventory plugin, it sets `qumulo_portal_hosts` from the output's
  `portal_hosts`, or from the addresses its `load_balancer_name` resolves to, and a `host_vars` value outranks it.
  [The Terraform inventory plugin](../reference/terraform-inventory.md) lists the output's format, and
  [Use a Terraform root's output as the inventory](terraform.md) shows the task.

[Why these addresses](../explanation/edges-and-portals.md#which-address-to-choose).

## Declare and apply the portal

1. Give the hub its addresses in `host_vars/hub01.yml`.
   List the addresses that every edge pairing with it can reach it at:

   ```yaml
   # host_vars/hub01.yml
   qumulo_portal_hosts:
     - address: 10.0.0.10
     - address: 10.0.0.11
     - address: 10.0.0.12
   ```

2. Declare the portal and the edge's own address in `host_vars/edge01.yml`:

   ```yaml
   # host_vars/edge01.yml
   qumulo_portal:
     hub: hub01
     type: read_write
     roots:
       - spoke_root: /projects
         hub_root: /projects
   qumulo_portal_hosts:
     - address: 10.20.0.5
   ```

   - `hub` names an inventory host, and that host needs a `qumulo_cluster_uuid`.
   - `type` is `read_write` (the default), `read_only`, `paused` or `suspended`, and the role sets it on every run.
     [Pause or suspend a portal](#pause-or-suspend-a-portal) shows the last two.
   - Each item of `roots` pairs one `spoke_root` on the edge with one `hub_root` on the hub.

3. Bring the hub to its baseline first, so that every `hub_root` exists on it before the edge pairs.
   Check, then apply:

   ```sh
   ansible-playbook qumulo.cluster.baseline -i inventory -l qumulo_hubs --check --diff
   ansible-playbook qumulo.cluster.baseline -i inventory -l qumulo_hubs
   ```

   Declare each `hub_root` in the hub's `qumulo_directories`, so that this run creates it.
   Don't pair an edge in the same run that creates its `hub_root`
   ([why the hub goes first](../explanation/edges-and-portals.md#why-the-hub-goes-first)).

4. Check and apply the edge:

   ```sh
   ansible-playbook qumulo.cluster.baseline -i inventory -l qumulo_edges --check --diff
   ansible-playbook qumulo.cluster.baseline -i inventory -l qumulo_edges
   ```

   Step 16 runs the [portal_pair](../../roles/portal_pair/) role from the edge.
   It checks that both clusters run the same Qumulo Core version, proposes the portal and its roots on the edge with
   `portal_spoke`, accepts it and authorizes the roots on the hub with `portal_hub`, which also sets the declared
   `type`, and waits until the edge shows the portal ACCEPTED with that type and ACTIVE (INACTIVE for `suspended`) with
   its roots authorized.
   If the edge does not show it within `portal_pair_wait_timeout`, the run fails saying what the edge last showed, and
   to raise `portal_pair_wait_timeout` only when that last read answered and the portal is still settling.
   If the last read failed and the wait polled past it, the run says instead that the portals could not be read within
   `portal_pair_wait_timeout`, and quotes the failure.
   [Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) lists the messages.
   The check run predicts each side's change and waits for nothing.
   Accepting the portal makes both clusters unavailable briefly, and the run waits until they serve requests again.

   To pair one edge, give `-l hub01` and `-l edge01` instead.

If the edge's `qumulo_portal.hub` names no inventory host, or a host without a `qumulo_cluster_uuid`, or either side
lacks `qumulo_portal_hosts`, the run fails before anything changes with this message:

```text
edge01: qumulo_portal.hub must name an inventory host with qumulo_cluster_uuid, and both the spoke and the hub need
qumulo_portal_hosts, the IP addresses the other side reaches them at
```

[Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) lists the other messages.

## Verify

Run the edge's baseline again with `--check --diff`.
It reports no change when the inventory and both clusters agree.

To read each cluster's own record, run [portal_info](../../plugins/modules/portal_info.py) on both:

```yaml
# read_portals.yml
- name: Read the portals on both sides
  hosts: hub01,edge01
  gather_facts: false
  module_defaults:
    group/qumulo.cluster.qumulo:
      api_host: "{{ qumulo_api_host }}"
      api_port: "{{ qumulo_api_port | default(8000) }}"
      api_username: "{{ qumulo_api_username | default('admin') }}"
      api_password: "{{ qumulo_api_password | default('') }}"
      api_token: "{{ qumulo_api_token | default('') }}"
      validate_certs: "{{ qumulo_validate_certs | default(true) }}"
      ca_path: "{{ omit if qumulo_ca_path | default(none) is none else qumulo_ca_path }}"
      expected_cluster_uuid: "{{ qumulo_cluster_uuid | default('') }}"
  tasks:
    - name: Read this cluster's spoke and hub portals
      qumulo.cluster.portal_info:
        gather_subset: [spokes, hubs]
      register: portals

    - name: Show them
      ansible.builtin.debug:
        var: portals.portals
```

Run it with `ansible-playbook -i inventory read_portals.yml`.
The edge lists the portal under `spokes`, and the hub lists it under `hubs`.
Both entries show `state: ACCEPTED` and `status: ACTIVE` (`INACTIVE` for a `suspended` portal), with every root `authorized: true`.

## Variants

### Pair a read-only portal

Set `type: read_only` in the edge's `qumulo_portal`.
The edge then reads the hub's data and writes none through the portal.
A later change of `type` is applied on the hub, and changing `read_write` to `read_only` drains the edge first.
The change makes both clusters unavailable briefly.
On a hub that runs Qumulo Core below 7.10.3, such as 7.10.0.3, that change fails at the baseline's portal step, before the hub's task writes.
The failure is the `portal_hub` message `a change of type to read_only requires Qumulo Core 7.10.3 or later; <host> runs <version>`.

### Pause or suspend a portal

[Paused and suspended portals](../explanation/edges-and-portals.md#paused-and-suspended-portals) says what each type
does.
Both need Qumulo Core 7.11.0 or later on the hub.
Below it, the baseline run fails at step 16 before the `portal_pair` role writes, before the edge proposes a portal:
`portal_pair_type is paused, which needs Qumulo Core 7.11.0 or later on the hub, and the hub runs <version>: Qumulo Core 7.10.3 refuses both paused and suspended portals; declare read_write or read_only`.

1. Set `type: paused` or `type: suspended` in the edge's `qumulo_portal`.
   [Paused and suspended portals](../explanation/edges-and-portals.md#paused-and-suspended-portals) says which to
   choose for which maintenance.
   Set it before the edge or the link goes down: step 16 (`portal_hub`) refuses to pause or suspend a portal the hub reads DISCONNECTED.

2. Check and apply the edge:

   ```sh
   ansible-playbook qumulo.cluster.baseline -i inventory -l qumulo_edges --check --diff
   ansible-playbook qumulo.cluster.baseline -i inventory -l qumulo_edges
   ```

   The change makes both clusters unavailable briefly.
   The change drains the edge into the hub first, as a change to `read_only` does, and the run waits until the portal
   is ACCEPTED and ACTIVE as `paused`, or ACCEPTED and INACTIVE as `suspended`.
   For a paused portal that includes the few seconds that each side reads it INACTIVE or DISCONNECTED as the pause
   settles.
   If the edge is lost once the pause has finished, the run fails after the grace that the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) describes, unless `portal_pair_wait_timeout` runs out first, with `is ACCEPTED, paused and still DISCONNECTED after <N>s`; [Respond to a refusal](respond-to-a-refusal.md#a-portal-that-cannot-take-its-type-yet) says what to do.

3. To resume, set `type` back to `read_write` or `read_only` and run step 2 again.
   The change takes effect at once.
   A change back is not refused when the hub reads a settled portal DISCONNECTED, but with the link down the run waits for the portal to read ACTIVE and fails at `portal_pair_wait_timeout` until the link is back.
   A portal that still reads PAUSING or SUSPENDING and DISCONNECTED is refused as the next paragraphs say, whatever type the run names.

If the hub reads the accepted portal DISCONNECTED, because the hub cannot reach the edge, as when the link between them is down, step 16 fails before it sends the change, after it has waited the grace for the status to clear:
`the hub portal for spoke <uuid> is still DISCONNECTED after <N>s, so the hub cannot reach the spoke: the hub takes a pause then, but the portal stays PAUSING and drains nothing until the spoke is back; restore the link and run again once both sides read the portal ACTIVE; if the spoke is gone for good, delete the portal instead (state=absent with allow_data_loss=true, or the edge_rebuild role)`.
A `--check` run fails at once with `is DISCONNECTED` in place of `is still DISCONNECTED after <N>s`.
For a suspension the message says `a suspension` and `SUSPENDING`.
A `portal_pair_wait_timeout` that runs out within the grace ends the wait with a timeout in place of this refusal, as the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) says.
With the link down, Qumulo Core 7.11.0 takes the pause or the suspension, but the hub's record stays PAUSING or SUSPENDING and DISCONNECTED and drains nothing until the spoke is back.
Restore the link and run step 2 again once both sides read the portal ACTIVE.
If the edge is gone for good, remove its portal with `portal_hub` and `state: absent` and `allow_data_loss: true` ([how](#remove-only-the-hubs-record-of-an-edge-that-no-longer-exists)), or rebuild the edge with the `edge_rebuild` role.

A portal that already reads PAUSING or SUSPENDING and DISCONNECTED, because another tool or the UI sent the change while the link was down, or the link went down while it was under way, fails the same way instead of waiting for `portal_pair_wait_timeout`, after the same grace, or with a timeout in its place if `portal_pair_wait_timeout` runs out first, or at once in a `--check` run:
`the hub portal for spoke <uuid> is PAUSING and still DISCONNECTED after <N>s, so the hub cannot reach the spoke: the pause it took is pending, drains nothing until the spoke is back, and completes once the link returns; restore the link and run again once the change has completed; if the spoke is gone for good, delete the portal instead (state=absent with allow_data_loss=true, or the edge_rebuild role)`.
It says `SUSPENDING` and `the suspension` for a suspension.
Outside a `--check` run, the decommission of such a portal waits for it through the same module and fails the same way after the grace, or with a timeout in its place if `portal_pair_wait_timeout` runs out first, unless the run gives `portal_pair_allow_data_loss`, which skips the wait and deletes the portal without a drain, losing the edge's writes the hub has not received; no pair tried a forced delete of a record still PAUSING or SUSPENDING, so the delete may leave the hub's record ([below](#the-portal-is-paused-or-suspended)).

While the portal is paused or suspended, the spoke refuses every read and write at or under its roots, and the create or any change of an SMB share or an NFS export there.
The baseline therefore skips, in steps 17 to 19, each `qumulo_directories` and `qumulo_file_acls` entry whose path is a spoke root or lies under one, and each share and export whose `fs_path` is in one.
For a share or an export that declares no `fs_path`, or `fs_path: null`, it uses the `fs_path` the cluster gives it.
One warning names each skipped entry:

```text
<host>: not applied while the portal is paused, since the spoke refuses them under its roots (G-PAUSED-SPOKE-ROOTS): qumulo_directories /p, qumulo_smb_shares s (tenant t), .... Set qumulo_portal.type back to read_write or read_only and run ansible-playbook qumulo.cluster.baseline -i <inventory> -l <host>, which applies them; a portal resumed with qumulo.cluster.portal_hub or the UI needs that baseline run too
```

A share or an export is named with the tenant it is declared under, or the tenants a flat entry names, as `(tenant X)` for one and `(tenants X, Y)` for several, with `tenants: all` expanded to the names, and with none when the entry names no tenant.
Every run until the type is set back skips the same entries, so the run passes with the warning.
A `--check` run does too while the spoke reads the portal paused, suspended, PAUSING or SUSPENDING, even when the inventory already says `read_write`.
Entries outside the roots are applied, a share or an export moved out of a root is applied, and the removal of a share or an export (`state: absent`) is not skipped, since the cluster deletes those.
A directory declared `state: absent` under a root is skipped like any other directory entry.
The run that sets the type back applies every skipped entry.
A portal resumed with `portal_hub` or in the UI needs that baseline run too, since nothing else applies them.
The baseline sets the line as `cluster_baseline_paused_hand_offs`, `[]` when it skips nothing, and the rebuild's report hands it off.

An edge with no accepted portal that declares `paused` or `suspended` is paired first: the edge proposes the portal
`read_write`, since a spoke cannot propose either type, and the hub accepts it and sets the declared type in the same run.

The role applies `type` on every run, like any other declared value.
A portal that someone paused by hand while the inventory says `read_write` is returned to `read_write` by the next run,
and the check run shows that change first
([why](../explanation/state-management.md#a-declared-portal-type-is-applied-on-every-run)).
To keep a portal paused, declare it paused.

Removing a paused or suspended portal needs no drain of its own and no `portal_pair_allow_data_loss`;
[Remove a portal](#remove-a-portal) has the steps.

### Pair clusters that are not in the inventory

The `portal_pair` role names each cluster by an inventory host, so the simplest way to pair two clusters that the baseline does not pair is to list both in the inventory, each with `qumulo_api_host`, its credentials and `qumulo_cluster_uuid`, and name them.
For a cluster outside the inventory, add it with `ansible.builtin.add_host` first, then name it.
Run the role from a playbook of your own, once per pairing, with both address lists and the roots.
The `add_host` task carries the password, so give it `no_log: true`:

```yaml
- name: Pair the edge with the hub
  hosts: localhost
  gather_facts: false
  tasks:
    - name: Add the edge and the hub to the play
      ansible.builtin.add_host:
        name: "{{ item.name }}"
        qumulo_api_host: "{{ item.address }}"
        qumulo_api_password: "{{ item.password }}"
        qumulo_cluster_uuid: "{{ item.uuid }}"
      loop:
        - {name: edge01, address: edge01.example.com, password: "{{ edge01_password }}", uuid: "{{ edge01_cluster_uuid }}"}
        - {name: hub01, address: hub01.example.com, password: "{{ hub01_password }}", uuid: "{{ hub01_cluster_uuid }}"}
      no_log: true

    - name: Pair the edge with the hub
      ansible.builtin.include_role:
        name: qumulo.cluster.portal_pair
      vars:
        portal_pair_spoke: edge01
        portal_pair_hub: hub01
        portal_pair_hub_hosts: [{address: 10.0.0.10}]
        portal_pair_spoke_hosts: [{address: 10.20.0.5}]
        portal_pair_roots:
          - {spoke_root: /projects, hub_root: /projects}
```

The role refuses, before any module call, a name that no inventory host has, a host with no `qumulo_cluster_uuid`, two names with the same UUID, and a host with no `qumulo_api_host`.
Give the play no `module_defaults` for `group/qumulo.cluster.qumulo` that set a connection option other than `request_timeout` and `retry_timeout`: the role's first module task refuses them, naming the host.
[The `cluster` option](../reference/variables.md#the-cluster-option) says which `qumulo_*` variables a named host supplies.

`ansible-doc -t role qumulo.cluster.portal_pair` lists every variable.

## Remove a portal

`portal_pair_state: absent` drains the portal before it deletes it.
The role sets the portal read-only on the hub, waits until both sides show it, deletes the edge's portal, and waits
until the hub's record is gone too.
If the edge does not show it read-only within `portal_pair_wait_timeout`, the run fails with nothing deleted, saying
what the edge last showed; run it again with a larger `portal_pair_wait_timeout` only when that last read answered and
the drain is still under way.
If the last read failed and the wait polled past it, the run says instead that the portals could not be read within
`portal_pair_wait_timeout`, and quotes the failure; nothing was deleted then either.
The drain hands the edge's outstanding writes to the hub first
([why](../explanation/edges-and-portals.md#removing-a-portal-drain-then-delete)).
The collection drains a portal only on a hub that runs Qumulo Core 7.10.3 or later, and the role refuses an accepted read-write portal on a hub below it before any change.
Upgrading lifts that, and so does passing `-e portal_pair_allow_data_loss=true` ([below](#the-hub-runs-a-release-the-collection-does-not-drain)).
Give `portal_pair_allow_data_loss` to the run that needs it, as a role parameter or with `-e`, never in `group_vars` or `host_vars`: the role ignores an inventory value, and the decommission refuses as if it were unset ([why](../explanation/refusals-and-guards.md#a-consent)).
A rebuild refuses `portal_pair_allow_data_loss` given with `-e` or in the inventory; its flag is `edge_rebuild_allow_data_loss` ([Rebuild an unprotected edge](edge-rebuild.md#if-the-drain-fails)).

1. Remove `qumulo_portal` from the edge's `host_vars`.
   While it stays, the next baseline run pairs the edge again.
   Leave `qumulo_portal_hosts` on the hub if another edge pairs with it.

2. Run the role with the edge as `portal_pair_spoke`, the hub as `portal_pair_hub`, and `portal_pair_state: absent`:

   ```yaml
   # remove_portal.yml
   - name: Remove the edge's portal to the hub
     hosts: localhost
     gather_facts: false
     roles:
       - role: qumulo.cluster.portal_pair
         vars:
           portal_pair_state: absent
           portal_pair_spoke: edge01
           portal_pair_hub: hub01
   ```

   Run it with `ansible-playbook -i inventory remove_portal.yml --check` first, and then the same command without
   `--check`.

3. Check that neither side holds the portal.
   Run `read_portals.yml` again: neither cluster lists a portal to the other.

### The hub sees the edge DISCONNECTED

A portal whose edge the hub sees DISCONNECTED cannot be drained.
On a hub below Qumulo Core 7.10.3 the same holds for a portal it reads DEGRADED, since Qumulo Core 7.10.0.3 has no DISCONNECTED status and reads an edge it cannot reach DEGRADED, as it reads one in trouble that it reaches; the message then names the release.
The role fails before any change, and the message says so.
If the edge is up, the status may be brief: run the role again later.
If the hub reaches the edge at a wrong address, correct the edge's `qumulo_portal_hosts`, put `qumulo_portal` back, and
run the edge's baseline.
Step 16 changes the hub's addresses for the edge in place ([portal_hub](../../plugins/modules/portal_hub.py)
documents `spoke_hosts` as "Changed in place when they differ"), though this has not been run against a DISCONNECTED
portal.
Then remove the portal again.
To delete the portal anyway, pass `-e portal_pair_allow_data_loss=true`.
That loses the edge's writes that the hub has not received, and the role deletes the portal without a drain, a read-only one included.

A PENDING portal holds no writes, and the role deletes it without a drain.
A paused or suspended portal is not refused at once for reading DISCONNECTED, except in a `--check` run; [the next section](#the-portal-is-paused-or-suspended) says how long the modules wait.

### The portal is paused or suspended

The role deletes a paused or suspended portal without a drain of its own and without `portal_pair_allow_data_loss`.
The pause or the suspension drained the edge before it settled, so no edge write is left to lose.
A portal that is still PAUSING or SUSPENDING has not finished its drain, so the role waits for it, up to `portal_pair_wait_timeout`, and then acts on what it settled as, unless the hub refuses it after the grace, when the decommission is refused as [above](#pause-or-suspend-a-portal) says. A pause that finishes during `portal_hub`'s wait, with the edge lost afterwards, so that the hub reads the portal ACCEPTED, paused and DISCONNECTED, ends the wait the same way, unless `portal_pair_wait_timeout` runs out first, and `portal_hub` returns `drained: true` with it.
The role does not fail on that: it takes the portal as paused and goes on to the deletes, as the [portal_pair](../../roles/portal_pair/) role says.
The wait for a paused portal ends once it reads ACTIVE, after the few seconds each side reads it DISCONNECTED.
Settled paused or suspended, it is deleted without a drain.
Settled as anything else, because someone changed the type back, it is drained as any read-write portal before the delete.
Any other failure of the wait fails before any delete.

Each side reads a pause or a suspension DISCONNECTED for a few seconds as it starts and as it settles.
The role does not refuse a paused or suspended portal for reading DISCONNECTED; it waits for one under way to settle, as above, unless the hub refuses it after the grace, when the decommission is refused as [above](#pause-or-suspend-a-portal) says.
`portal_spoke` and `portal_hub` then wait while a portal that reads paused or suspended also reads DISCONNECTED, for the grace that the `allow_data_loss` option of [portal_hub](../../plugins/modules/portal_hub.py) describes (`portal_pair_wait_timeout` if that is shorter), before they delete it.
The hub's record that reads DELETING after the edge's portal is deleted is waited for up to `portal_pair_wait_timeout`, not the grace.
In check mode they do not wait, so a `--check` run in those few seconds is refused at once, as `is paused and DISCONNECTED` without the wait; run it again.
If it still does after the wait, the delete is refused with a message like this, where `N` is the seconds the module waited:

```text
the spoke portal to hub <uuid> is paused and still DISCONNECTED after <N>s, so the hub may be lost; the pause drained the spoke into the hub, so a forced delete loses no spoke writes; set allow_data_loss=true to force the delete
```

(`suspension` and `suspended` read likewise, and the message from the hub reads `the hub portal for spoke <uuid>` and `the spoke may be lost`.
A settled suspended hub record reads INACTIVE, not DISCONNECTED, whether or not its spoke is up, so the hub's `suspended` message does not come from a settled suspended hub record.)
If the other side is up, run the removal again; if it is gone for good, pass `-e portal_pair_allow_data_loss=true`, which loses none of the edge's writes for such a portal.
With `portal_pair_allow_data_loss`, a portal that is still PAUSING or SUSPENDING and that the hub reads DISCONNECTED is deleted without the wait and without a drain, losing the edge's writes the hub has not received; that differs from the settled portal above, whose pause drained the edge. No pair tried a forced delete of a hub record still PAUSING or SUSPENDING, so the hub's delete may fail; the role's task for it then fails with the module's message, after the spoke portal is already deleted.

### The hub runs a release the collection does not drain

The collection drains a portal only on a hub that runs Qumulo Core 7.10.3 or later, and Qumulo Core 7.10.0.3 refuses making a portal read-only.
The role reads the hub's release and, below 7.10.3, fails before any change when it would drain an accepted read-write portal.
The message names the hub's release.
Upgrade the hub and the edge to 7.10.3 or later and remove the portal again.
Or, to delete the portal without the drain, pass `-e portal_pair_allow_data_loss=true`.
That loses the edge's writes that the hub has not received.
A portal that is PENDING, DELETING, DISCONNECTED, DEGRADED on a hub below 7.10.3, or already read-only is not refused for the release.
On Qumulo Core 7.10.0.3, which has no DISCONNECTED status, an edge that is gone reads DEGRADED and gets [the refusal for a lost edge](#the-hub-sees-the-edge-disconnected) instead.
If the edge is gone, delete only the hub's record, as [below](#remove-only-the-hubs-record-of-an-edge-that-no-longer-exists) shows.

### Remove only the hub's record of an edge that no longer exists

When an edge was rebuilt with a new UUID or destroyed, the role cannot reach it.
Delete the hub's record of the old UUID with `portal_hub`, run against the hub.
Check that the edge is gone first: below Qumulo Core 7.10.3 the collection takes DEGRADED as an edge the hub cannot reach, and Qumulo Core 7.10.0.3 reads an edge that is up and in trouble DEGRADED too.
A suspended record reads ACCEPTED, suspended and INACTIVE whether its edge is up or down, so no read of it shows that the edge is gone, and the check is yours; a rebuild's replay deletes it whatever its status.
The same task deletes it, without force.

```yaml
# delete_edge_record.yml
- name: Delete the hub's record of the old edge
  hosts: hub01
  gather_facts: false
  module_defaults:
    group/qumulo.cluster.qumulo:
      api_host: "{{ qumulo_api_host }}"
      api_port: "{{ qumulo_api_port | default(8000) }}"
      api_username: "{{ qumulo_api_username | default('admin') }}"
      api_password: "{{ qumulo_api_password | default('') }}"
      api_token: "{{ qumulo_api_token | default('') }}"
      validate_certs: "{{ qumulo_validate_certs | default(true) }}"
      ca_path: "{{ omit if qumulo_ca_path | default(none) is none else qumulo_ca_path }}"
      expected_cluster_uuid: "{{ qumulo_cluster_uuid | default('') }}"
  tasks:
    - name: Delete the hub's record of the old edge
      qumulo.cluster.portal_hub:
        # The UUID the edge had before it was rebuilt or destroyed.
        spoke_cluster_uuid: 625d63a2-9663-4b0e-9d45-ec119a5a9a49
        state: absent
        allow_data_loss: true
```

Run it with `ansible-playbook -i inventory delete_edge_record.yml`.

`allow_data_loss` forces the delete and loses edge writes the hub never received.
An [edge rebuild](edge-rebuild.md) drains the old portal and deletes this record for you.

## What next

- [Replicate a directory to another cluster](replicate-a-directory.md) copies data the portal does not carry.
- [Inventory variables](../reference/variables.md) lists `qumulo_portal` and `qumulo_portal_hosts`.
- [Rebuild an unprotected edge](edge-rebuild.md) and
  [Use a Terraform root's output as the inventory](terraform.md) cover an edge's other lifecycle tasks.
