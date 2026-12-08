#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: replication_restore_lock
short_description: Hold the controller's lock on an edge's restore, so one restore runs per edge at a time
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Takes or removes the lock that keeps a second restore of an edge from starting on the same controller while one is
    under way. The C(replication_pair) role's C(restore.yml) takes it before its first step and removes it in an
    C(always:) section.
  - An action plugin that runs on the controller. It sends no request, takes no connection options, and is not in the
    C(qumulo.cluster.qumulo) action group, so C(module_defaults) for that group do not reach it.
  - The lock is a JSON file, C(format) 1, holding O(holder), a random token for this run, the controller's host name,
    boot id and PID namespace, the C(ansible-playbook) process's id, its start in clock ticks since boot and its start
    time, and the lease's expiry, and, when O(artifact_dir) is given, that directory. It is written to
    C(<path>.tmp-<token>), synced to the disk, and linked to O(path); then the temporary name is unlinked, and any
    C(<path>.tmp-*) older than O(lease) is removed. A lock that is empty or not
    JSON refuses, naming the file to remove by hand once no run is under way.
  - A lock that another run holds is taken over, with a warning, when its process is gone, if it was taken on this
    controller, or once its lease has run out, if it was taken on another host or on a controller without C(/proc),
    where whether its process is alive cannot be read. This controller is the same host name, the same boot id and the
    same PID namespace; a lock from any other controller waits for its lease. Its process is the one whose start ticks
    the lock records. A lock whose process is alive on this controller is never taken over, whatever its lease says.
    Any other lock refuses, naming its holder, its process, its controller and its lease's end.
  - A take that passes the lock's O(token), by the same O(holder) and from the C(ansible-playbook) process that took it,
    renews it, extending its lease to O(lease) from now. The renewal is written to C(<path>.tmp-<token>) and renamed over
    O(path) under the guard, after the run reads the lock again and finds its token still there. A take by that process
    for another holder refuses. A renewal never takes a new lock; one whose lock is gone, or holds another token, or
    holds O(token) but was taken by another process, refuses.
  - A takeover holds an exclusive C(flock) on C(<path>.guard) while it reads the lock again and replaces it; the removal
    holds it while it reads the lock again and unlinks it. The kernel drops the C(flock) when the process dies. The
    guard file is kept. A run waits at most 60 seconds for the guard, then refuses.
  - O(state=present) creates the lock's directory and each missing one above it with mode 0700, and never changes the
    mode of one that exists. A directory that cannot be made or written, for lack of permission or on a read-only file
    system, fails the take at the first path the caller gives. At any other path the take reads the lock there. With no
    lock, it skips the path with a warning that starts
    C(Took no lock at <path>, since this run cannot write <directory>). A live lock refuses as above, and a lock whose
    run is gone or whose lease has run out fails the take, since this run cannot remove it without the write. A user who
    can write the directory can remove the lock, but this user's next run still cannot write the directory, so it takes
    no lock there; only a run by a user who can write it takes a new one. Making the directory writable lets the next
    run take that lock over. On a read-only file system no user can write the directory, so the refusal says to make
    that file system writable, after which a run takes the lock over, or to remove the lock where it can be written.
    A path that cannot be read refuses, naming it. For lack of permission, when the nearest of the lock and the
    directories above it whose owner this user can read belongs to another user, the refusal ends with a sentence that
    names it and says that the directories and locks a run creates are owner-only, and to run every restore and upgrade
    of a host as one user, or to give each user an inventory in a directory of their own, since a run also locks under
    C(artifacts) beside its inventory, and their own C(replication_pair_artifact_dir) and C(edge_rebuild_artifact_dir)
    where those are set.
  - O(paths) takes one lock as several files, such as the edge's lock under each directory two runs may keep their
    files in. Each file is a lock of its own as above. The call resolves each path's directory as the kernel does,
    through symbolic links and then C(..), and takes each file once, in sorted order, with one token, so two runs whose
    lists share directories meet first at the first shared one, and the run refused there has taken none of the others.
    A refusal, or a failure at one path, removes the locks the call took before it. A renewal removes nothing when it
    fails, and the run's removal releases what it holds. The call returns the paths it took in RV(paths), which a
    renewal and the removal then take, and which leave out a skipped path.
  - A renewal covers every path and refuses at the first lock that is gone or holds another token. The removal covers
    every path and tries each one; it fails, naming each lock it could not remove, after trying them all.
  - The lock is the controller's alone. Two controllers can both restore one edge.
