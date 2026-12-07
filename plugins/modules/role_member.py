#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: role_member
short_description: Manage the members of a Qumulo role
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Assigns trustees, such as local users and groups or Active Directory users and groups, to the role O(role), or
    removes them.
  - Trustees are named, never given by id, and resolved on every run. A member is the same trustee when it resolves to
    the same identity, so V(ad:CORP\\alice) and V(ad:alice@corp.example.com) are one member.
  - An C(ad:) trustee resolves only once the cluster has joined the domain, except
    V(ad:NT AUTHORITY\\Authenticated Users), which resolves joined to a domain or not.
  - The role must exist, as M(qumulo.cluster.role) creates a custom one, unless the task only removes members, with
    O(state=absent) or with O(purge) and no O(members), since a role that does not exist has none to remove; the task
    then reports no change, with a note, and looks up no member. In check mode a role that does not exist yet has no
    members, with a note, because an earlier task may create it.
  - A name the cluster could not find stays unresolvable for about a minute after it is created (QUIRK-017). A run
    that creates a local user and assigns it a role soon after a check run looked the user up can therefore fail
    to resolve it.
options:
  role:
    description: The role's name, such as C(Administrators), C(Observers) or a custom role.
    type: str
    required: true
  members:
    description:
      - Trustees in the collection's grammar, such as V(local:svc-backup), V(ad:CORP\\Qumulo-Admins),
        V(ldap_group:admins), V(sid:S-1-5-21-...), V(uid:1000) or V(Everyone). A bare name is refused, because it
        is ambiguous once the cluster uses AD or LDAP.
      - V(qumulo_support:qumulosupport:everyone) is the member a cluster registered with Nexus has in the
        C(Qumulo-Support) role.
      - With O(state=present), a trustee that does not exist fails the task; in check mode it is reported as a change,
        with a note, because an earlier task may create it or join its domain.
      - With O(state=absent), a trustee that does not exist is no member, with a note, in check mode and in a real run
        alike, as after its account is deleted.
    type: list
    elements: str
    required: true
  purge:
    description:
      - With O(state=present), also remove members not listed in O(members).
      - The local C(admin) and C(system) users always stay in C(Administrators), as the server requires. O(purge) is refused for
        the C(Qumulo-Support) role, which holds the assignment Qumulo's support access relies on.
    type: bool
    default: false
  allow_management_disruption:
    description:
      - Allow removing the user this task connects as from the role, which can take away the privileges later tasks
        need. Only a direct assignment of that user is detected, not one through a group.
      - The module compares the C(auth_id) of every member the task would remove, whatever its domain, with the id in
        the answer of the cluster's who-am-i request, so it also detects an Active Directory user the task connects as,
        with a password or an access token.
    type: bool
    default: false
  state:
    description: V(present) assigns the members; V(absent) removes them.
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
  - "API: GET (paginated) and POST /v1/auth/roles/{role}/members, DELETE /v1/auth/roles/{role}/members/{auth_id},
    POST /v1/identity/find; GET /v1/session/who-am-i when the task would remove a member, in check mode too."
  - "Registers: QUIRK-017."
  - When a member request, or the read of the role's members, fails after a write of this task, the task fails with
    C(changed) true and a message that ends with C(this task had already <write>[, <write>...]). The writes are
    C(assigned <trustee>) and C(removed <trustee>), with the trustee as RV(role_member.members) lists it, such as
    C(local:svc-backup). When the read after the writes still lacks a member the task assigned, or still holds one it
    removed, the task fails with a message that starts C(role '<role>' did not converge), without that ending, and with
    C(changed) true unless every write of the task was another client's, as the next note says.
  - The cluster answers the assignment of an identity that is already a member with 400 C(duplicate_member_error), and
    the removal of an identity that is no member with 400 C(no_such_member_error). The module takes either as a write
    another client made after the task's read, so the task carries on, and that write is not listed in the C(this task had
    already) ending. When the task made none of its writes, it reports C(changed) false, including a failure to
    converge, and the diff's before is the read of the members after the writes, so it equals the after.
  - A write whose answer was lost is not sent again. The module reads the role's members. When they show the write took,
    the assignment present or the removal gone, the module adds the note C(write reconciled after a lost connection)
    once and sends the writes after it, which were never sent, except those the same read shows another client already
    made. A later request that fails lists the lost write among those the task had already made. When no write is left
    to send, the lost write counts as the task's last, and the read must show the whole change. When the members do not
    show the write, or the read fails, the task fails with C(changed) and RV(maybe_applied) true, without the C(this
    task had already) ending, whichever earlier writes were answered, and the message names the writes not sent after the
    lost one. When the lost write is the task's last, that read must show every assignment and removal of the task, else
    the task fails the same way. C(docs/reference/troubleshooting.md) lists the messages and says what to do.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
