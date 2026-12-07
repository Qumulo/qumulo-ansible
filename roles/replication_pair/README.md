<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->
# replication_pair

Declares a replication relationship from a directory on a source cluster to a directory on a target cluster, or removes it. The role reaches both clusters from one host and runs once per relationship, naming each by its inventory host, `replication_pair_source_host` and `replication_pair_target_host`: each task reaches that host with its `qumulo_*` connection variables and its `qumulo_cluster_uuid`. It identifies the relationship by the two paths and the target's UUID, never by a server id or the address. The `cluster_baseline` role runs it at step 21 for each relationship a source host declares in `qumulo_replication_relationships`; `docs/reference/variables.md` describes those variables.

## What it does

| `state` | Steps |
|---|---|
| `present` | runs `qumulo.cluster.replication_relationship` on the source and `qumulo.cluster.replication_target` on the target in check mode, with the options their real passes take, the target's check including that the tenant serving the target's replication address has replication on; joins both with `qumulo.cluster.replication_pair_plan` and stops, before any write on either cluster, on any unmet condition nothing lifts; for a target edge whose capacity the inventory declares, defers a create or an authorize until its license and clamp apply; creates the target directory's declared ancestors, then the target directory, path only; creates the relationship on the source, or PATCHes its settings; authorizes it on the target and waits until both sides are ESTABLISHED |
| `absent` | deletes the relationship on the source, with the records of the target's previous UUIDs, then on the target, keeping the target directory and its data, and names the snapshots left |

Every refusal names what would lift it and reports every unmet condition of both sides at once: the rows of the overwrite table, which `docs/explanation/replication.md` explains, and the conditions outside it, such as a missing source directory. A row a release lifts is printed with its release entry, `<target host>:<target path>@<record id>:<rows>`, to pass with `-e` for one run. An entry that lifts nothing in the run fails it, so one left in an inventory never waits for a case to lift.

A relationship is held while the source's previous UUIDs are set and its replica may be the only copy of the rebuilt source's data: a holder from a previous source UUID (row O2), or an empty source over a target directory that holds files (row O4). When the holder allows a restore, a live record from a previous source UUID, ESTABLISHED, read-only and with a recovery point, over a source directory that holds no file, from a source host (`replication_pair_source_host`) with an IP-literal `qumulo_replication_address`, the message names the restore: the source edge's second pass, in its form for an edge that expects a license or one that declares `qumulo_capacity.license: none`, or `playbooks/replication_restore.yml` for a host outside `qumulo_edges`, and `replication_pair_result.restore_form` is true. Otherwise the way out is a copy of the replica back into the source directory, then a run with the release the refusal printed. Either message prints the release that keeps the replica as plain data.

A relationship in a failover state, after a make-writable by hand, is left as it is. Its settings are still PATCHed, the wait is skipped, and both modules warn.

