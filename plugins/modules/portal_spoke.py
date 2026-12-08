#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: portal_spoke
short_description: Propose a spoke portal to a hub cluster, or delete it
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Runs on the spoke cluster. A spoke proposes a portal relationship and its root directories; the hub accepts them with
    M(qumulo.cluster.portal_hub). The C(qumulo.cluster.portal_pair) role pairs both sides in one play.
  - The portal is identified by the pair of cluster UUIDs, this cluster's and O(hub_cluster_uuid), and each root by its
    spoke root path, never by a server id. A cluster has at most one spoke portal to a given hub cluster.
  - Creating the spoke portal and proposing a root cannot be retried safely, so before either the module checks on this
    cluster that each new spoke root does not exist yet and that its parent directory does.
  - With O(state=absent), deletes the spoke portal, which hands its outstanding writes to the hub first.
options:
  hub_cluster_uuid:
    description:
      - UUID of the hub cluster.
      - When O(hub_hosts) reach a cluster with another UUID, the module withdraws the proposal it just made and fails.
    type: str
    required: true
  hub_hosts:
    description:
      - IP addresses of the hub cluster, as this cluster reaches them on the portal port.
      - Needed to create the spoke portal. Changed in place when they differ, compared in any order.
      - Never an FQDN. For a cluster with floating IPs, its floating IPs; for a multi-AZ cluster in AWS, its load
        balancer's IPs; otherwise its node IPs.
    type: list
    elements: dict
    suboptions:
      address:
        description: An IP address of the hub.
        type: str
        required: true
      port:
        description: The hub's portal port.
        type: int
        default: 3713
  type:
    description:
      - The type a new spoke portal is created with.
      - Used only when the spoke portal is created. The hub decides the type of an accepted portal, so change it with
        M(qumulo.cluster.portal_hub); a different value here adds a note and changes nothing.
      - From Qumulo Core 7.11.0 on, M(qumulo.cluster.portal_hub) can pause or suspend an accepted portal, so an existing
        portal can also be V(paused) or V(suspended); Qumulo Core 7.10.3 does not offer them. No value here sets
        either, and a spoke cannot create a portal of either type; the module proposes it V(read_write) or V(read_only),
        and M(qumulo.cluster.portal_hub) sets the other two once it accepts. For an existing paused or suspended
        portal, the note says that the hub sets that type, that M(qumulo.cluster.portal_hub) changes it, and that the
        module leaves it as it is.
    type: str
    choices: [read_write, read_only]
    default: read_write
  roots:
    description:
      - Root directories to propose. A proposed root gives the spoke access to the hub root once the hub authorizes it.
      - The module proposes the roots that the spoke portal lacks. Roots not listed are left as they are.
      - >-
        The module sends the spoke create, or the change of O(hub_hosts), then one proposal for each new root, in spoke
        root path order. A write whose answer is lost stops the ones after it, and the module never sends them after a
        lost write, since a proposal cannot be retried safely (G-PORTAL-ONESHOT). A read-back that does not confirm the
        change fails the task with C(changed) true and RV(maybe_applied), and a message that ends "reading back did not
        confirm it: <why>; not sent after the lost write: propose spoke root <path>[, propose spoke root <path>...];
        run the task again", naming each proposal not sent.
      - A listed spoke root that the spoke reports mapped to another hub root fails before any write, since a root cannot
        be changed in place. The spoke reports a root's hub path only once the hub has, and never on Qumulo Core
        7.10.0.3. Until then the module takes the listed C(hub_root) as matching and changes nothing for that root.
      - Before the path checks, a listed spoke root the portal lacks is refused, in check mode too, when the portal has
        an unlisted root that the spoke still finds by path with the same last path component and the same reported hub
        root, and neither lies directly under C(/). The message names every such root and the ways on. Listing them all
        proposes the new one. Until the spoke reports that hub root, as above, the moved root is not found.
        C(docs/explanation/edges-and-portals.md) has the rest, including how to remove a single root.
    type: list
    elements: dict
    default: []
    suboptions:
      spoke_root:
        description:
          - Absolute path of the spoke root on this cluster. The server creates it, so it must not exist yet, and its
            parent directory must.
        type: str
        required: true
      hub_root:
        description: Absolute path of an existing directory on the hub cluster.
        type: str
        required: true
  state:
    description: Whether the spoke portal exists.
    type: str
    choices: [present, absent]
    default: present
  allow_data_loss:
    description:
      - Allow deleting a spoke portal whose hub is DISCONNECTED. The delete is then forced, and spoke writes that the hub
        has not received are lost; a paused or suspended portal loses none, since the pause or the suspension drained
        the spoke into the hub.
      - Without it, deleting a DISCONNECTED spoke portal fails before any request that changes the cluster.
      - Below Qumulo Core 7.10.3 the module also forces the delete of a spoke portal that reads DEGRADED, as
        M(qumulo.cluster.portal_hub) forces a DEGRADED hub portal there, and the spoke writes the hub has not received
        are lost the same way. Qumulo Core 7.10.0.3 has no DISCONNECTED status, and a spoke that cannot reach its hub
        reads its own portal DEGRADED, where a delete without force fails with HTTP 503, since it needs the hub. A
        reachable spoke in trouble reads DEGRADED too, and the consent forces its delete as well. The module does not
        wait first. Without O(allow_data_loss), and from Qumulo Core 7.10.3 on, the delete of a DEGRADED portal is sent
        without force.
      - Each side reads a pause or a suspension DISCONNECTED for a few seconds as it starts and as it settles. Without
        O(allow_data_loss), with O(wait) and not in check mode, the module waits while a portal that is paused or
        suspended reads DISCONNECTED, for the grace that O(qumulo.cluster.portal_hub#module:allow_data_loss) describes
        (O(wait_timeout) if that is shorter, and up to O(wait_timeout) for a record that is DELETING), and deletes it
        without force if it stops. If it still reads DISCONNECTED, the module fails before any change, saying that the
        hub may be lost and how many seconds it waited, and that the pause or the suspension drained the spoke into the
        hub, so a forced delete loses no spoke writes. Without O(wait), or in check mode, it fails at once. The wait
        keys on the type the portal reads. A portal still PAUSING or SUSPENDING from read-write reads V(read_only)
        within seconds of the change while the link is up, so one that reads DISCONNECTED is refused at once, as any
        DISCONNECTED portal is.
      - In that wait only polls that read the portal count toward the grace, as
        O(qumulo.cluster.portal_hub#module:allow_data_loss) says. A wait whose last poll read nothing when it ran out
        fails with "the spoke portal to hub <uuid> is not answering (<last failure>) after <N>s", or "is not ready (<last
        failure>) after <N>s" when that poll was answered, with a 5xx or not by Qumulo Core, with C(changed) false.
        C(docs/reference/troubleshooting.md) says what the parentheses hold.
    type: bool
    default: false
  wait:
    description:
      - With O(state=absent), wait until the spoke portal is gone. A wait whose last poll at O(wait_timeout) read
        nothing, because the cluster did not answer, or answered with a 5xx or not as Qumulo Core does, fails as "the
        spoke portal to hub <uuid> is not answering (<last failure>) after <N>s", or "is not ready (<last failure>)
        after <N>s" when that poll was answered, with a 5xx or not by Qumulo Core, with C(changed) true, since the
        delete was sent, and not on the state of an earlier read. C(docs/reference/troubleshooting.md) says what the
        parentheses hold.
    type: bool
    default: true
  wait_timeout:
    description:
      - Seconds to wait for a delete that a portal transition blocks, and for the spoke portal to be gone.
    type: int
    default: 600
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
    support: partial
    details:
      - Creating the spoke portal and proposing a root cannot be retried safely (G-PORTAL-ONESHOT). The module lists and
        matches first and checks the spoke root before either.
      - Spoke portals carry no ETag, so a concurrent change between the read and a write goes undetected (G-PORTAL-ETAG).
notes:
  - "API: GET and POST /v2/portal/spokes/, PATCH and DELETE /v2/portal/spokes/{id}, POST /v2/portal/spokes/{id}/roots/,
    GET /v1/files/{ref}/info/attributes."
  - Idempotency gaps G-PORTAL-ONESHOT and G-PORTAL-ETAG apply.
  - A PATCH that repeats the stored value still rewrites the record and re-runs its connectivity checks (QUIRK-005), so
    the module sends O(hub_hosts) only when they differ.
  - A delete that a portal transition blocks, such as a drain in progress, is retried until O(wait_timeout).
"""

EXAMPLES = r"""
# These tasks carry no connection options, except where a task names another cluster. Each takes them from the play
# host's qumulo_* variables or, under a module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from
# that header; for a host with none of the variables, from the QUMULO_* environment variables.
- name: Propose a read-write portal to the hub, with one root
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    hub_hosts:
      - address: 10.0.0.10
      - address: 10.0.0.11
    roots:
      - spoke_root: /hub-data
        hub_root: /data

- name: Propose a second root, leaving the first as it is
  # The spoke root must not exist yet, and its parent must.
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    roots:
      - spoke_root: /hub-archive
        hub_root: /archive

- name: Reach the hub at its replacement nodes
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    hub_hosts:
      - address: 10.0.0.12
      - address: 10.0.0.13

- name: Preview the portal from the inventory
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    hub_hosts: "{{ hostvars['hub01'].qumulo_portal_hosts }}"
    type: read_only
    roots: "{{ qumulo_portal.roots }}"
  check_mode: true
  diff: true
  register: spoke_preview

- name: Show what the module noted, such as a type only the hub can change
  ansible.builtin.debug:
    var: spoke_preview.notes
  when: spoke_preview.notes is defined

- name: Drain the portal on the hub, which decides its type
  # Set the portal to read_only on the hub before deleting the spoke portal. On a hub below Qumulo Core 7.10.3 this
  # task fails before any write.
  qumulo.cluster.portal_hub:
    api_host: hub01.example.com
    api_password: "{{ vault_hub01_admin_password }}"
    expected_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    spoke_cluster_uuid: "{{ qumulo_cluster_uuid }}"
    type: read_only

- name: Delete the spoke portal after the hub drained it
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    state: absent

- name: Delete the spoke portal and return without waiting for it to be gone
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ hostvars['hub01'].qumulo_cluster_uuid }}"
    state: absent
    wait: false

