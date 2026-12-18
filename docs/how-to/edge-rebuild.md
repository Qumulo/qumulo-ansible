<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Rebuild an unprotected edge

Replace an unprotected edge with a newly formed one that keeps its name and its inventory entry.
Rebuild when the cache has to shrink, when the edge needs a new platform, or when a larger cache needs a larger disk.
A rebuild gives the edge a new UUID and replays the inventory onto it; [why it works this way](../explanation/rebuilds.md).
To add an edge configured like one you run, while that one keeps running, [clone it](clone-edge.md) instead.
To grow the cache within the disk, [resize it](edge-sizing.md).

The `qumulo.cluster.edge_rebuild` role does the work in two phases, run by two playbooks:

| Phase | Playbook | Runs on | What it does |
|---|---|---|---|
| predestroy | `qumulo.cluster.edge_predestroy` | the old edge | Checks the inventory, drains the edge into its hub, leaves the domain and Nexus, writes the record that says the edge is safe to destroy. |
| replay | `qumulo.cluster.edge_rebuild` | the new edge | Forms the edge when it is UNCONFIGURED, replays the inventory, pairs the edge with its hub, writes the report. |

Between them you reinstall the edge.
`-e edge_rebuild_phase=all` runs both phases and your reinstall in one run ([Rebuild in one run](#rebuild-in-one-run)).

## Before you start

Every playbook below runs for one edge at a time with `-l edge01`.

- The edge's `host_vars` declare everything the edge holds, in the variables the [cluster_baseline](../../roles/cluster_baseline/) role reads.
  The rebuild replays the inventory, never the edge it destroys.
- The edge's `host_vars` also carry what a formation needs:
  - `qumulo_cluster_name`, the name the edge forms with, which is also its computer account in the domain.
  - `qumulo_cluster_uuid`, the old edge's UUID, which the hub's record and the predestroy records are keyed on.
    On the Terraform path the inventory plugin supplies it.
  - `qumulo_factory_defaults` with both `nfs_root_export` and `smb_files_share`, each `present` or `absent` (G-FACTORY); a key set to null counts as missing.
  - The `admin` password the new edge forms with, as `edge_rebuild_admin_password` or else `qumulo_api_password`.
    The replay connects as `admin` with it, because a new edge has no other user and no token.
    An exported `QUMULO_API_PASSWORD` does not count: the replay refuses a host that leaves both variables unset.
  - `qumulo_portal` with `hub`, an inventory host in the `qumulo_hubs` group that has its `qumulo_cluster_uuid` and `qumulo_api_host`, and `qumulo_portal_hosts` on both the edge and the hub.
  - `qumulo_ssl` with `ca_path_after`, and `edge_rebuild_validate_factory_certs: false`, because the new edge serves a factory certificate nothing can verify until the replay installs `qumulo_ssl` (G-FACTORY-TLS).
  - `qumulo_capacity` with `clamp` for the cache size.
    The replay is then the first of [two license passes](#finish-the-license).
    A null `license` is refused as one outside `pending`, `required` and `none`.
  - A new `qumulo_monitoring.nexus_join_key`, or `qumulo_nexus_api_token` to mint one, because a join key registers one cluster (G-NEXUS-KEY).
  - `edge_rebuild_eula_accepted: true`.
  - With `qumulo_ad`, `join_user` and `join_password`, neither empty nor null, so that the leave deletes the computer account and the replay can join under the same name.
- Stop the clients that write to local directories, the ones outside the portal's spoke roots.
  The drain moves only the spoke roots' data to the hub, and a file written after the predestroy check is lost.
  Copy off what you need before you run the phase, or pass `-e edge_rebuild_acknowledge=local_data` to give up the files and the snapshots.
- A Terraform-formed edge also needs what [A Terraform-formed edge](#a-terraform-formed-edge) lists.
- The edge's `qumulo_capacity.clamp`, if declared, is not below min(1 TB, `edge_cache_resize_floor_bytes`), within its rounding tolerance.
  A rebuild in one run refuses a smaller clamp before it drains anything ([the refusal](../reference/troubleshooting.md#rebuilds)).
  In two runs the predestroy phase doesn't check it, and the replay refuses before it forms the edge, so check the clamp before you run the predestroy phase.
- The edge's `qumulo_portal.type`, if declared, is the type the edge should come back in: `read_write`, `read_only`, `paused` or `suspended`.
  The replay pairs the new edge, which the hub accepts, and sets that type in the same run.
  To have the rebuilt edge come back paused, declare `paused`, even while its portal is `read_write` today: the preflight's type check passes a `read_write` portal whatever type the inventory declares.
  `paused` and `suspended` need Qumulo Core 7.11.0 or later on the hub.
  On a hub below 7.11.0 the rebuild refuses first: the predestroy phase reads the hub's release before it drains anything, and the replay before it forms the edge, with `portal_pair_type is paused, which needs Qumulo Core 7.11.0 or later on the hub, ...`.
  Correct the type or upgrade the hub, and run the phase again.
  An edge declared `paused` or `suspended` comes back with its portal in that type, and the replay's baseline does not apply the directories, ACLs, SMB shares and NFS exports declared under its spoke roots (G-PAUSED-SPOKE-ROOTS; [why](../explanation/rebuilds.md#what-the-report-hands-off)).
  The directories and ACLs stay on the hub as they were.
  The shares and exports are missing from the new edge until you set `type` back to `read_write` or `read_only` and run the baseline, which applies them, and a portal resumed with `portal_hub` or the UI needs that baseline run too.
  The report's hand-off names each entry, a share or an export with its tenant or tenants, and the baseline run that applies them.
  When the replay runs in the same `ansible-playbook` process as a baseline that already printed the warning, it does not print it again, so read the report's hand-off.
- No entry of `qumulo_snapshot_policies` declares a `lock_key`, or you pass `-e qumulo_allow_deferred_policy_lock_keys=true` to the predestroy and the replay, or to the rebuild in one run.
  The rebuild refuses a declared `lock_key` without it, before the predestroy changes anything, because the new edge's key store is empty ([the message](manage-lock-keys.md#when-it-fails)).
- A host that comes from no inventory file, such as one given as a host list with `-i`, must set `edge_rebuild_artifact_dir`.

The variable names and defaults are in the role's [argument_specs.yml](../../roles/edge_rebuild/meta/argument_specs.yml) and [Variables](../reference/variables.md).

Each of these consents goes on the command line, with `-e`, of the run that needs it: `edge_rebuild_allow_data_loss`, `edge_rebuild_ignore_drift`, `edge_rebuild_acknowledge`, `edge_rebuild_old_edge_destroyed`, `qumulo_allow_deferred_policy_lock_keys` and `qumulo_allow_management_disruption`, and so does the declaration `qumulo_rebuild`.
Don't put one in `group_vars` or `host_vars`.
The role ignores an inventory value, and refuses, at its start, a run whose inventory gives one, naming the variable and the `-e` that gives it ([the message](../reference/troubleshooting.md#rebuilds)).
It refuses an inventory value even when the run also gives that variable with `-e`.
If your inventory has one, remove it and pass it with `-e` on the run that needs it.
A rebuild also takes no `portal_pair_state` given with `-e`, `absent` included: it would outrank the `absent` that the rebuild's drain passes `portal_pair` and the `present` that the replay's step 16 passes it ([the message](../reference/troubleshooting.md#rebuilds)). Remove it from the command line. An inventory value passes, since it reaches neither step.

### Check the inventory against the edge

Run the predestroy phase with `--check` first.
It drains nothing and writes no record, and it fails when the edge holds what the inventory does not cover.
A check that passes can still name what the preflight could not tell, as [Settle what the preflight could not tell](#settle-what-the-preflight-could-not-tell) says.

```sh
ansible-playbook qumulo.cluster.edge_predestroy -i inventory -l edge01 --check
```

- A key that a variable of the baseline does not take, such as a misspelt one, or a value it cannot convert to the option's type, such as `rest_api_enabled: maybe`.
  Every phase checks the inventory against the baseline's argument specification first, so the run stops with `Validation of arguments failed:` and the path to the key or value before it contacts the edge.
  That check reads every variable of the baseline, so a vaulted value among them needs its vault password in this run too.
  Correct the key or value, or remove it.
- An inventory that the baseline's opening checks refuse.
  These checks read only the inventory, so the predestroy phase runs them before it reads the edge or drains anything, with the baseline's own messages ([Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) has them).
  The replay's preconditions run them before the edge forms too, in a replay on its own as well, such as one after the old edge was lost.
  A refusal reads nothing from the edge and writes no file, and `-e edge_rebuild_ignore_drift=true` does not waive it.
  How the checks judge the connecting user is in [Why the order is what it is](../explanation/rebuilds.md#why-the-order-is-what-it-is).
  Change what the message names.
  The checks refuse:
  - `qumulo_ad.domain`, `qumulo_ssl.certificate` or `qumulo_ssl.private_key` set to null, which Ansible's argument check passes; a null `qumulo_portal.hub` is refused before them, as a hub that is not in the `qumulo_hubs` group;
  - a declared area that Terraform owns;
  - a path with both a mode in `qumulo_directories` and an ACL in `qumulo_file_acls`;
  - a directory's `mode`, or a share's `default_file_create_mode` or `default_directory_create_mode`, that is not a string, such as an unquoted `0644`; quote each mode. While `qumulo_portal` declares type `paused` or `suspended`, these checks leave the modes to the replay's step 17, after the destroy, so quote them before the rebuild then too;
  - a quota, snapshot policy or S3 bucket under a spoke root of `qumulo_portal`;
  - a keytab to install beside `qumulo_ad`;
  - an entry of `qumulo_local_users` or `qumulo_local_groups` with no `name`; in YAML, a `name:` with nothing after it is null, and `name: ""` is empty;
  - a `qumulo_local_users` entry `admin` or `guest`, or a `qumulo_local_groups` entry `Users` or `Guests`, with `state: absent`, in any letter case, since the cluster never deletes them;
  - two entries of `qumulo_local_users` and `qumulo_local_groups` together whose names match in any letter case;
  - a present relationship whose target host declares the target path in `qumulo_directories` with a key other than `path` and `state`, or with `state: absent`; replication sets the target directory's attributes from the source, so declare it with `path` only.
- Drift: tenants, tenant networks, unbound networks, shares, exports, quotas, snapshot policies, users, groups or portal roots that the inventory does not declare, or declares absent, and a portal that is not `read_write` and has a type other than the declared `qumulo_portal.type`, as when someone paused it by hand while the inventory says `read_write`.
  Declare them and apply the inventory, or pass `-e edge_rebuild_ignore_drift=true` to lose them.
  A portal root the inventory does not declare may be a root `qumulo_portal.roots` lists, moved when a directory above it was renamed; the drift reason then says `Portal root <edge path> may be <listed path>, ... moved when a directory above it was renamed` and gives two ways out, to rename the directory back or to change every inventory path under the renamed directory ([Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) lists the paths, in the row for `portal_spoke`'s moved-root refusal).
  With no network listed (no `networks` on any present tenant and no `qumulo_network.frontend_networks`), the rebuilt edge keeps only the networks it forms with, network 1 on managed networking and none on host-managed, and the preflight reports every other network the old edge holds as drift, so list each network to keep it.
  For the cases that need a particular key:
  - Tenant 1 renamed by hand: give its `qumulo_tenants` entry `previous_name: Default`.
  - A `tenant_networks` entry, a network the old edge binds to a tenant the replay builds again: list it under that tenant's `networks` in `qumulo_tenants`.
    Once a present tenant declares `networks`, give every present tenant `networks`, `[]` for none.
  - An `unbound_networks` entry, such as `unbound_networks '3 (spare)'`, a network the old edge holds in no tenant whose id the inventory does not list: list it under the tenant that is to hold it, in that tenant's `networks` in `qumulo_tenants`, or in `qumulo_network.frontend_networks` with `tenant` set to that tenant.
    A network on the old edge's backend bond takes no tenant, so it goes in `qumulo_network.frontend_networks` with no `tenant`, and the bond in `qumulo_network.managed_interfaces`; a network on that bond listed under a tenant is refused before the edge is read.
    Match the edge's id: a network listed under another id is a different network.
    A network the old edge carries on a frontend VLAN goes under its tenant in `qumulo_tenants` with that `vlan_id`, and its `mtu` where the VLAN has one, so the replay derives the VLAN as this edge has it; the message gives both.
    On an edge of two or more tenants, a network no tenant holds serves no client, and once listed under a tenant it serves that tenant's clients.
  - Networks with none listed: list every network the edge is to keep, network 1 included on managed networking ([A network sent with no tenant](../explanation/rebuilds.md#a-network-sent-with-no-tenant) says why).
    On a host-managed edge that holds HOST networks, list each under its tenant, or, where the replay creates no tenant, pass `-e edge_rebuild_ignore_drift=true` to rebuild without them.
    When `qumulo_terraform_owned_areas` lists `network`, take `network` out of it for the rebuild and list the networks, then put it back and remove the listing in one change, or, if Terraform writes the networks on the new edge, pass `-e edge_rebuild_ignore_drift=true`, which waives every drift the message reports.
    `edge_rebuild_ignore_drift` does not serve on a host-managed edge whose replay creates a tenant; [the `the replay would create tenant` row](../reference/troubleshooting.md#rebuilds) has the way out.
  - A network in `qumulo_network.frontend_networks` with no tenant that the old edge holds in no tenant: name its tenant with `tenant`, or list it under its tenant in `qumulo_tenants`.
  - On an edge of two or more tenants, to keep a network no tenant holds unbound in either of those two cases, list it under a tenant for the rebuild, unbind it by hand afterwards with a tenant PATCH of `networks` that leaves it out, and move it in the inventory to `qumulo_network.frontend_networks` with no `tenant` before the next baseline run, which otherwise binds it again.
  - A tenant 1 the old edge lacks, which the rebuilt edge would gain: declare `Default` with `state: absent`, claim its `Files` share and `/` export for removal (set `qumulo_factory_defaults` `smb_files_share` and `nfs_root_export` to `absent`, or declare `Files` and `/` under the absent `Default` entry), and list each network under a tenant that stays.
    A capture of the edge declares `Default` absent or writes its rename, or its `tenant 1` note in `left_out` says why it could not.

  [Troubleshooting](../reference/troubleshooting.md#rebuilds) has each message and its fix, and [The preflight](../explanation/rebuilds.md#the-preflight) says why the edge is checked this way.
- An inventory that the tenancy step's inventory rules refuse, those that need no read of the cluster, fails before the edge is read, and `edge_rebuild_ignore_drift` does not waive it.
  Change what the message names.
  A network in `qumulo_network.frontend_networks` with no tenant, which the newly formed edge does not hold, is refused once the replay has more than one tenant: name its tenant with `tenant`, or list it under that tenant's `networks`.
  [A network sent with no tenant](../explanation/rebuilds.md#a-network-sent-with-no-tenant) says which networks the new edge holds, and [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the message.
  A VLAN that `qumulo_network.managed_interfaces.frontend_vlans` declares twice, or with a network `backend_bond_config` carries too, is refused as well, as [Troubleshooting](../reference/troubleshooting.md#rebuilds) says.
- On host-managed networking, an inventory that creates a tenant must list the edge's HOST network for a tenant that stays: under that tenant's entry in `qumulo_tenants`, or in `qumulo_network.frontend_networks`.
  The preflight refuses an inventory that lists none, whatever `edge_rebuild_ignore_drift` says.
  - To keep the HOST network in tenant 1 through the rebuild, give the tenant that holds it `previous_name: Default`, and set `qumulo_factory_defaults` `smb_files_share` and `nfs_root_export` for it, since claims under the `Default` entry no longer reach the factory share and export once tenant 1 is renamed.
    Set each to `present` for each factory item the inventory declares for the renamed tenant under the factory's name (a share named `Files` in any letter case, or an export at `/`), and to `absent` for each it does not.
  - When `qumulo_terraform_owned_areas` lists `network`, the baseline refuses `qumulo_network` and a `networks` key under a tenant, so take `network` out of the list for the rebuild and list the HOST network.
    Afterwards put `network` back and remove the listing in the same change; putting `network` back first makes the next run's ownership check refuse the listing.

  [Rebuilds](../explanation/rebuilds.md#the-preflight) says why, and [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the message.
- On host-managed networking, set `qumulo_management_network` when the replay creates a tenant and either the tenant 1 pass writes two or more networks, which the preflight refuses without it when it cannot tell which one `qumulo_api_host` is on, or the pass writes one network and the newly formed edge will not answer its network status (G-NET-APPLY), or the preflight warns that it cannot tell.
  The preflight refuses when it cannot tell and warns where the rebuild finishes if the play is on the network the pass writes and is cut off after the destroy if it is not; [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the messages.
  Set it to the id of the network `qumulo_api_host` is on, which must be one the tenant 1 pass writes (tenant 1's own, or every listed network when tenant 1 holds none), and never to `[]`.
  Where the play reaches the edge on a network the pass does not write, the preflight refuses and offers a way through, as [If the play reaches the edge on a network the pass does not write](#if-the-play-reaches-the-edge-on-a-network-the-pass-does-not-write) describes.
  Setting `qumulo_api_host` to an address on a network the pass writes, and `qumulo_management_network` to that network's id, for the rebuild works only when the controller has a route to that network and this edge serves REST there: it holds one tenant, or holds that network in a tenant with the play's switch on.
  Otherwise the message gives the other ways, which that section describes, and the controller needs no route for the `networks: []` way.
  Set both variables back after the rebuild.
  Where tenant 1's REST switch is off in the inventory, see the next item.
  The preflight records its answer in the predestroy record as `management_network`, with the `qumulo_api_host` it was found by as `management_api_host`.
  The replay takes the recorded network only while `qumulo_api_host` is unchanged, so after a reinstall that changes it, set `qumulo_management_network` in the inventory.
  [The preflight](../explanation/rebuilds.md#the-preflight) says why.
- On host-managed networking, when the replay creates a tenant, the preflight refuses an inventory whose tenant 1 keeps the play's network and turns off the switch the play's connection needs ([Multitenancy](../explanation/multitenancy.md#the-web-ui-port-and-the-port-443-case)).
  The preflight refuses it whatever `edge_rebuild_ignore_drift` says.
  Use one of these changes for the rebuild:
  - Keep the switch on for tenant 1 in the inventory for the rebuild, and turn it off afterwards.
    Tenant 1's REST is on between the rebuild and the follow-up run that turns it off.
    That run reaches the edge on another tenant's network, with `qumulo_management_network` set to that network's id.
  - Only when the old edge's tenant 1 holds no network: give tenant 1 `networks: []` and list the play's network under a tenant that has the switch on.
    This changes nothing on that edge.
  - When the old edge's tenant 1 holds a network, the same listing moves that network, and tenant 1's clients on it, to the other tenant for good, so use it only when that is what you want.
    The preflight then reports the network as a `tenant_networks` drift entry.
    `edge_rebuild_ignore_drift` waives every drift entry, so before you set it, check that the drift list holds only that `tenant_networks` entry.
    With two or more HOST networks, the rebuild can need `qumulo_management_network` too; the preflight says when.
    To get the network back under tenant 1, move it back in `qumulo_tenants` in a later run, once the rebuilt edge is up.
    Tenant 1's REST switch is off then, so that run must reach the edge on another tenant's network, with `qumulo_management_network` set to that network's id, as the first change's follow-up run does.
  - When the play connects on port 443 and `qumulo_cluster_port` is unset, and the message says the collection cannot tell whether the play reaches the REST listener or the web UI listener, set `qumulo_cluster_port` as the message says, then, if the preflight still refuses the switch, use one of the changes above.

  `qumulo_allow_management_disruption` does not lift this by itself; [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the message and its remedy.
- On managed networking, where the edge's network document has managed interfaces, the preflight also gives, before the drain, what step 2 would refuse of the interfaces and networks the replay writes, and its NFSv4.1 refusal of nested exports, judged on the newly formed edge, which holds network 1 alone.
  `edge_rebuild_ignore_drift` does not waive it.
  That includes a network that step 3 binds to a tenant and puts on no interface once there are two tenants, such as a network of a lost VLAN that the inventory lists flat with its tenant: list it under its tenant with the `vlan_id` of the VLAN that is to carry it, or declare that VLAN carrying it, or, where the frontend bond carries no other tenant's network, list it with no `vlan_id`, which puts it on the frontend bond.
  Change the VLANs and networks as the message says; [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the opening, and [The inventory's tenants](../reference/troubleshooting.md#the-inventorys-tenants) has step 2's messages with their fixes.
  It gives the continuity verdicts on a write that leaves one tenant too, such as the only tenant turning `rest_api_enabled` off, and does not take `qumulo_allow_management_disruption` at its word for them: `-e qumulo_allow_management_disruption=true` does not lift them, so change the inventory as the message says.
  A write that leaves two or more tenants is judged only by the replay, and the flag still skips it there; [What the preflight does not cover](#what-the-preflight-does-not-cover) says what to check by hand.
- On host-managed networking, the preflight also gives, before the drain, what else step 2 would refuse.
  `edge_rebuild_ignore_drift` does not waive it.
  When the replay creates a tenant it judges the newly formed edge and the edge the pass leaves, and with no tenant to create, the newly formed edge alone.
  It reads `qumulo_tenants` and `qumulo_network` as the replay does, so a tenant switch of `"false"` or 0 is off, and takes `qumulo_nfs_settings` too, so the NFSv4.1 refusal of nested exports comes before the drain.
  [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the openings.
- On an edge that forms host-managed, a network under a `qumulo_tenants` entry's `networks` takes no `vlan_id` and is not `type: STATIC`.
  Remove `vlan_id`, or give the network `type: HOST`, as the message says.
  [Troubleshooting](../reference/troubleshooting.md#rebuilds) has the message.
- State the replay cannot create again, by area:
  - `network`: a field of a network the rebuilt edge keeps that the inventory's listing leaves unset, with the old value, such as `network 1 'corp' loses its name, netmask 255.255.255.0 and floating_ip_ranges [10.0.0.20-29]`, a frontend VLAN the replay does not create again that carries a kept network or none, a VLAN that step 3 derives again without the `mtu` this edge's VLAN has, as `VLAN 42 loses mtu 9000`, and a kept network the old edge holds on its backend bond and the inventory's `qumulo_network.managed_interfaces.backend_bond_config` does not carry. Bring each back as the message says, such as by giving the fields in the listing, or acknowledge the area. [What cannot be replayed](../explanation/rebuilds.md#what-cannot-be-replayed) says which fields and networks it covers. A network the rebuilt edge lacks is drift, not this area, and before drift the preflight refuses a listing that the replay would fail on after the destroy or that it cannot judge, a HOST network on an edge that forms on managed networking among them unless this edge holds it as HOST, which [Troubleshooting](../reference/troubleshooting.md#rebuilds) gives with each fix.
  - `kmip`: a KMIP key store.
  - `replication`: replication relationships the inventory does not declare.
  - `s3_keys` and `access_tokens`: S3 keys and access tokens, whose secrets the replay cannot recover.
  - `local_data`: files, links and other objects outside the spoke roots, and snapshots other than one being deleted.

  Pass each area you will recreate by hand in `-e edge_rebuild_acknowledge=`, separated by commas, as `-e edge_rebuild_acknowledge=network,kmip`.
  Give all areas in one `-e`, since a second `-e edge_rebuild_acknowledge` replaces the first.
  Add `local_data` only once the files outside the spoke roots are copied off, since it gives them up with their snapshots.
  The refusal's `snapshots:` detail names each snapshot it counts by its id, name and source path, up to ten, so you can check what you give up; [snapshot_info](../../plugins/modules/snapshot_info.py) lists the rest.
  The report then lists each area.
- Replication relationships that the inventory declares are kept in some states and not in others; [Restore the replicas](#restore-the-replicas) says which.

Repeat the check until it passes.
A check run never changes the edge.

### If the play reaches the edge on a network the pass does not write

The preflight refuses when it finds the play on a network the replay's tenant 1 pass does not write, because the replay would be cut off at step 3a, after the destroy.
[A play on a network the pass does not write](../explanation/rebuilds.md#a-play-on-a-network-the-pass-does-not-write) says why, and what each way costs.
[Troubleshooting](../reference/troubleshooting.md#rebuilds) says which message gives which way.
Call the play's network N and a network the pass writes W.

- The `networks: []` way, where this edge holds N in a tenant other than tenant 1.
  It works whatever the controller's route, and whether this edge's tenant 1 has REST on or off.
  1. For the rebuild, give tenant 1 `networks: []`, list every network the pass writes and N under the tenant the message names, with that tenant's switch on in the inventory, and set `qumulo_management_network` to N.
     The pass writes the networks the inventory lists under tenant 1, and those it lists in `qumulo_network.frontend_networks` with no tenant, which it also writes into tenant 1.
  2. The preflight then passes with one `tenant_networks` drift entry for each network this edge's tenant 1 holds, and none where it holds no network.
     Set `edge_rebuild_ignore_drift` only where the list shows entries.
     It waives every drift entry, so before you set it, check that the drift list holds only those entries.
  3. After the rebuild, to move the networks back to tenant 1, run the baseline with the inventory as it was and `qumulo_management_network` still set to N.
     Without the variable that run is refused, since two HOST networks leave step 2 no way to place the play.
- The switch-on way, where this edge holds W in a tenant whose switch the play needs is off.
  It needs a route from the controller to W.
  1. Set that switch on in the inventory (`rest_api_enabled`, and `web_ui_enabled` too on port 443 with no `qumulo_cluster_port`) for the tenant the inventory lists W under, and for the tenant the inventory lists N under where the run would leave its switch off, set `qumulo_management_network` to N, and run the baseline on this edge.
     Where the inventory lists W in `qumulo_network.frontend_networks` with no tenant, give that entry `tenant:` with tenant 1's name for that run, since a baseline run leaves such a network where it is. The key may stay or go for the rebuild.
     Where the inventory does not list N, list it under the tenant that holds N on this edge for that run, or under tenant 1 where the inventory declares that tenant absent, since the run would otherwise remove N. The rebuild's inventory does not list it.
  2. For the rebuild, keep the switch on, set `qumulo_api_host` to an address on W and `qumulo_management_network` to W.
  3. After the rebuild, to turn the switch off again, set `qumulo_api_host` back to the address on N and `qumulo_management_network` to N, set the switch off, and run the baseline.
- Binding first, where this edge holds W in no tenant beside two or more tenants.
  It needs the same route.
  1. Run the baseline on this edge with the inventory as it stands and `qumulo_management_network` set to N, which binds W to the tenant the inventory lists it under.
     Where the inventory turns off the switch the play needs on that tenant, or on the tenant the inventory lists N under, or leaves it unset where this edge has it off or does not have the tenant, or leaves it unset on the tenant the inventory lists W under, other than tenant 1, which the replay creates with it off, set the switch on for it in the inventory first, as the switch-on way's step 1 does.
     Where the inventory lists W with no tenant, or does not list N, the run also changes as the switch-on way's step 1 says.
  2. For the rebuild, keep the switch on, set `qumulo_api_host` to an address on W and `qumulo_management_network` to W.
  3. After the rebuild, set both back to N's.
     Where the tenant's REST is to be off, turn the switch off again in the same run, as the switch-on way's step 3 does.
- Listing N under tenant 1, where this edge's tenant 1 holds N.
  It needs no route.
  List N under tenant 1 in `qumulo_tenants`, which makes it a network the pass writes, and set the switch the play needs on for tenant 1 where the inventory turns it off.
  Where the inventory lists the play's network under another id, set `qumulo_management_network` to that id instead.
  Where `qumulo_management_network` names a network the pass writes, set it to N.
  After the rebuild, where the inventory listed N under another tenant, N stays in tenant 1.
  To move it to that tenant, run the baseline with the inventory as it was and `qumulo_management_network` set to N.
  Without the variable that run is refused, since two HOST networks leave step 2 no way to place the play.

### Settle what the preflight could not tell

Where the preflight cannot tell whether the replay keeps its connection, and the rebuild finishes in one of the cases it cannot tell apart and is cut off in another, it passes with a warning and does not refuse.
The check run prints each warning as a line under the preflight, and its closing message ends `The preflight could not tell:` with the same entries.
Each line says how the replay could lose its connection and which variable settles it, `qumulo_management_network` or `qumulo_api_host_after`.
A passed check with such a line has something to read.
Settle each line, or judge it and accept it, before the run without `--check`.
A run without `--check` that goes on to the drain does not stop for a warning.
The predestroy record keeps each line that remains as `unconfirmed`, and the rebuild report repeats the record's list as the predestroy phase found it, so a replay that is cut off after the destroy leaves the likely cause in its report.

### What the preflight does not cover

In two cases only the replay's own step 2 judges whether the replay keeps its connection, after the destroy, and there `qumulo_allow_management_disruption` skips the check as it does in the baseline, so a replay given the flag can cut off its own connection to the new edge.
[Regain REST access](tenants.md#regain-rest-access) says how to recover from that.

- A replay run on its own, as `ansible-playbook qumulo.cluster.edge_rebuild` runs it without `-e edge_rebuild_phase=all`, runs no preflight.
  Run the predestroy phase before it, since that phase runs the preflight, and make every inventory change before that phase: the replay does not judge again an inventory changed after it.
  Do not give `-e qumulo_allow_management_disruption=true` to a replay on its own unless you intend a cut.
- On managed networking, the preflight judges the continuity of a write only where it leaves one tenant, and only where the edge's network document has managed interfaces.
  A write that leaves two or more tenants needs the new edge's addresses, so only the replay judges it.
  Before a rebuild whose inventory declares two or more tenants, or of an edge whose network document has no managed interfaces, check the inventory by hand: after each tenant create, delete or REST switch change, and after step 3's network write, the network the play connects on must belong to a tenant, and that tenant must have REST on.
  REST on is `rest_api_enabled`, or `web_ui_enabled` where `qumulo_cluster_port` is 443, and both where the play connects on port 443 with `qumulo_cluster_port` unset; a switch a created tenant's entry leaves unset is off.

## Rebuild the edge

1. Drain and retire the old edge.

   ```sh
   ansible-playbook qumulo.cluster.edge_predestroy -i inventory -l edge01
   ```

   The phase:
   - makes each portal the edge holds, declared or not, read-only on its hub until the edge's outstanding writes arrive, then deletes both portal records.
     A paused or suspended portal needs no drain of its own, since that change drained the edge, and one still being paused or suspended is waited for until it settles, unless the hub refuses it after the grace that the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) describes, which stops the phase;
   - leaves the domain (`edge_rebuild_ad_leave`, on when `qumulo_ad` is set and not null);
   - removes the Nexus registration, and with `qumulo_nexus_api_token` retires the UUID in Nexus;
   - writes `artifacts/edge01/predestroy-<UTC>.yml`, which says whether the edge is safe to destroy, and `captured-<UTC>.yml` beside it, which records what the edge held, its network facts (`network`: every subset of `network_info` the edge returns, such as the document, interfaces, DNS and status), tenants (`tenants`, always a list), S3 (`s3`: its settings, buckets, bucket policies and access keys by id and user, never a secret) and FTP (`ftp`: its settings and each node's server status) among it, so the addresses of a network the rebuilt edge lacks, which the preflight reports only by name as drift, are on record before the drain.

   A portal whose hub no inventory host in `qumulo_hubs` names by its `qumulo_cluster_uuid` stops the phase before anything changes.
   Go on only when the phase has finished and the predestroy record says `safe_to_destroy: true`.
   The record is written before each portal's drain starts and again as each portal finishes, with `safe_to_destroy: false` until the phase ends.
   If the phase fails, see [If the drain fails](#if-the-drain-fails).

2. Reinstall the edge, out of band: Qumulo's installer, a reimage, or Terraform.
   Leave it UNCONFIGURED, or let the installer form it.
   For an edge that Terraform forms, follow [A Terraform-formed edge](#a-terraform-formed-edge).

3. Replay the inventory onto the new edge.

   ```sh
   ansible-playbook qumulo.cluster.edge_rebuild -i inventory -l edge01 -e qumulo_rebuild=true
   ```

   `-e qumulo_rebuild=true` declares the rebuild.
   Without it, or against a cluster that is not newly formed and empty, the replay fails closed.
   An edge the installer formed needs its new UUID too: add `-e qumulo_new_cluster_uuid=<UUID>`.

   The replay deletes the hub's record of the old UUID, forms the edge when it is UNCONFIGURED, switches the play to the new UUID, and runs the `cluster_baseline` role, which pairs the edge with its hub again.
   It writes `artifacts/edge01/rebuild-<UTC>.yml` as soon as the edge has its new UUID, and again at the end.

   If a snapshot policy declares a `lock_key`, add `-e qumulo_allow_deferred_policy_lock_keys=true`; the replay then applies each such policy without its key and lists it in the report.
   Register the keys with `security_key`, then run `qumulo.cluster.baseline` on the edge, which sets each key ([A rebuilt or cloned cluster](manage-lock-keys.md#a-rebuilt-or-cloned-cluster)).

   With `edge_rebuild_validate_factory_certs: false` in the edge's `host_vars`, the replay connects without verifying the factory certificate until its certificate step, then verifies the edge with `qumulo_ssl.ca_path_after`.
   The hub stays verified throughout.
   Don't pass `-e qumulo_validate_certs=false` instead: an extra variable applies to the hub too and outranks the certificate step, so every password the run sends would go over unverified TLS ([why](../explanation/authentication.md#why-not--e-qumulo_validate_certsfalse)).

4. Apply `host_vars_patch` from the report to `host_vars/edge01.yml`.
   The patch holds the new UUID and `qumulo_previous_cluster_uuids` with the old UUID added.
   It is the whole list, because applying the patch replaces it.
   When the replay read the new UUID from the inventory, the patch holds the list alone.
   When the replay took the management network from the predestroy record (`qumulo_api_host` unchanged) and the inventory lacked `qumulo_management_network`, the patch holds it too, so that later baseline runs have it.
   From then on `playbooks/baseline.yml` manages the edge.

   If `edge_rebuild_admin_password` differs from the `qumulo_api_password` the inventory connects with, the report says so.
   An inventory that connects as `admin` must set its password to it.

5. [Finish the license](#finish-the-license), which runs the second pass, then [work through the report's other hand-offs](#work-through-the-report).

### If the drain fails

The failure message says whether the spoke delete already ran.

- Before the spoke delete, nothing is deleted.
  Fix the cause, such as an unreachable hub, and run the phase again.
  When the edge does not show the portal read-only before the wait runs out, the message says to raise `edge_rebuild_drain_timeout` if the drain is still under way, because the rebuild's value set the wait; a `portal_pair_wait_timeout` in the inventory does not apply.
  A `portal_pair_wait_timeout` given with `-e` outranks it, and the message then names `portal_pair_wait_timeout`, with its seconds, in its place.
  When the message says that the collection drains a portal only on Qumulo Core 7.10.3 or later, upgrade the hub and the edge to 7.10.3 or later and run the phase again.
  Or pass `-e edge_rebuild_allow_data_loss=true`, which deletes the portal without the drain.
  On a hub below 7.10.3 the phase takes a portal the hub reads DEGRADED as a lost spoke, as it takes a DISCONNECTED one on any release, and stops with the `portal_pair` role's refusal, which names the release and says that, if the edge is up, the status may be brief or the hub's `spoke_hosts` wrong.
  Qumulo Core 7.10.0.3 reads an edge it cannot reach, and one in trouble that it reaches, DEGRADED.
  The flag deletes such a portal without the drain, a read-only one included, forcing the edge's own delete when the edge reads its portal DEGRADED too, and the record shows it `drained: false` and `forced: true`.
- After the spoke delete, the edge's writes are on the hub, the record says the portal was drained, and only the hub's record is left, DELETING.
  Run the phase again to wait for that record to go.
  A rerun counts the portal as drained from the record.
- `-e edge_rebuild_allow_data_loss=true` forces the deletions instead, at once for a DELETING record.
  It loses the edge's writes that the hub has not received, if any.
- A paused or suspended portal that still reads DISCONNECTED after the modules' wait before the delete, which the `allow_data_loss` option of [portal_hub](../../plugins/modules/portal_hub.py) describes, stops the phase, saying that the other side may be lost and that the pause drained the edge into the hub, and to pass `-e edge_rebuild_allow_data_loss=true` to force the delete, "which loses nothing, since the pause drained the edge" (the suspension, for a suspended portal).
  The hub's record reads DELETING after the spoke delete, and `portal_hub` waits for it up to `wait_timeout`, `edge_rebuild_drain_timeout` in a rebuild, 3600 seconds by default.
  The edge's writes are on the hub, so `-e edge_rebuild_allow_data_loss=true` forces that delete and loses none of them.
  Under `--check` the modules do not wait, so a check run in the few seconds a pause or a suspension reads DISCONNECTED is refused at once; run it again.
  When the failure comes after the spoke delete, the message says that the pause or the suspension drained the edge, and the record shows the portal drained.
- A portal that the hub still reads PAUSING or SUSPENDING and DISCONNECTED when the grace that the `type` option of [portal_hub](../../plugins/modules/portal_hub.py) describes ends, whether it read so when the wait started or the link dropped during it, stops the phase with `the drain of the portal to <hub> failed: ... is PAUSING and still DISCONNECTED after <N>s ...`, and nothing on the edge is deleted.
  Restore the link and run the phase again, or pass `-e edge_rebuild_allow_data_loss=true`, which forces the delete on both sides without a drain and loses the edge's writes that the hub has not received.
- A pause that finishes during `portal_hub`'s wait, with the edge lost afterwards, so that the hub reads the portal ACCEPTED, paused and DISCONNECTED when that grace ends, ends that wait with `... is ACCEPTED, paused and still DISCONNECTED after <N>s ...`. A pause that finished before that wait's first read gets the same grace when the wait starts within 120 seconds of the time the `portal_pair` role notes just before its read of the hub's portal, as the `pause_seen_at` option of [portal_hub](../../plugins/modules/portal_hub.py) says. `playbooks/edge_predestroy.yml` runs one edge at a time, so a wait there starts late only when the role's read of the portal or of the hub's version was retried for a while, as while the hub restarts; a play of your own that runs the rebuild on several edges at once can also start a wait late in two more ways: another edge's read was retried, since under Ansible's default linear strategy every host's wait starts only after all hosts' reads; or the wait queued behind the other edges' waits, which run one at a time. Such a wait gets no grace, runs until `edge_rebuild_drain_timeout`, and ends with `... is ACCEPTED (status DISCONNECTED, type paused) after <N>s; waited for ...`, which carries `drained: true` too, so the phase goes on as after the refusal. The phase's note of the drained wait then says why no grace was given, as the [portal_pair](../../roles/portal_pair/) role says.
  The run that gives `-e edge_rebuild_allow_data_loss=true` records the portal `drained: true` and `forced: true`.
  Without the flag the phase stops before anything is deleted, saying to pass it to force the delete, "which loses nothing, since the pause drained the edge", and records the portal only if the spoke's delete went through, `drained: true` and `forced: false`.
- If the hub had already made the portal read-only when the drain failed, the edge's clients can't write through it until a rerun finishes or `playbooks/baseline.yml` sets its type back.
  The rerun's preflight does not report that read-only portal as `portal_type` drift ([What survives: the drain](../explanation/rebuilds.md#what-survives-the-drain) says why); a paused portal, or a read-only one to another hub, still is where its type differs from the declared one.

### If the old edge was lost

When the old edge is gone before you could drain it, the replay needs a way to know that:

- With `qumulo_ad`, pass `-e edge_rebuild_old_edge_destroyed=true`, or the replay refuses to join under the old name.
  The join resets the computer account, which a live old edge still uses.
- A DISCONNECTED hub record of the old edge, with no predestroy record that shows the portal drained, needs `-e edge_rebuild_allow_data_loss=true`.
  A PENDING record, or a DELETING one whose predestroy record shows the portal drained, goes without it.
  So does an ACCEPTED record that is paused or suspended: the pause or the suspension drained the old edge into the hub before it settled, and the run says so.
  A record still PAUSING or SUSPENDING drained nothing, so it is handled as any other accepted record: it must read DISCONNECTED, and its delete needs `edge_rebuild_allow_data_loss`.
  On a hub below Qumulo Core 7.10.3 the replay takes a DEGRADED record as it takes a DISCONNECTED one on any release.
  Qumulo Core 7.10.0.3 has no DISCONNECTED status and reads an old edge it cannot reach DEGRADED, and the refusal says so.
  Check that the old edge is gone before you pass the flag.
  An accepted record in any other status, such as ACTIVE, means the hub still reaches the old edge, and the replay stops.
  Qumulo Core 7.10.0.3 reads an old edge that is up and in trouble DEGRADED, not ACTIVE, so the replay does not stop for it: once the flag is set it deletes the record.
  A paused record has to read DISCONNECTED as well, which it does from about 15 seconds after the link goes.
  A suspended record is the exception: the hub reads it ACCEPTED, suspended and INACTIVE whether the old edge is up or down, and never DISCONNECTED, so the replay deletes it whatever its status and cannot tell a lost old edge from a live one.
  For a suspended record that does not read DISCONNECTED, the run says so, and that an old edge still up drops its own record of the portal once it next reaches the hub.
  Check that the old edge is gone before you run the replay against a suspended record.

Right after a lost edge is reinstalled, the hub may still show its portal connected.
Wait until the hub reports it DISCONNECTED, or DEGRADED on a hub below 7.10.3, then run the replay again.
A suspended record needs no wait, since the replay deletes it whatever its status.

### Finish a replay that failed after the edge formed

`playbooks/baseline.yml` finishes it.
Until the baseline's identity steps have run, the new edge has only `admin`, with `edge_rebuild_admin_password` (or `qumulo_api_password` when that is unset or null), and no token.

1. In the edge's `host_vars`, set `qumulo_api_username: admin`, that password as `qumulo_api_password`, and no `qumulo_api_token`.
   If the replay failed before its certificate step, so that the edge still serves its factory certificate, also set `qumulo_validate_certs: false`.
2. Apply `host_vars_patch` from the report, so that `host_vars` holds the new UUID.
3. Run the baseline:

   ```sh
   ansible-playbook qumulo.cluster.baseline -i inventory -l edge01
   ```

4. Take the connection variables out again.

Never pass them with `-e`, which would apply to the hub's connection too.
Don't run the replay again for that edge: it refuses a cluster whose UUID `host_vars` already holds, which it would take for the old edge, and it names the report that recorded it.

On host-managed networking, a replay that stopped before its tenant 1 pass wrote the networks leaves an edge with no frontend network, so the baseline refuses the second tenant: "The cluster's networking is host-managed and it has no frontend network yet ...".
Do what the pass does, as [On networking the host manages](tenants.md#on-networking-the-host-manages) shows: run the baseline once with tenant 1 alone in `qumulo_tenants` (its entry, or `Default` when the inventory declares tenant 1 absent or leaves it out), holding tenant 1's own networks, or every network the inventory lists for a tenant that stays when tenant 1 holds none, and no shares or exports of the other tenants; then run it with the inventory as it is.

## Rebuild in one run

`-e edge_rebuild_phase=all` runs the predestroy phase, your reinstall tasks and the replay in one run.
It checks everything the replay needs from the inventory before the predestroy phase drains anything.

1. Write a tasks file that reinstalls the edge, as your site does.
   It runs on the edge's host, and when it returns the node must answer at `qumulo_api_host`, UNCONFIGURED or newly formed.
2. Run it with the file's absolute path:

   ```sh
   ansible-playbook qumulo.cluster.edge_rebuild -i inventory -l edge01 \
     -e qumulo_rebuild=true -e edge_rebuild_phase=all -e edge_rebuild_reinstall_tasks=/srv/ansible/reinstall-edge01.yml
   ```

3. Apply `host_vars_patch` and work through the report as in steps 4 and 5 above.

Under `--check`, the run predicts the predestroy phase and stops before the reinstall.

The `edge_cache_resize` role runs the same rebuild on its `rebuild` route when you pass `-e edge_cache_resize_allow_rebuild=true` ([Size and resize an edge's cache](edge-sizing.md)).
A failed automatic rebuild ends the run ([why](../explanation/licensing-and-capacity.md#a-failed-automatic-rebuild-ends-the-run)).
`qumulo.cluster.edge_cache_resize` goes on past an edge that failed only with a hand-off, and names it at the end.

## A Terraform-formed edge

Use this variant when a Terraform root forms the edge, such as one with a `qumulo_filesystem_edge_baremetal` resource.
The [terraform](../../plugins/inventory/terraform.py) inventory plugin reads the new UUID from the root's output ([Use a Terraform root's output as the inventory](terraform.md)), so the replay needs no `qumulo_new_cluster_uuid`.

Before the rebuild, check that the root forms the new edge as the replay expects:

- The root forms the edge with the name in `qumulo_cluster_name`, which the replay's guard checks.
- The root forms it with the `admin` password the replay connects with, `edge_rebuild_admin_password` or else `qumulo_api_password`.

Either one wrong fails the replay after the old edge is drained and the node reinstalled.

### Rebuild in one run with Terraform

1. Write reinstall tasks that reinstall the node as your site does, then replace the edge's resource.
   `-target` keeps the apply to the edge, so that no other pending change in the root lands in the middle of a rebuild.
   Without it, run `terraform plan` first and check that the replacement is the only change.

   ```yaml
   # reinstall-edge01.yml, given as edge_rebuild_reinstall_tasks with its absolute path
   - name: Form the reinstalled edge with Terraform
     ansible.builtin.command:
       argv: [terraform, -chdir=/srv/terraform/edges, apply, -auto-approve, -input=false,
              "-target=qumulo_filesystem_edge_baremetal.edge01", "-replace=qumulo_filesystem_edge_baremetal.edge01"]
     delegate_to: localhost
     changed_when: true
   ```

2. If the inventory source reads a saved output (`output_file`), add a task that saves the output again, as `terraform -chdir=/srv/terraform/edges output -json qumulo_ansible_inventory` prints it.
   With `project_path` the plugin runs that itself.

3. Run the rebuild with `ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=true`, so that a source that fails to parse fails the run instead of leaving the edge without its UUID:

   ```sh
   ANSIBLE_INVENTORY_ANY_UNPARSED_IS_FAILED=true ansible-playbook qumulo.cluster.edge_rebuild -i inventory -l edge01 \
     -e qumulo_rebuild=true -e edge_rebuild_phase=all -e edge_rebuild_reinstall_tasks=/srv/ansible/reinstall-edge01.yml
   ```

After the reinstall tasks, the replay reads the inventory again and takes the edge's `qumulo_cluster_uuid` from it.
When it differs from the old edge's UUID, it is the new UUID, and `cluster_guard` checks it as it checks a typed `qumulo_new_cluster_uuid`.
A typed `qumulo_new_cluster_uuid` still wins.

Because the inventory already names the new UUID, the report's `host_vars_patch` holds `qumulo_previous_cluster_uuids`, and `qumulo_management_network` when the replay took it from the predestroy record, and Terraform state has nothing to fix (G-TF-STALE).
Apply the patch before the second pass, as the report's first hand-off says.
Until you apply it, a baseline run of the edge refuses a held relationship without saying that the replica may be the only copy, so don't release anything before the patch is in.
Leave the UUID and the replication address to the plugin, which reads them from the output's `cluster_uuid` and `replication_address`: a value in `host_vars` would outrank them.

If the inventory still names the old UUID after the reinstall tasks, as when the saved output was not saved again, the guard refuses the formed edge and says to save the output again.
Save it, then finish with a replay on its own as below.
Don't run the rebuild in one run again: it would run the predestroy phase against the new edge.

### Rebuild in separate runs with Terraform

1. Run the predestroy phase.
2. Reinstall and replace the resource: `terraform apply -replace=qumulo_filesystem_edge_baremetal.edge01`, and save the output again if the source reads a saved file.
3. Run the replay on its own, without `qumulo_new_cluster_uuid`:

   ```sh
   ansible-playbook qumulo.cluster.edge_rebuild -i inventory -l edge01 -e qumulo_rebuild=true
   ```

The inventory then names only the new edge, and no predestroy record names its UUID.
The replay takes the old edge from the newest predestroy record in the edge's artifacts directory that says it was safe to destroy, of a UUID that no rebuild report has already replaced.
The guard checks the new edge as above, and the report names the record in `previous_record`.
The records must be on the controller that runs the replay.

[Why the guard checks the new edge](../explanation/rebuilds.md#the-guard-on-the-new-edge).

## Finish the license

A new UUID needs a new license.
The collection never creates one or waits for one (G-LICENSE), so a rebuild finishes in two passes.
The replay is the first pass; [License an edge](licensing.md) describes both, and [why the license waits](../explanation/licensing-and-capacity.md#why-a-rebuild-needs-a-new-license).

1. Apply `host_vars_patch` to `host_vars/edge01.yml`, if you haven't.
2. Get the license for the new UUID by one of two routes:
   - A license file from Qumulo support: replace the old edge's document in `qumulo_capacity.license_document` with it, encrypted as [Keep secrets out of the inventory](store-secrets.md) shows.
     The replay doesn't apply the document still in the inventory, which is the old edge's, and a hand-off says to replace it.
     The second pass applies the new document and restores in the same run ([Replace a document for another UUID](licensing.md#replace-a-document-for-another-uuid)).
   - A license Qumulo issues to the cluster directly: no document is needed, and the old edge's document is not applied.
     The license reaches the cluster on its own, which can take hours.
     Run the second pass once it has; until then it fails with the license hand-off and no restore.
     Nothing is lost meanwhile, because the hub keeps its copy under the held relationship.
3. Run the second pass:

   ```sh
   ansible-playbook qumulo.cluster.edge_license_complete -i inventory -l edge01
   ```

   It applies the document, sets the clamp, creates the relationships into the edge, and last restores the edge's held relationships.
   Add `--skip-tags restore` to run it without the restore play.

### An edge that runs without a license

Declare `qumulo_capacity.license: none` for an edge that never gets a license.
Its replay writes the declared clamp with no license, and the report says `edge01 runs without a license.` in place of a license hand-off.
Its second pass has no license to apply, and writes the clamp if the replay hasn't.

`none` can't sit beside a license document.
The rebuild refuses the pair before it drains the edge.

### If a clamp is refused

The rebuild refuses a declared clamp more than its rounding tolerance below min(1 TB, `edge_cache_resize_floor_bytes`), whatever `qumulo_capacity.license` says.
It refuses before the drain in a rebuild in one run, and before the formation in the replay phase of a rebuild in two runs.
[Troubleshooting](../reference/troubleshooting.md#rebuilds) has the two messages.

- Set `qumulo_capacity.clamp` to the value the message names, `1TB` unless `edge_cache_resize_floor_bytes` lowers it.
  Or remove the clamp: for an edge with `license: none`, on a platform smaller than 1 TB; for any other edge, when the platform or the license's cap is smaller than 1 TB.
  Keep the cache smaller with `free_threshold`.
- Lower `edge_cache_resize_floor_bytes` only to describe a platform smaller than 1 TB.
- In a rebuild in two runs, the predestroy run drains and destroys the edge without checking this.
  Nothing is lost when the replay then refuses, because the hub holds the data.

[Why the floor is 1 TB](../explanation/licensing-and-capacity.md#the-1-tb-floor).

## Work through the report

`artifacts/edge01/rebuild-<UTC>.yml` lists what is left to do by hand under `hand_offs`.
Work through them in order.
The first is always `host_vars_patch`.
They cover:

- the license for the new UUID, the second pass, and a capacity cap that waits for a quorum formation;
- the new `admin` password, when it differs from the one the inventory connects with;
- a spent Nexus join key, and the old UUID in Nexus when there is no API token to retire it (G-NEXUS-RETIRE);
- the DNS A and PTR records of the edge;
- each lock key the old edge held, by name, which the replay does not carry: register it again with `security_key`, from its private key or a signature of its name ([Manage the keys that lock snapshots](manage-lock-keys.md)); when the old edge's key store could not be read, the report says so and names no key, so register each key its snapshot policies declare;
- for an edge declared `paused` or `suspended`, the directories, ACLs, shares and exports under its spoke roots, which the replay's baseline did not apply, so the shares and exports are missing from the new edge: set `qumulo_portal.type` back to `read_write` or `read_only` and run `ansible-playbook qumulo.cluster.baseline -i <inventory> -l <edge>`, which applies them;
- each snapshot policy that the baseline applied without its lock key, because the key was not registered and `-e qumulo_allow_deferred_policy_lock_keys=true` was given: its snapshots are not locked until you register the key and run the baseline again, which sets it;
- Terraform state that still names the old UUID (G-TF-STALE), unless the replay read the new UUID from the inventory;
- the domain's computer account: a leave with credentials deleted the old account with its group memberships and delegations, so grant them again; without credentials the old account was reused, so check them;
- a hub record of the old UUID that the predestroy phase couldn't reach (G-PORTAL-STALE);
- each replication relationship into the edge, which waits for the second pass, and each held relationship, with the way out ([Restore the replicas](#restore-the-replicas));
- the source hosts whose replication step fails at the edge's identity guard until `host_vars_patch` is applied;
- each acknowledged area:
  - access tokens to issue again to their consumers (G-TOKEN);
  - S3 keys, which the replay's baseline makes again for each declared entry.
    Each is named with the file of its secret under `<edge_rebuild_artifact_dir>/<host>/secrets/`.
    Hand the secret to its consumers, then change the entry's `access_key_id` to the new id (G-S3-KEY).
    Each entry that failed is named too, and the next baseline run after the patch tries it again;
  - replication the inventory doesn't declare, whose peers keep their records (G-REPL-PEER);
  - the key store (G-KMS);
  - each network configuration the rebuilt edge does not hold, given with the old edge's values, to declare in the inventory, or in Terraform where Terraform owns it, and apply;
  - local data to restore.

## Restore the replicas

A rebuild keeps every replica that `qumulo_replication_relationships` declares, and what it does depends on the edge's side.
The predestroy record lists each relationship with what the rebuild does with it.

- **The edge is a target.**
  The relationship is replayable while the edge's record is ESTABLISHED with its directory read-only and the source host holds the same relationship ESTABLISHED.
  In any other state the directory is local data, and the predestroy phase refuses until you pass `-e edge_rebuild_acknowledge=local_data`.
  If the record is `only_copy`, the edge's replica may be the only copy of the source's data: copy it back to the source first, then pass both, `-e edge_rebuild_acknowledge=local_data,replication`.
  If the predestroy detail names a restore of the source first, run it, then check again: the relationship is then replayable and needs no acknowledgement.
  If the detail says to apply the source host's `host_vars_patch`, apply it and check again.
  The replay creates no relationship into the edge; each is a hand-off of the second pass.
  With `qumulo_capacity.license: none`, a baseline run of the source creates it after the replay.
  Without `qumulo_capacity`, a baseline run of the source creates it.
- **The edge is a source.**
  The target's replica may be the only copy of the edge's data, so the collection holds the relationship: the replay's baseline writes nothing on either cluster, `edge_rebuild_allow_data_loss` never lifts the hold, and every later `playbooks/baseline.yml` refuses it until you choose a way out.
  The report and the refusal name the ways that apply.

[Restore a rebuilt edge's data from its replica](restore-replica.md) covers the three ways out of a held relationship: restore it (the second pass does this once the license and clamp apply), copy the replica back, or keep the replica as plain data.
To finish a restore that the second pass stopped, or to restore a host outside `qumulo_edges`, use the restore playbook ([Restore with the restore playbook](restore-replica.md#restore-with-the-restore-playbook)).
On an edge in `qumulo_edges` it refuses while the license or the clamp the inventory declares hasn't applied, and names the second pass.

To delete a relationship whose peer is gone for good, see [Delete a relationship](restore-replica.md#delete-a-relationship).

The replay refuses `qumulo_replication_release` and `qumulo_replication_restore` at its first step, because both belong to later runs.
The restore's records and steps are in [Playbooks and roles](../reference/playbooks-and-roles.md#replication-restore).
[Why a replica is held](../explanation/replication.md#held-relationships).

## Keep the rebuild records

A rebuild writes its records under `artifacts/edge01/` beside the inventory source, or under `<edge_rebuild_artifact_dir>/edge01/`.
The predestroy record says the edge is safe to destroy, and a replay run on its own reads it.
The records must be on the controller that runs the replay and later the second pass.
In a pipeline, keep the directory between jobs, or run the rebuild in one run ([Run the playbooks from a pipeline](pipeline.md)).

## Verify

After the second pass:

1. Check that the newest `artifacts/edge01/rebuild-<UTC>.yml` says `status: replayed` and that its `hand_offs` are done.
   Any other status, `formed; the baseline failed`, `formed; the baseline has not run yet` or `formed; the formation failed afterwards`, means the replay didn't finish; see [Finish a replay that failed after the edge formed](#finish-a-replay-that-failed-after-the-edge-formed).
2. Run the baseline in check mode with a diff:

   ```sh
   ansible-playbook qumulo.cluster.baseline -i inventory -l edge01 --check --diff
   ```

The check run shows what still differs from the inventory.
A relationship the restore didn't finish, or a hold you haven't chosen a way out of, still refuses; [Respond to a refusal](respond-to-a-refusal.md) says how to read it.

## Related

- Before: [Pair an edge with its hub through a portal](pair-edge-with-hub.md), [License an edge](licensing.md).
- Next: [Restore a rebuilt edge's data from its replica](restore-replica.md).
- See also: [Use a Terraform root's output as the inventory](terraform.md), [Clone an edge's configuration onto a new edge](clone-edge.md), [Size and resize an edge's cache](edge-sizing.md).
- Reference: [Playbooks and roles](../reference/playbooks-and-roles.md), [Variables](../reference/variables.md), [Troubleshooting](../reference/troubleshooting.md#rebuilds).
- Why: [Rebuilds](../explanation/rebuilds.md), [Licensing and capacity](../explanation/licensing-and-capacity.md), [Replication](../explanation/replication.md), [State management](../explanation/state-management.md#check-and-diff).
