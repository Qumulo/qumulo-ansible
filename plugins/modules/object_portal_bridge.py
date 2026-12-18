#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: object_portal_bridge
short_description: Manage an object portal bridge, a directory that shows a bucket's objects as files
version_added: 0.3.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Creates or deletes one bridge, a directory of the cluster that shows the objects of an AWS S3 bucket or an Azure Blob
    container as files. The bridge is READ_ONLY or READ_WRITE_EXPORT, and the bridge at O(mount_path) is the one the task
    describes.
  - >-
    Bridges are a preview feature of Qumulo Core: they may change in later releases, and a cluster can create one only
    when its license includes bridges or Qumulo has set the cluster up for them.
  - Creating or deleting a bridge pauses file access across the cluster briefly.
  - Every field of a bridge is fixed when it is created (G-BRIDGE-FIXED). A task that gives another value for a field
    fails before any write, in check mode too, naming each field with the bridge's value and the task's. An option the
    task leaves unset stands for the absence of its field, so a task that leaves out a key prefix, vault or queue that
    the bridge has fails too.
  - Deleting a READ_ONLY bridge loses the owners, permissions and other metadata that were changed on the cluster. The
    data stays in the bucket. Deleting a READ_WRITE_EXPORT bridge needs O(allow_data_loss).
  - A cluster holds bridges only when it is object-backed, such as Cloud Native Qumulo. The module needs Qumulo Core
    7.11.0 or later. Before 7.11.1 it refuses a store that is neither an AWS S3 bucket nor an Azure Blob container, such
    as an S3-compatible endpoint; from 7.11.1 Qumulo Core's own refusal of such a store reaches the task.
  - A Frozen bridge at O(mount_path) fails the task under either O(state). Manage it with M(qumulo.cluster.frozen_bridge).