options:
  path:
    description:
      - One lock file, C(<artifact dir>/<edge>/restore/lock).
      - Exactly one of O(path) and O(paths) is required.
    type: path
  paths:
    description:
      - Several lock files of one edge, taken, renewed and removed as one lock with one token, each once and in sorted
        order. The first path given is the one the take never skips; RV(paths) returns the paths taken.
      - Exactly one of O(path) and O(paths) is required, and O(paths) needs at least one file.
    type: list
    elements: path
  state:
    description:
      - V(present) takes the lock for this run and returns its C(token); with O(token), it renews the lock that holds it.
      - V(absent) removes the lock only when it holds O(token) and this C(ansible-playbook) process took it, so a run
        that found another run's lock never removes it.
    type: str
    choices: [present, absent]
    default: present
  token:
    description:
      - The token of the lock this run holds, as the take returned it in C(token). Required with O(state=absent).
      - With O(state=present), the take renews the lock that holds it, and fails when the lock no longer does. Without
        it, a take never renews, so a second import of the playbook in the same process takes a lock of its own.
      - With O(state=absent), the empty string removes nothing, as after a take that failed, and reads no lock, so a lock
        the removal cannot read fails nothing.
    type: str
  host:
    description:
      - The inventory host whose lock O(path) is, which the refusals name.
      - Defaults to the task's C(inventory_hostname).
    type: str
  lease:
    description:
      - How long, in seconds from the take, another host may not take the lock over, at least 1. Required with
        O(state=present).
    type: int
  holder:
    description:
      - What holds the lock, written into it and named by the refusal of another run.
      - The C(replication_pair) role's restore takes the default.
    type: str
    default: restore
  artifact_dir:
    description:
      - The artifact directory the run keeps its restore records under, written into each lock file as C(artifact_dir),
        which M(qumulo.cluster.replication_restore_info) returns. The upgrade playbook names it in the command that
        resumes a restore that stopped.
      - The C(replication_pair) role's restore passes its records directory with the take and the renewal. Without it,
        the lock names no directory.
    type: path
attributes:
  check_mode:
    support: full
    details: Reports whether it would take, take over, renew or remove the lock at each path, and refuses a lock it would
      refuse. It predicts the skip, with the same warning, and the failure to write, from write and search access on the
      lock's directory or its nearest existing ancestor; it creates nothing.
  diff_mode:
    support: none
  idempotent:
    support: full
    details: The take, the renewal and the removal report no change, so a converge's idempotence run counts none.
extends_documentation_fragment:
  - qumulo.cluster.attributes
notes:
  - "API: none."
"""

EXAMPLES = r"""
- name: Restore one edge at a time
  # Run on the controller. The lease is the longest the restore can take, in seconds; the always section removes the
  # lock even when a step fails, and removes nothing when the take itself failed. /srv/ansible/artifacts stands for
  # the restore's artifact directory in these examples.
  block:
    - name: Take the edge's restore lock
      qumulo.cluster.replication_restore_lock:
        path: "/srv/ansible/artifacts/{{ inventory_hostname }}/restore/lock"
        lease: 90000
      register: restore_lock

    - name: Restore
      ansible.builtin.debug:
        msg: The restore's steps run here.
  always:
    - name: Remove the edge's restore lock, if this run holds it
      qumulo.cluster.replication_restore_lock:
        path: "/srv/ansible/artifacts/{{ inventory_hostname }}/restore/lock"
        state: absent
        token: "{{ restore_lock.token | default('') }}"

- name: Preview taking the edge's restore lock, to see whether another run holds it
  # Check mode creates nothing; it refuses a lock it would refuse.
  qumulo.cluster.replication_restore_lock:
    path: "/srv/ansible/artifacts/{{ inventory_hostname }}/restore/lock"
    lease: 90000
  check_mode: true

- name: Name a holder other than the default when taking the lock
  qumulo.cluster.replication_restore_lock:
    path: "/srv/ansible/artifacts/{{ inventory_hostname }}/restore/lock"
    lease: 3600
    holder: nightly-restore
    host: edge01
  register: named_lock

- name: Extend the lease of a lock this run holds
  # Pass the token the take returned, and the same holder. The renewal fails when the lock is gone or holds another
  # token.
  qumulo.cluster.replication_restore_lock:
    path: "/srv/ansible/artifacts/{{ inventory_hostname }}/restore/lock"
    lease: 3600
    holder: nightly-restore
    token: "{{ named_lock.token }}"

- name: Remove the lock this run holds
  qumulo.cluster.replication_restore_lock:
    path: "/srv/ansible/artifacts/{{ inventory_hostname }}/restore/lock"
    state: absent
    token: "{{ named_lock.token }}"