- name: Force the delete of the portal to a hub that no longer answers
  # Writes the hub has not received are lost.
  qumulo.cluster.portal_spoke:
    hub_cluster_uuid: "{{ old_hub_cluster_uuid }}"
    state: absent
    allow_data_loss: true
"""

RETURN = r"""
portal:
  description:
    - The spoke portal after the task, empty after a delete. M(qumulo.cluster.portal_info) reports hubs and spokes in this shape.
    - In check mode, the portal the task would create holds only the options.
  returned: always
  type: dict
  contains:
    hub_cluster_uuid:
      description: UUID of the hub cluster.
      type: str
    spoke_cluster_uuid:
      description: UUID of this cluster.
      type: str
    hub_hosts:
      description: Where this cluster reaches the hub, each with C(address) and C(port).
      type: list
      elements: dict
    spoke_hosts:
      description: Always V(null) on a spoke, which does not record where the hub reaches it.
      type: list
      elements: dict
    type:
      description: >-
        V(read_write) or V(read_only), and from Qumulo Core 7.11.0 on V(paused) or V(suspended), which
        M(qumulo.cluster.portal_hub) sets on an accepted portal. Under the spoke root of a paused or suspended
        portal, listing or creating answers HTTP 403 C(fs_unavailable_error); a suspended portal reads V(INACTIVE) until
        its type is changed back. O(type) sets neither, and a spoke portal cannot be created with either.
      type: str
    state:
      description: >-
        V(PENDING) until the hub accepts the portal, then V(ACCEPTED), or a transition state: V(QUIESCING), V(PAUSING),
        V(DELETING), and from Qumulo Core 7.11.0 on V(SUSPENDING). The API of Qumulo Core 7.10.0.3 documents neither
        V(QUIESCING) nor V(PAUSING).
      type: str
    status:
      description: >-
        V(ACTIVE), V(INACTIVE), V(DEGRADED) or V(DISCONNECTED). The API of Qumulo Core 7.10.0.3 does not document
        V(DISCONNECTED).
      type: str
    roots:
      description: >-
        Each root with C(spoke_root), C(hub_root) and C(authorized). C(hub_root) is V(null) until the hub reports its
        path, and stays V(null) on Qumulo Core 7.10.0.3, whose spoke API carries no hub path for a root. In check mode,
        a root the task would propose holds the listed C(hub_root). C(spoke_root) is V(null) when the root's directory on
        this cluster no longer exists.
      type: list
      elements: dict
  sample:
    hub_cluster_uuid: 4b3c802f-8201-42b7-bb41-28f562cd8dfd
    spoke_cluster_uuid: 625d63a2-9663-4b0e-9d45-ec119a5a9a49
    hub_hosts: [{address: 10.0.0.10, port: 3713}]
    spoke_hosts: null
    type: read_write
    state: ACCEPTED
    status: ACTIVE
    roots: [{spoke_root: /hub-data, hub_root: /data, authorized: true}]
