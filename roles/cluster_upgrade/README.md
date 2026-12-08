<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->
# cluster_upgrade

Runs the hops of an upgrade plan across a fleet of Qumulo clusters. The plan, from `qumulo.cluster.upgrade_plan`, decides each hop's release, the order of its commits and what a failure holds; `qumulo.cluster.upgrade` decides whether each cluster is ready. The role runs the hops in lock-step: every host's hop finishes before any host's next hop starts, and a hop that ends with a host held or out of the play, or that was outside the maintenance window, stops the run.

The role runs only in a linear play without `serial`. A portal component's spokes commit together and then their hub because each task of a linear play finishes on every host before the next starts, and the held units reach every host through `run_once` facts, which the `free` and `host_pinned` strategies would run once per host. Set `strategy: linear` on the play, which wins over `ANSIBLE_STRATEGY` and ansible.cfg; a check at the role's start refuses a play whose batch is not all its hosts, as one with `serial`. Set `any_errors_fatal: false`, so a failure holds only its own unit, and `timeout: 0`, so no task timeout cuts a prepare or a commit's wait. The playbook that calls this role sets all three, and before it reads the clusters, plans with `qumulo.cluster.upgrade_plan` and takes the restore locks. Before its first call to a cluster, the role also refuses a play host's `qumulo_replication_relationships` entry that is not a mapping, or whose `state` is set and is neither `present` nor `absent`, null included, as that playbook does before its plan, so a play of your own that runs the role gets the same refusal; [Inventory variables](../../docs/reference/variables.md#areas) gives the messages. Its first task fails every play host when any of them sets `qumulo_upgrade_reboot_set_size`, which `qumulo.cluster` 0.2.0 removed, wherever the run sets it, null included, as `playbooks/upgrade.yml` does before its first read; as a role parameter under `roles:`, the role's argument check refuses it before that task; [Troubleshooting](../../docs/reference/troubleshooting.md#refusals-before-anything-is-sent) gives the message.

## A hop

| Step | Runs on | A host that fails |
|---|---|---|
| 1, wait out a reboot under way, then the preflight | the hosts the hop moves and does not hold | leaves the play; its unit is held |
| 2, prepare | the same | stays in the play for step 3's second prepare, unless no second prepare can lift the refusal (the result's `final`) |
| 3, prepare again, then the readiness check | the hosts whose first prepare failed, then every host of step 2 | leaves the play; its unit is held |
| 4, the maintenance window | once, when a host of the hop declares a window | outside it, the window's answer holds every unit except the moving members of a split component it closes |
| 5, commit each step of the schedule in order | each step's hosts that are ready and not held | leaves the play; its unit and every unit that follows it are held |
| 6, the peers | each moved component's hub, or its spokes when the hub is outside the play; the sources of the replication relationships that touch a moved host | never fails: a timeout, or a source too old for the route, is a report line |
| 7, the reboots | the hosts that committed, and those the plan only reboots | leaves the play |
| 8, the peers again | as step 6 | never fails |
| 9, the report | once, also when the hop fails | – |

A plan with no hop, as when every host is at its target, gets a report of the plan alone.

Step 5's readiness check prepares again, inside the mismatch window, only a later wave's host or a member of a component that started the hop split; any other host sends only reads, and a lost prepare holds its component before any member commits. Every call that can prepare, and every commit, passes the host's commit record path, `<cluster_upgrade_artifact_dir>/<host>/upgrade/commit.yml`, and the module writes and resolves the record itself.

At each hop's start, outside check mode, each host of `upgrade_lock_hosts` renews its restore lock, the file under each path the take took (`upgrade_lock_paths`, or `cluster_upgrade_restore_locks` when the role runs without the playbook's take; `docs/reference/upgrade.md` lists the directories and says when a take skips one), to the hop's lease with `qumulo.cluster.replication_restore_lock`, passing back `upgrade_lock_token`, the token the calling play's take returned. A renewal that fails stops the run before the hop.

## Facts