- name: Take the edge's restore lock under each directory a second run may use
  # One token covers every file. A run that meets a live lock at any of them is refused, and holds none of the others.
  # The directories are those the replication_pair role locks under: replication_pair_artifact_dir and
  # edge_rebuild_artifact_dir when set, and artifacts beside the inventory. The first is never skipped; another one the
  # run cannot write is skipped with a warning when no lock is there, and edge_lock.paths leaves it out, for the renewal
  # and the removal to pass back. artifact_dir names the directory where this run keeps its records.
  qumulo.cluster.replication_restore_lock:
    paths: "{{ lock_dirs | product([inventory_hostname ~ '/restore/lock']) | map('join', '/') | list }}"
    lease: 90000
    artifact_dir: "{{ lock_dirs | first }}"
  vars:
    lock_dirs: >-
      {{ [replication_pair_artifact_dir | default(none, true), edge_rebuild_artifact_dir | default(none, true),
          ansible_inventory_sources | qumulo.cluster.artifact_dir(inventory_file | default(''))] | select | list }}
  register: edge_lock
"""

RETURN = r"""
path:
  description: O(path) with its directory resolved, or the first of RV(paths).
  returned: always
  type: str
  sample: /var/lib/qumulo-edge-rebuild/edge01/restore/lock
paths:
  description: The lock files, each with its directory resolved as the kernel does, in the order the module takes them.
    With O(state=present), the paths the take took, leaving out a path it skipped as unwritable.
  returned: always
  type: list
  elements: str
  sample: [/var/lib/qumulo-edge-rebuild/edge01/restore/lock]
lock:
  description: The lock this run holds, or with check mode would hold. With O(paths), the lock at the first of RV(paths).
  returned: O(state=present)
  type: dict
  sample:
    format: 1
    holder: restore
    token: 5f0c7d3b9a1e4c2f8d6b0a7e3c1d9f42
    controller: ctl01
    boot_id: 3b7e1c52-6f0a-4d9e-8a14-0c5d2e9f7b36
    pid_namespace: "pid:[4026531836]"
    pid: 41872
    start_ticks: 91823411
    start_time: "2026-11-05T09:14:02.000Z"
    lease_expiry: "2026-11-06T10:14:02.000Z"
    artifact_dir: /var/lib/qumulo-edge-rebuild
  contains:
    format:
      description: The lock's format, 1.
      type: int
    holder:
      description: O(holder).
      type: str
    token:
      description: This run's token.
      type: str
    controller:
      description: The controller's host name.
      type: str
    boot_id:
      description: The controller's boot id, from C(/proc/sys/kernel/random/boot_id); null without C(/proc).
      type: str
    pid_namespace:
      description: The PID namespace the C(ansible-playbook) process runs in, from C(/proc/self/ns/pid), such as
        V(pid:[4026531836]); null without C(/proc).
      type: str
    pid:
      description: The C(ansible-playbook) process's id.
      type: int
    start_ticks:
      description: When that process started, in clock ticks since boot, which tells it from a later process of the same
        id; null without C(/proc).
      type: int
    start_time:
      description: When that process started, in ISO 8601 UTC, for the messages; when the controller has no C(/proc),
        when the lock was taken.
      type: str
    lease_expiry:
      description: When the lease runs out, in ISO 8601 UTC.
      type: str
    artifact_dir:
      description: O(artifact_dir), resolved as the kernel resolves it. The lock has no such key when O(artifact_dir) is
        not given.
      type: str
token:
  description: The token of the lock this run holds, which a renewal and the removal pass back as O(token).
  returned: O(state=present)
  type: str
  sample: 5f0c7d3b9a1e4c2f8d6b0a7e3c1d9f42
took_over:
  description: Whether the take replaced another run's lock at any path.
  returned: O(state=present)
  type: bool
took_over_paths:
  description: The lock files whose lock the take replaced, with check mode the ones it would replace.
  returned: O(state=present)
  type: list
  elements: str
  sample: []
removed:
  description: Whether the lock at every path held O(token) and this process took it, so that each was removed, or with check mode would be.
  returned: O(state=absent)
  type: bool
"""

from ansible.module_utils.basic import AnsibleModule

ARGUMENT_SPEC = {
    "path": {"type": "path"},
    "paths": {"type": "list", "elements": "path"},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
    "lease": {"type": "int"},
    "holder": {"type": "str", "default": "restore"},
    "token": {"type": "str", "no_log": False},
    "host": {"type": "str"},
    "artifact_dir": {"type": "path"},
}
REQUIRED_IF = [("state", "present", ("lease",)), ("state", "absent", ("token",))]
MUTUALLY_EXCLUSIVE = [("path", "paths")]
REQUIRED_ONE_OF = [("path", "paths")]


def main():
    module = AnsibleModule(
        argument_spec=ARGUMENT_SPEC,
        required_if=REQUIRED_IF,
        mutually_exclusive=MUTUALLY_EXCLUSIVE,
        required_one_of=REQUIRED_ONE_OF,
        supports_check_mode=True,
    )
    module.fail_json(msg="replication_restore_lock runs as an action plugin on the controller, which Ansible calls in place of this module.")


if __name__ == "__main__":
    main()