# An ad: trustee resolves only after the cluster has joined the domain with qumulo.cluster.ad_domain, and a local
# trustee only after qumulo.cluster.local_user created it. Deleting a local user drops its role assignments, so assign
# roles after the users are final.
- name: Make the AD group of storage administrators the cluster's administrators
  qumulo.cluster.role_member:
    role: Administrators
    members: ['ad:CORP\Qumulo-Admins']

- name: Give a local service user the Observers role
  qumulo.cluster.role_member:
    role: Observers
    members: ['local:svc-monitor']

- name: Preview which observers purging would remove
  qumulo.cluster.role_member:
    role: Observers
    members: ['local:svc-monitor']
    purge: true
  check_mode: true
  diff: true
  register: observers_preview

- name: Show the observers that would remain
  ansible.builtin.debug:
    var: observers_preview.role_member.members

- name: Let only the monitoring service user observe
  qumulo.cluster.role_member:
    role: Observers
    members: ['local:svc-monitor']
    purge: true

- name: Add the storage operators to the administrators, keeping the other members
  qumulo.cluster.role_member:
    role: Administrators
    members: ['ad:CORP\Storage-Operators']

- name: Take the storage operators out of the administrators
  qumulo.cluster.role_member:
    role: Administrators
    members: ['ad:CORP\Storage-Operators']
    state: absent

# A role with members cannot be deleted. This removes every member of a custom role, so that qumulo.cluster.role can
# delete it.
- name: Remove every member of the Backup-Operators role
  qumulo.cluster.role_member:
    role: Backup-Operators
    members: []
    purge: true
"""

RETURN = r"""
role_member:
  description: The role's members after the task, or in check mode the members the task would leave.
  returned: always
  type: dict
  contains:
    role:
      description: The role's name.
      type: str
    members:
      description: Every member as a trustee string, sorted.
      type: list
      elements: str
  sample: {role: Administrators, members: ['ad:CORP\Qumulo-Admins', 'local:admin']}
notes:
  description:
    - What the module noticed, such as a role that does not exist yet in check mode, a trustee that does not exist and
      so is no member, or a write whose answer was lost and that the read of the role's members then confirmed.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["role 'Backup-Operators' does not exist yet; an earlier task is expected to create it", "write reconciled after a lost connection"]
status:
  description:
    - The HTTP status of a request the cluster answered with an error, such as a refused member request.
    - After a write of the task, it is the status of the request that failed after it, such as a refused member request
      or a refused read of the role's members, and the task fails with C(changed) true.
    - After a write whose answer was lost, it is the status of the failed read of the role's members.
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
  description: V(true) when a membership write was sent and the connection was lost before the cluster answered, and the
    read of the role's members did not show that it took or, after the task's last write, did not show every assignment
    and removal of the task, or failed. The module does not send the lost write again, and does not send the writes the
    task had after it.
  returned: on a failure after such a write
  type: bool
  sample: true
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.auth import RoleMember
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "role": {"type": "str", "required": True},
    "members": {"type": "list", "elements": "str", "required": True},
    "purge": {"type": "bool", "default": False},
    "allow_management_disruption": {"type": "bool", "default": False},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), RoleMember)


if __name__ == "__main__":
    main()
