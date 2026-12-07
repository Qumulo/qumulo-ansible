#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: local_group
short_description: Manage a Qumulo cluster's local group and its members
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Creates, changes or deletes the cluster-local group named O(name), and adds or removes its local users.
  - The group is found by name, never by its id.
  - Every user whose primary group is this group is a member, and the server keeps that membership itself; the module
    never adds or removes it, and it never counts as an extra member for O(purge).
options:
  name:
    description:
      - The group's name. Users and groups share one set of names on a cluster.
      - The cluster keeps names unique without regard to letter case, so an existing group is found by O(name) in any
        letter case. The module never changes the letter case of an existing name. A new group is created with O(name)
        as written.
    type: str
    required: true
  gid:
    description:
      - The group's NFS group id. Unset keeps the current value; a new group then has none.
      - The module cannot clear a group id once set.
    type: int
  members:
    description:
      - Names of local users who are members, besides those whose primary group this is.
      - Unset leaves membership alone. Listed users are added; with O(purge), members not listed are removed.
      - A listed user who does not exist fails the task. In check mode it is reported as a change, with a note,
        because an earlier task may create it.
      - Names are matched in any letter case, and the group's members are returned as the cluster keeps them.
    type: list
    elements: str
  purge:
    description: Remove members not listed in O(members). Members whose primary group this is always stay.
    type: bool
    default: false
  state:
    description:
      - Whether the group exists. The built-in groups C(Users) and C(Guests), named in any letter case, cannot be
        deleted; asking to fails before any request is sent.
    type: str
    choices: [present, absent]
    default: present
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
attributes:
  check_mode:
    support: full
  diff_mode:
    support: full
  idempotent:
    support: full
notes:
  - "API: GET and POST /v1/groups/; GET, PUT (with If-Match) and DELETE /v1/groups/{id}; GET and POST
    /v1/groups/{id}/members/, DELETE /v1/groups/{id}/members/{member_id}; GET /v1/users/."
  - When a member request, or the list of users it needs, fails after a write of this task, the task fails with
    C(changed) true and a message that ends with C(this task had already <write>[, <write>...]). The writes are
    C(created local group '<name>'), C(set the gid to <gid>) when the update's PUT was accepted, and C(added <member>)
    and C(removed <member>) for each member request the cluster accepted; a member the cluster already held, which
    answers a POST with 409, or no longer held, which answers a DELETE with 404, is not listed. A failure of the gid
    PUT itself never has this ending, and a PUT that finds the group deleted by another client fails with no change. A
    member request refused with any other error, such as a POST answered with 404 for a group another client deleted,
    fails with that error as it is; after a write also with C(changed) true and this ending. A write whose answer was
    lost is not sent again. When the task has writes after it, the module first reads whether it took, in the list of groups
    after a create, the group after a gid PUT, or the group's members after a member request. When the read shows it took,
    the module adds the note C(write reconciled after a lost connection) once and sends the writes after it, which were
    never sent, and a later request that fails lists the lost write among those the task had already made. Otherwise the
    lost write is read back, and the task succeeds when the read-back shows everything the task sets, its gid and
    members, and after a create every field the create sent, or else fails with RV(maybe_applied) true. When the read
    shows the lost write did not take, the writes after it are not sent, and the message names them;
    C(docs/reference/troubleshooting.md) says what to do.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
# A user's primary group must exist before the user, so create the group first and set its members once the users
# exist. The cluster_baseline role works in this order.
- name: Create the group without members, before its users exist
  qumulo.cluster.local_group:
    name: edge-admins
    gid: 5000

- name: Create a group and put two existing users in it
  qumulo.cluster.local_group:
    name: edge-operators
    gid: 5001
    members: [svc-backup, svc-monitor]

- name: Make svc-backup its only member, besides users whose primary group it is
  qumulo.cluster.local_group:
    name: edge-admins
    members: [svc-backup]
    purge: true

- name: Preview adding svc-monitor
  qumulo.cluster.local_group:
    name: edge-admins
    members: [svc-monitor]
  check_mode: true
  diff: true
  register: group_preview

- name: Show the members the change would leave
  ansible.builtin.debug:
    var: group_preview.local_group.members

- name: Add svc-monitor, keeping the other members
  qumulo.cluster.local_group:
    name: edge-admins
    members: [svc-monitor]

- name: Remove every member except users whose primary group it is
  qumulo.cluster.local_group:
    name: edge-admins
    members: []
    purge: true

- name: Delete the group
  qumulo.cluster.local_group:
    name: edge-admins
    state: absent
"""

RETURN = r"""
local_group:
  description: The group after the task, or in check mode the group the task would leave; empty after a delete.
  returned: always
  type: dict
  contains:
    name:
      description: The group's name as the cluster keeps it, which can differ from O(name) in letter case.
      type: str
    gid:
      description: The NFS group id, or V(null).
      type: int
    members:
      description: >-
        Every member's name as the cluster keeps it, sorted, including users whose primary group this is. In check
        mode, a listed user who does not exist yet is shown as written.
      type: list
      elements: str
  sample: {name: edge-admins, gid: 5000, members: [svc-backup]}
notes:
  description:
    - What the module noticed, such as a member that does not exist yet in check mode, or a write it confirmed by reading
      back after the connection was lost.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["local user 'svc-monitor' does not exist yet; an earlier task is expected to create it"]
status:
  description:
    - The HTTP status of a request the cluster answered with an error, such as a refused member request.
    - After a write of the task, it is the status of the request that failed after it, such as a refused member request
      after the group was created, and the task fails with C(changed) true.
    - The collection-wide return keys are listed in C(docs/reference/README.md).
  returned: on a failure the cluster answered with an HTTP error
  type: int
  sample: 403
error_class:
  description: The error class the cluster named for that request, or V(unknown).
  returned: on a failure the cluster answered with an HTTP error
  type: str
  sample: permission_denied_error
cluster_unanswered:
  description: V(true) when the cluster did not answer before the retry deadline, which tells a cluster that did not answer from one that refused.
  returned: on a failure because the cluster did not answer
  type: bool
  sample: true
cluster_not_ready:
  description: >-
    V(true) when the client took the failure for a cluster that is not ready, as for a gateway's 404 while a node
    restarts, or a name the controller's resolver could not resolve for now. A wait polls on past it, and it tells a
    cluster that is not ready from one that refused.
  returned: on a failure the client takes for a cluster that is not ready
  type: bool
  sample: true
maybe_applied:
  description: V(true) when a write was sent and the connection was lost before the cluster answered, and reading the group back did not confirm it.
  returned: on a failure after such a write
  type: bool
  sample: true
expected:
  description: >-
    The values the read-back had to show, for the keys that did not converge. With O(purge=false), C(members) holds
    only the members the task names, as the cluster keeps their names, and the group must include each.
  returned: when the group did not converge
  type: dict
  sample: {gid: 5000}
observed:
  description: What the cluster read back for the keys of RV(expected).
  returned: when the group did not converge
  type: dict
  sample: {gid: 5001}
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.auth import LocalGroup
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "name": {"type": "str", "required": True},
    "gid": {"type": "int"},
    "members": {"type": "list", "elements": "str"},
    "purge": {"type": "bool", "default": False},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), LocalGroup)


if __name__ == "__main__":
    main()