Each host's `upgrade_moves`, `upgrade_reboots_only`, `upgrade_prepare_failed`, `upgrade_ready` and `upgrade_committed` are reset at each hop's start. `upgrade_held`, the hosts out of the hop's commits, is one list on every host: it starts each hop as the plan's `holds` of each host in `upgrade_lock_held` the hop moves, and grows after steps 1 to 4 and each commit step. `upgrade_stop` is one fact for the run, which every task of a later hop reads, and `cluster_upgrade_stopped_in` names the hop it stopped in; when a lock renewal stopped the run, `upgrade_stop_reason` says why, and the hop's report gives it as a line. The play's own end releases the locks and fails the run when `upgrade_stop` is set, naming the held hosts and `upgrade_stop_reason`; the role never ends the play.

## Variables

`meta/argument_specs.yml` is the reference.

| Variable | Default | Meaning |
|---|---|---|
| `cluster_upgrade_plan` | required | the plan |
| `upgrade_lock_hosts`, `upgrade_lock_held` | `[]` | the hosts that hold the run's locks, and the hosts a refused lock protects |
| `cluster_upgrade_artifact_dir` | beside the inventory source that defines the host, as edge_rebuild's | where the commit records and `upgrade-<UTC>.yml`, mode 0600 in a 0700 directory, are written |
| `replication_pair_artifact_dir`, `edge_rebuild_artifact_dir` | unset; beside the inventory | directories of the host's restore lock, with `artifacts` beside the inventory; see `docs/reference/upgrade.md`, Restore locks |
| `cluster_upgrade_wait_timeout` | `3600` | each upgrade call's `wait_timeout` |
| `cluster_upgrade_reboot_timeout` | `43200` | each upgrade call's `reboot_timeout`, and step 1's reboot wait, which follows [What a wait polls past](../../docs/explanation/authentication.md#what-a-wait-polls-past); [How long a role's wait takes](../../docs/explanation/authentication.md#how-long-a-roles-wait-takes) says how long it can run |
| `cluster_upgrade_unblock_timeout` | `14400` | step 1's preflight wait, which follows the same rule as its reboot wait; a preflight whose reason says that software upgrades are externally managed, as a Qumulo Core container's does from 7.11.1, is not waited for, and step 2's prepare refuses the host (F8) |
| `cluster_upgrade_peer_timeout` | `1800` | each portal wait of steps 6 and 8, which follows the same rule; a read that ends the wait is reported, and the wait ends by the clock once one timeout for each batch of `forks` up to the host's own, among the hosts that read portals, has passed since the reading started ([How long a role's wait takes](../../docs/explanation/authentication.md#how-long-a-roles-wait-takes)) |
| `cluster_upgrade_poll_delay` | `30` | seconds between step 1's reads, and between the portal reads of steps 6 and 8; below 30, step 1 reads the reboot status more often than FR-025a allows, so leave it at 30 outside tests |
| `cluster_upgrade_prepare_throttle` | unset | how many prepares run at once |

Right after its state check and before any write, `tasks/keys.yml` checks every play host's `qumulo_portal` and `qumulo_replication_relationships` at once against `cluster_baseline`'s options for them, with no key required, since the role reads a portal's `hub` and a relationship's `state`, `target` and paths only where they are set. A key or value that `cluster_baseline` refuses fails every host, with `Validation of arguments failed:` and the dotted path to the key, or a message about a value, and the failed line names the host as `(item=<host>)`. `playbooks/upgrade.yml` runs the same file right after its own state check, before its first read. Correct the key or remove it. A mapping entry of `qumulo_upgrade_images` with a key other than `version`, `image`, `kind` and `build` is refused by the plan, before any write, naming the nearest key when one is close.

Under `--check` the role makes one `qumulo.cluster.upgrade` call per host, for its first hop, with `state: rebooted`, which predicts every phase and sends only reads; asks the window once; and writes the report, marked as a check run's. Nothing waits and no lock is renewed. A host whose call is refused, as a Qumulo Core container's is from 7.11.1 (F8), leaves the play, and its refusal is in the report, which a check run with no host left does not write.