The wait for the source's record after the authorize, up to `replication_pair_wait_timeout`, follows [What a wait polls past](../../docs/explanation/authentication.md#what-a-wait-polls-past); [How long a role's wait takes](../../docs/explanation/authentication.md#how-long-a-roles-wait-takes) says how long it can run.

The capacity gate applies only for a target host in `qumulo_edges` that declares `qumulo_capacity`, and only when a create or an authorize is due. Without an active license, or with the declared clamp still to write, the role deletes only the source's records of the target's previous UUIDs that cannot be replicating to an old edge kept beside the new one, and hands off to `ansible-playbook qumulo.cluster.edge_license_complete -i <inventory> -l <edge>`, the edge's second pass, which applies the license and writes the clamp, then creates the relationship; the hand-off's opening names the half that deferred. An edge that declares `qumulo_capacity.license: none` runs without a license, so it passes the license half while it holds none; the clamp half applies to it as to every edge. A deferral does not fail. In check mode the gate takes the edge's license step's prediction when the edge is in the play, its `cluster_baseline_license_pending` set and not none.

The target's check of the replication address's tenant reads the target's tenants, which needs `PRIVILEGE_TENANT_READ`, and with two or more tenants its network document, which needs `PRIVILEGE_NETWORK_READ`. In check mode it takes the tenant's switch from the target host's own `cluster_baseline` steps 3a and 3b, when that host planned them earlier in the play, since a real run has written them by then. It reads the networks as they are, so a check run that also moves the address's network to another tenant judges the tenant before the move.

## Variables

`meta/argument_specs.yml` is the reference; the main ones:

| Variable | Default | Meaning |
|---|---|---|
| `replication_pair_relationship` | required | one entry: `source_path`, `target_path`, the settings, `allow_non_empty_target`, `recreate`, `strict_capacity`, `target_gone`, `target_cluster_uuid`, `previous_target_cluster_uuids`, `state`; for `strict_capacity` and `target_gone`, see `replication_pair_strict_capacity` and `replication_pair_target_gone` |
| `replication_pair_target_host` | required | the target's inventory host, which every task on the target reaches, as release entries and hand-offs name it; the role reads its `qumulo_cluster_uuid`, which keys the relationship, its `qumulo_replication_port`, which the module defaults to `3712` when it is unset or null, and, for a host in `qumulo_edges`, its `qumulo_capacity`, which turns the capacity gate on |
| `replication_pair_target_address` | none | the IP address the source reaches the target at, from the target host's `qumulo_replication_address`; `replication_target` checks the tenant that serves the address, on every run |
| `replication_pair_target_directories` | `[]` | the target host's `qumulo_directories`; `allow_non_empty_target` counts only for a target directory declared here |
| `replication_pair_release` | `[]` | the release entries that name this relationship; the role's vars set it, so a value in group_vars, host_vars or a play's vars has no effect: give it as a role parameter or in the include's `vars`, as `cluster_baseline` does from `-e qumulo_replication_release` |
| `replication_pair_previous_target_uuids`, `replication_pair_previous_source_uuids` | `[]` | each side's previous UUIDs; the role uses the target's together with the relationship's `previous_target_cluster_uuids`, the two lists joined |
| `replication_pair_target_gone` | none | with `state: absent`, delete on the source only, for a target gone for good; the relationship's `target_gone` says the same, so set either, or both to one value: the role refuses the two set to different values before it connects to either cluster; neither set, or the variable null, is `false` |
| `replication_pair_strict_capacity` | none | refuse, rather than warn, when the source looks larger than the space the target can reuse; the relationship's `strict_capacity` says the same, so set either, or both to one value: the role refuses the two set to different values before it connects to either cluster; neither set, or the variable null, is `false` |
| `replication_pair_on_held` | `fail` | `report` records a held relationship and writes nothing, as the rebuild's replay does |
| `replication_pair_source_host` | required | the source's inventory host, which every task on the source reaches; a real pass that pairs a relationship from a source with previous UUIDs, while that host's newest rebuild report claims it, writes the restore stamp that retires the claim, and only warns when it cannot; a held relationship's message names the restore when its holder allows one, by this host's `qumulo_replication_address`, `qumulo_capacity.license` and `qumulo_edges` membership |
| `replication_pair_artifact_dir` | `edge_rebuild_artifact_dir`, else the `edge_rebuild` role's default | where the restore's files go, under a directory named after the edge's inventory host; the restore reads the rebuild report and the stamps under this directory and under `edge_rebuild_artifact_dir`, so the two need not be the same |

Before its first task, Ansible refuses a key that the options of `replication_pair_relationship`, its `blackout_windows` or `replication_pair_target_directories` do not list, such as `strat_hour` in a blackout window, with `Validation of arguments failed:` and a line that names the dotted path to the key. Correct the key or remove it.

For a target host in `qumulo_edges` whose `qumulo_capacity` is not null, the role checks that variable before any call, against the baseline's options for it. It refuses a key they do not list, a `license` outside `pending`, `required` and `none`, or a value of the wrong type, with `Validation of arguments failed:` and a line that names the variable `replication_pair_target_capacity`, as the start of the dotted path to a key or after `found in` for a value. The role no longer takes that variable, so correct the target host's `qumulo_capacity`. The check reads the target host's `qumulo_capacity` whatever a `replication_pair_target_capacity` in the play holds, which the role then refuses. A target outside `qumulo_edges` has its capacity neither read nor checked. In a baseline run, step 2 checks it first, before anything is written.

The role refuses, before any call, a `replication_pair_source_host` that is not an inventory host, an empty or null one included, and a `replication_pair_target_host` that is not one unless `target_gone` is true, as `replication_pair_target_gone` or the relationship's `target_gone`. To pair a cluster outside the inventory, add it first with `ansible.builtin.add_host`. The relationship's `target_cluster_uuid` is used only for a target gone for good whose host has left the inventory; any other target host must set `qumulo_cluster_uuid`, which the identity guard checks. The role refuses when either host has no `qumulo_cluster_uuid`, or the two are equal; the message says each host must set `qumulo_cluster_uuid` to its own cluster's UUID.

The role refuses `replication_pair_source`, `replication_pair_target`, `replication_pair_target_port` and `replication_pair_target_capacity`, which it no longer takes, before any call, with `The replication_pair role no longer takes <name>: <what replaced it>[; <name>: <what replaced it>]. Remove <names> from the play.` For the first two, name the inventory host in `replication_pair_source_host` or `replication_pair_target_host` and give its connection in that host's `qumulo_*` variables. For the port, set the target host's `qumulo_replication_port`. For the capacity, set the target host's `qumulo_capacity`, with the host in `qumulo_edges`.

A null `replication_enabled`, `map_local_ids_to_nfs_ids`, `source_root_read_only`, `blackout_windows` or `blackout_window_timezone` in the relationship, and a null `mode`, `owner` or `group` of a declared ancestor directory, is left out of the module call, as an unset one is.

The role takes the address as given: it never derives it from `api_host` or the cluster's network status, and behind NAT, making it reachable is yours to do.

The role sets the fact `replication_pair_result`, whose `status` is `paired`, `failover`, `deferred`, `held` or `removed`, with each side's record, the hand-off, or the held message, releases, holders, key and `restore_form`.

## The restore

`tasks_from: restore.yml` restores a rebuilt edge's relationships from their replicas, from the edge's host context: for each `present` relationship out of the edge whose old record on the target, from one of the edge's `qumulo_previous_cluster_uuids`, still holds the replica, it syncs the replica back into the edge's source directory, turns the relationship around and reconnects it, so it runs from the edge's current UUID with its declared settings. `qumulo.cluster.replication_restore_step` decides which relationships the run picks and, before every step, the next one, from fresh reads of both clusters; the role runs only its answer. Phase 1 takes each relationship in turn up to the full sync's wait; phase 2 waits for the syncs together and finishes each as it lands. A poll of a record by id, and phase 2's read of the edge's target list, follow [What a wait polls past](../../docs/explanation/authentication.md#what-a-wait-polls-past); a read that ends a poll fails the relationship with a message that names R and the step, or, for phase 2's read, fails the edge with that read's message, and a poll that runs out on reads it polled past quotes the last one. A real run holds the edge's lock, `<artifact dir>/<edge>/restore/lock`, so one restore runs per edge at a time on a controller; it takes it under each directory of the host's list, `replication_pair_restore_locks`, and its check run judges the take, so it reports the refusal of a live lock another run holds and a takeover it would make, and writes nothing. [Restore locks](../../docs/reference/upgrade.md#restore-locks) lists the directories, says when two runs share one and when a directory the run cannot write is skipped. `playbooks/replication_restore.yml` and the second pass, `playbooks/edge_license_complete.yml`, run it; `meta/argument_specs.yml`'s `restore` entry point documents each variable. The playbook runs on `replication_restore_hosts`, `qumulo_clusters` by default, so a Molecule converge that imports it names the edge there. The restore reaches the edge, its play host, and each target host by inventory host name, and refuses `replication_pair_connections`, which it no longer takes, before any read. A target host of the edge's relationships whose `qumulo_api_host` is unset, null or `""` fails the edge before any read, with `<host> has no qumulo_api_host, so qumulo.cluster cannot connect to it; set it to the address of the cluster's REST API`; `playbooks/replication_restore.yml` counts the target of every relationship, absent ones too, and the second pass only the present ones. A read of a target host that the connection plugin refuses, such as for a credential of that host that does not render, never reached the target, which may be up, so it is not a target that did not answer: the read in `restore_targets.yml` stops the run with the plugin's message; in the second pass that fails the edge with the plugin's message, and nothing is handed off as waiting on a target that did not answer; and the restore's own read of a relationship's target, before each step, fails that relationship with the plugin's message. A read the cluster did not answer is kept as that target's error, and counts as a target that did not answer. The restore's messages name its records, X and R, and its steps by number, which the Replication restore section of `docs/reference/playbooks-and-roles.md` lists.

| Variable | Default | What it is |
|---|---|---|
| `replication_restore_entry_point` | required | `playbook` or `second_pass`, the entry point each way on names |
| `replication_restore_targets`, `replication_restore_report_claims` | read | the second pass's target read and report claim; without them the restore reads both |
| `qumulo_replication_restore` | every `present` relationship | the `<target host>:<target path>` names to restore, passed with `-e` |
| `replication_restore_wait_timeout` | `86400` | seconds step 4 waits for the full sync's first recovery point |
| `replication_restore_poll_delay` | `30` | seconds between phase 2's reads of the edge's target list |
| `replication_restore_reverse_timeout` | `300` | seconds step 5 polls until R reads DISCONNECTED on the edge |
| `replication_restore_reconnect_timeout` | `1800` | seconds step 8's polls take until R reads ESTABLISHED on both clusters |
| `replication_restore_resume_window` | `86400` | seconds within which an unmarked restore record still resumes the reconnect |

The restore sets the fact `replication_pair_restore_outcomes`, one entry per relationship with its `outcome`, such as `restored`, `done`, `refused`, `stopped`, `not restored`, `not applicable` or `failed`, whether it `fails` the run, and its `message` and `summary`.

## Example

Both clusters are inventory hosts, with their connection in the inventory:

```yaml
all:
  children:
    qumulo_clusters:
      hosts:
        edge01:
          qumulo_api_host: edge01.example.com
          qumulo_api_password: "{{ edge01_password }}"
          qumulo_cluster_uuid: "{{ edge01_cluster_uuid }}"
        dr01:
          qumulo_api_host: dr01.example.com
          qumulo_api_password: "{{ dr01_password }}"
          qumulo_cluster_uuid: "{{ dr01_cluster_uuid }}"
          qumulo_replication_address: 203.0.113.40
```

```yaml
- name: Replicate the edge's projects to the DR cluster
  hosts: localhost
  gather_facts: false
  roles:
    - role: qumulo.cluster.replication_pair
      vars:
        replication_pair_source_host: edge01
        replication_pair_target_host: dr01
        replication_pair_target_address: "{{ hostvars['dr01'].qumulo_replication_address }}"
        replication_pair_target_directories: [{path: /replicas/edge01-projects}]
        replication_pair_relationship:
          source_path: /projects
          target_path: /replicas/edge01-projects
```

Run with `--check` first: the role then predicts each side's change and waits for nothing.

## Requirements

Qumulo Core 7.10.0.3 or later on both clusters, compatible versions rather than equal ones, and ansible-core 2.16 or later. The idempotency gaps it works within are recorded in `docs/reference/gaps.md` (G-REPL-PEER, G-REPL-ONESHOT, G-REPL-OVERWRITE, G-REPL-NOTIFY, G-REPL-SNAPSHOT, G-REPL-TZ).