options:
  mount_path:
    description:
      - The bridge's directory, an absolute path. It is the key the module matches a bridge on.
      - The bridge's create makes the directory, so nothing may exist at the path and its parent must be an existing
        directory. In check mode a missing parent is a note instead, since an earlier task may create it.
      - A bridge cannot be mounted inside another bridge.
    type: str
    required: true
  state:
    description:
      - Whether the bridge exists.
      - V(absent) ignores every option but O(allow_data_loss).
    type: str
    choices: [present, absent]
    default: present
  bucket_uri:
    description:
      - The bucket, and on Azure the container, without a path, such as V(https://example-bucket.s3.us-east-1.amazonaws.com/)
        or V(https://example.blob.core.windows.net/example-container).
      - Required with O(state=present).
      - The option is not hidden, so Ansible logs it with the task's options. Never put a SAS token or user information
        in it. The module refuses a URI with a query, a fragment or a user name, without quoting it.
      - The URI the task gives and the one the cluster stores are compared with the scheme and host in lower case and
        one trailing slash dropped. A virtual-hosted AWS URI therefore matches with or without its trailing slash, and the
        module sends it with the slash. Another spelling of the same bucket, such as a path-style AWS URI, fails the task
        naming the URI the cluster stores.
      - A slash after an Azure container or after a path-style AWS bucket is refused, and so is a path after the bucket;
        put the path in O(key_prefix).
    type: str
  key_prefix:
    description:
      - The key prefix the bridge covers. It is not empty, ends with O(delimiter), and is at most 4096 bytes. It is
        compared exactly, case included.
      - Unset, the bridge covers the whole bucket.
      - Two bridges on one bucket cannot have prefixes that overlap, and a bridge with no prefix overlaps every other
        bridge on its bucket. A create that overlaps another bridge fails, naming it.
    type: str
  delimiter:
    description:
      - The character that separates the keys of the bucket into directories.
      - One character, whose first byte is above 0x20.
    type: str
    default: /
  protocol_access:
    description:
      - The access clients get. With V(READ_ONLY), clients read files and change their permissions and other metadata, not
        their data or names. With V(READ_WRITE_EXPORT), clients change anything.
      - Required with O(state=present).
      - V(READ_WRITE_EXPORT) over an AWS bucket needs O(notification_queue_url).
    type: str
    choices: [READ_ONLY, READ_WRITE_EXPORT]
  metadata_import:
    description:
      - Whether the bridge takes files' metadata from the objects. V(AUTO) takes each file's owner, permissions, ACLs,
        times and DOS attributes from metadata that a file-copy tool stored on its object. V(OFF) reads none, and each file
        takes them from its parent.
      - Required with O(state=present).
      - Quote V("OFF") in YAML. An unquoted OFF is read as false, and the task fails with Ansible's message about the
        choices.
    type: str
    choices: [AUTO, "OFF"]
  key_vault_hostname:
    description:
      - The host name of the key vault of an Azure container, compared without regard to case.
      - Azure only, and required there. It is refused with an AWS bucket, and together with O(notification_queue_url).
    type: str
  notification_queue_url:
    description:
      - The URL of the SQS queue that delivers an AWS bucket's change events.
      - AWS only. It is refused with an Azure container. Required for V(READ_WRITE_EXPORT) on AWS.
      - The queue must be in the bucket's region.
    type: str
  allow_data_loss:
    description:
      - Consent to delete a READ_WRITE_EXPORT bridge, which loses every change clients made on it that is not written back
        to the bucket; without export to the bucket, that is every change. Without it the task fails before any write, in
        check mode too.
      - Ignored with O(state=present). A READ_ONLY bridge's delete needs nothing, and it loses the owners, permissions and
        other metadata that were changed on the cluster. The data stays in the bucket.
    type: bool
    default: false
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
attributes:
  check_mode:
    support: full
    details:
      - Check mode sends no create and no delete, so it does not pause file access. It fails every refusal that a real
        run makes before its write, except a missing parent of O(mount_path), which it notes, since an earlier task may
        create it.
      - Check mode cannot see Qumulo Core's own refusals. Among them are its probes of the bucket, a bucket the cluster
        stores its own data in, a queue that another bridge already uses, the number of bridges the cluster holds, the
        C(fs_api_file_id_omit_fs_id) tunable, from Qumulo Core 7.11.1 a store that is neither an AWS S3 bucket nor an
        Azure Blob container, and, on Qumulo Core 7.11.0 or for an Azure container, the license. A real run reports each
        as Qumulo Core's message.
  diff_mode:
    support: full
    details:
      - The diff lists the bridge's options and its C(filesystem_uuid) before and after. For a create in check mode the
        C(filesystem_uuid) is null, since the cluster has not given one.
      - When another client made the bridge while a create waited for Qumulo Core to prepare storage for bridges, before and
        after are that bridge.
  idempotent:
    support: full
    details:
      - A bridge's configuration is fixed when it is created (G-BRIDGE-FIXED). A task that matches the bridge changes
        nothing, and one that differs fails before any write.
      - A bridge that another client made at O(mount_path) while a create waited for Qumulo Core to prepare storage for
        bridges is the bridge the task finds. It is no change when it matches the task, and the task fails with the same
        refusal, with no change, when it differs.
      - A create or a delete pauses file access across the cluster briefly.
notes:
  - "API: GET and POST /v1/object-portal/bridges/; DELETE /v1/object-portal/bridges/{filesystem_uuid}. Before a create,
    GET /v1/cluster/protection/status, and, from Qumulo Core 7.11.1 for an AWS bucket, GET
    /v1/object-portal/bridge-availability. GET /v1/files/{ref}/info/attributes reads O(mount_path) and, before a
    create, its parent."
  - Before a create the module refuses a cluster whose protection system is not object-backed. From Qumulo Core 7.11.1,
    for an AWS bucket, it also refuses a license that does not include bridges, or that permits only READ_ONLY bridges
    for a READ_WRITE_EXPORT create.
  - A bridge's configuration is fixed when it is created (G-BRIDGE-FIXED).
  - On AWS, Qumulo Core 7.11.0 and 7.11.1 do not check that the bucket exists when they create a bridge with
    O(protocol_access=READ_ONLY), so a wrong bucket name still makes a bridge, over a bucket that does not exist. The
    module adds no check of its own.
  - Reads need the PORTAL_SPOKE_READ privilege. A create and a delete need PORTAL_SPOKE_WRITE, which of the built-in
    roles only Administrators hold.
  - The create and the delete run inside their requests, so each is sent with a request timeout of at least 300 seconds,
    which is O(request_timeout) raised to 300 when it is lower.
  - A create whose answer was lost is never sent again. The module lists the bridges every 5 seconds until a bridge is at
    O(mount_path) or O(retry_timeout), counted from the loss, ends. A bridge it finds is compared with the create, and a
    match is reported as changed with the note C(write reconciled after a lost connection). A bridge that differs, or no
    bridge by then, fails the task with RV(maybe_applied) true, and running the task again reads first and never creates a
    second bridge.
  - When Qumulo Core answers a create that it is still preparing storage for bridges (HTTP 503), nothing was created. The
    module waits 5 seconds, then 10, 20 and 30, and every 30 seconds after, and after each wait it reads the bridges just
    before it sends the create again. When the next wait would pass O(retry_timeout), counted from the first send, the
    task fails with Qumulo Core's message and the number of sends. Any other 503 fails the task at once with Qumulo Core's
    message.
  - A bridge at another path on the task's bucket whose key prefix overlaps the task's, found by the read before a
    resend, fails the task. A bridge at O(mount_path) was made by another client, since that 503 commits nothing, and the
    create is not sent again. When the bridge matches the task, the task reports no change and notes it, and returns that
    bridge, as for a bridge found at the first read. When it differs, the task fails as for any existing bridge that
    differs (G-BRIDGE-FIXED), with no change.
  - A delete whose answer was lost is read back by listing every 5 seconds until no bridge is at O(mount_path), or until
    O(retry_timeout), counted from the loss, ends. A bridge still listed then fails the task with RV(maybe_applied) true
    and a message that reading back shows the bridge at O(mount_path) still exists. A delete answered with 404 for no such
    bridge, when the list then shows none at the path, is a bridge that another client had already deleted, so the task
    reports no change.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
# Quote "OFF" as metadata_import's value, since YAML reads an unquoted OFF as false.
- name: Serve the instruments bucket's results read-only at /data/instruments
  # The create makes /data/instruments, so nothing may exist there, and /data must exist. A second run finds the bridge as
  # declared and changes nothing.
  qumulo.cluster.object_portal_bridge:
    mount_path: /data/instruments
    bucket_uri: "{{ instruments_bucket_uri }}"
    key_prefix: results/
    protocol_access: READ_ONLY
    metadata_import: "OFF"

- name: Serve the incoming bucket at /data/incoming as a writable bridge
  # A writable bridge over an AWS bucket needs the queue that delivers the bucket's change events, in the bucket's region.
  qumulo.cluster.object_portal_bridge:
    mount_path: /data/incoming
    bucket_uri: "{{ incoming_bucket_uri }}"
    notification_queue_url: "{{ incoming_queue_url }}"
    protocol_access: READ_WRITE_EXPORT
    metadata_import: "OFF"

- name: Preview the instruments bridge before creating it
  # With no bridge at the path the diff shows the bridge the create would make, with a null filesystem_uuid. A bridge
  # that differs from these options fails the task, naming each field, as a real run does.
  qumulo.cluster.object_portal_bridge:
    mount_path: /data/instruments
    bucket_uri: "{{ instruments_bucket_uri }}"
    key_prefix: results/
    protocol_access: READ_ONLY
    metadata_import: "OFF"
  check_mode: true
  diff: true
  register: instruments_preview

- name: Show whether the instruments bridge would be created
  ansible.builtin.debug:
    msg: "the bridge would be created: {{ instruments_preview.changed }}"

# The module never changes a bridge. To change one, delete it as below and create it again with the new options.
# Deleting a READ_ONLY bridge loses the owners, permissions and other metadata that were changed on the cluster, and pauses
# file access across the cluster briefly. The data stays in the bucket.
- name: Stop serving the instruments bucket at /data/instruments
  qumulo.cluster.object_portal_bridge:
    mount_path: /data/instruments
    state: absent

# Deleting a writable bridge loses every change clients made on it that is not written back to the bucket; without export
# to the bucket, that is every change.
- name: Remove the incoming bridge, giving up the changes clients made on it
  qumulo.cluster.object_portal_bridge:
    mount_path: /data/incoming
    state: absent
    allow_data_loss: true
"""

RETURN = r"""
bridge:
  description:
    - The bridge after the task, with the option names above and its C(filesystem_uuid). An empty dict after O(state=absent).
      When another client made the bridge while a create waited for Qumulo Core to prepare storage for bridges, it is that
      bridge.
    - It is built from a fixed list of keys, so nothing a later release adds to a bridge appears.
  returned: always
  type: dict
  contains:
    mount_path:
      description: The path on the cluster where the bridge is mounted.
      type: str
    bucket_uri:
      description: >-
        The bucket URI as the cluster stores it, or, in check mode for a bridge the task would create, as the module would
        send it. A virtual-hosted AWS URI keeps its trailing slash.
      type: str
    key_prefix:
      description: The key prefix the bridge covers, or V(null) when it covers the whole bucket.
      type: str
    delimiter:
      description: The delimiter that separates the keys of the bucket into directories.
      type: str
    protocol_access:
      description: The access the bridge gives, V(READ_ONLY) or V(READ_WRITE_EXPORT).
      type: str
    metadata_import:
      description: The bridge's metadata import setting, V(AUTO) or V(OFF).
      type: str
    key_vault_hostname:
      description: The host name of the key vault of an Azure bridge, or V(null).
      type: str
    notification_queue_url:
      description: The URL of the queue that delivers the bucket's change events, or V(null) when the bridge has none.
      type: str
    filesystem_uuid:
      description: The UUID the cluster gave the bridge. V(null) in check mode, for a bridge the task would create.
      type: str
  sample:
    mount_path: /data/instruments
    bucket_uri: https://example-bucket.s3.us-east-1.amazonaws.com/
    key_prefix: results/
    delimiter: /
    protocol_access: READ_ONLY
    metadata_import: "OFF"
    key_vault_hostname: null
    notification_queue_url: null
    filesystem_uuid: 2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e01
notes:
  description:
    - What the module noticed. After a delete, C(file access across the cluster paused while the bridge was deleted). After
      a delete whose answer was lost, this note is added only when the list showed the bridge gone.
    - C(write reconciled after a lost connection) when a read showed that a write whose answer was lost took effect.
    - How many times a create was sent again after Qumulo Core answered that it was still preparing storage for
      bridges, as C(Qumulo Core answered that it was still preparing storage for bridges, so the create waited and was
      sent again <n> time), with C(times) for more than one; not noted when the answer to the last send was lost.
    - When another client made the bridge at the path while the create waited after that 503, C(another client made the
      bridge at <path> while the create waited for the cluster to prepare storage for bridges; this task did not send the
      create again). The task then reports no change.
    - In check mode, that the parent of O(mount_path) does not exist yet, so an earlier task must create it.
    - After a delete that another client had already made, C(another client deleted the bridge at <path> after this task read it).
  returned: when there is something to note
  type: list
  elements: str
  sample: ["file access across the cluster paused while the bridge was deleted"]
status:
  description:
    - The HTTP status of a request answered with an error, by the cluster or by a reverse proxy or a load balancer at
      O(api_host), such as a refused create.
    - After a write whose answer was lost, it is the status of the request that failed after it, usually the read-back.
    - The collection-wide return keys are listed in C(docs/reference/README.md).
  returned: on a failure the cluster, or a proxy at O(api_host), answered with an HTTP error
  type: int
  sample: 400
error_class:
  description: The error class the cluster named for that request, or V(unknown).
  returned: on a failure the cluster answered with an HTTP error
  type: str
  sample: object_bridges_api_bad_request_error
cluster_unanswered:
  description: >-
    V(true) when the cluster did not answer before the retry deadline, which tells a cluster that did not answer from
    one that refused. Poll past it through the P(qumulo.cluster.polled_past#test) test.
  returned: on a failure because the cluster did not answer
  type: bool
  sample: true
cluster_not_ready:
  description: >-
    V(true) when the client took the failure for a cluster that is not ready, as for a gateway's 404 while a node
    restarts, or a name the controller's resolver could not resolve for now. A wait polls on past it, and it tells a
    cluster that is not ready from one that refused. Poll past it through the P(qumulo.cluster.polled_past#test) test.
  returned: on a failure the client takes for a cluster that is not ready
  type: bool
  sample: true
maybe_applied:
  description:
    - V(true) when the connection was lost after a create or a delete was sent, and reading back did not confirm the
      outcome. The module never sends it again, and fails with C(changed) true.
    - After a lost create, when no bridge appeared at O(mount_path) within O(retry_timeout), or when the bridge that did
      differs from the create or has no directory at O(mount_path) yet, or when a read made to read it back failed.
    - After a lost delete, when the bridge was still listed when O(retry_timeout) ended, with a message that ends C(reading
      back shows the bridge at <path> still exists), or when a read made to read it back failed.
  returned: on such a failure
  type: bool
  sample: true
expected:
  description: >-
    The values the read after a create had to show, for the options that did not converge. The read is compared on
    O(mount_path) and every option that sets a field of the bridge, an unset one as null, so any of them can appear, such
    as O(delimiter) at its default. O(bucket_uri) appears as the module sent it.
  returned: on a failure when the read after a create did not converge, also when the create's answer was lost, beside
    RV(maybe_applied)
  type: dict
observed:
  description: The values the cluster returned on that read, for the options in RV(expected).
  returned: on a failure when the read after a create did not converge, also when the create's answer was lost, beside
    RV(maybe_applied)
  type: dict
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.bridges import ObjectPortalBridge
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "mount_path": {"type": "str", "required": True},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
    "bucket_uri": {"type": "str"},
    "key_prefix": {"type": "str", "no_log": False},
    "delimiter": {"type": "str", "default": "/"},
    "protocol_access": {"type": "str", "choices": ["READ_ONLY", "READ_WRITE_EXPORT"]},
    "metadata_import": {"type": "str", "choices": ["AUTO", "OFF"]},
    "key_vault_hostname": {"type": "str", "no_log": False},
    "notification_queue_url": {"type": "str"},
    "allow_data_loss": {"type": "bool", "default": False},
}


def main():
    module = qumulo_module(ARGUMENT_SPEC, required_if=[["state", "present", ["bucket_uri", "protocol_access", "metadata_import"]]])
    run_resource(module, ObjectPortalBridge)


if __name__ == "__main__":
    main()