notes:
  description: What the module noticed but did not change, such as a O(type) that differs from the accepted portal's.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["the hub decides the type of this portal, read_write; change it to read_only with qumulo.cluster.portal_hub"]
maybe_applied:
  description: V(true) when a write was sent and the connection was lost before the cluster answered, or a gateway answered with HTTP 502 or 504, and
    reading the portal back did not confirm it or failed. The task fails with C(changed) true.
  returned: on a failure after such a write
  type: bool
  sample: true
expected:
  description: >-
    The values the read-back had to show, for the options that did not converge. The read-back compares
    O(hub_cluster_uuid), O(hub_hosts) when the task sets it, and the roots that O(roots) lists; the read must hold each
    of those roots and may hold others. After a create it compares every option the create set, which can include
    defaults the task left unset.
  returned: on a failure when the read-back after a write did not converge, also when the write's answer was lost, beside
    RV(maybe_applied)
  type: dict
  sample: {hub_hosts: [{address: 10.0.0.12, port: 3713}, {address: 10.0.0.13, port: 3713}]}
observed:
  description: What the cluster read back for the keys of RV(expected).
  returned: on a failure when the read-back after a write did not converge, also when the write's answer was lost, beside
    RV(maybe_applied)
  type: dict
  sample: {hub_hosts: [{address: 10.0.0.10, port: 3713}]}
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource
from ansible_collections.qumulo.cluster.plugins.module_utils.portal import PortalSpoke

HOST = {"address": {"type": "str", "required": True}, "port": {"type": "int", "default": 3713}}
ROOT = {"spoke_root": {"type": "str", "required": True}, "hub_root": {"type": "str", "required": True}}
ARGUMENT_SPEC = {
    "hub_cluster_uuid": {"type": "str", "required": True},
    "hub_hosts": {"type": "list", "elements": "dict", "options": HOST},
    "type": {"type": "str", "choices": ["read_write", "read_only"], "default": "read_write"},
    "roots": {"type": "list", "elements": "dict", "options": ROOT, "default": []},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
    "allow_data_loss": {"type": "bool", "default": False},
    "wait": {"type": "bool", "default": True},
    "wait_timeout": {"type": "int", "default": 600},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), PortalSpoke)


if __name__ == "__main__":
    main()
