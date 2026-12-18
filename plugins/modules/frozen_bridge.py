#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: frozen_bridge
short_description: Manage a Frozen bridge, a directory whose files can be archived to the cloud's offline storage
version_added: 0.3.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Creates or deletes one Frozen bridge, a bridge for archiving. It is a directory of the cluster whose files a freeze can
    move to the bucket's archive class. The bridge at O(mount_path) is the one the task describes.
  - >-
    Frozen bridges are a preview feature of Qumulo Core: they may change in later releases, a cluster can create one only
    when its license includes bridges, and they are not yet supported on Cloud Native Qumulo on Azure.
  - Creating or deleting a bridge pauses file access across the cluster briefly.
  - Each AWS create, and its one resend, that passes Qumulo Core's checks puts one small probe object at the archive class,
    which AWS bills for that class's minimum storage duration, so a task bills at most two. Qumulo Core removes the object
    after the probe, or, when the create ran out of time during the probe, at the next Frozen create over the bucket. A
    create that Qumulo Core refuses earlier writes nothing billed.
  - Every field of a bridge is fixed when it is created (G-BRIDGE-FIXED). A task whose options differ from the bridge's
    fails before any write, in check mode too, naming each field with the bridge's value and the task's.
  - A cluster holds bridges only when it is object-backed, such as Cloud Native Qumulo. The module needs Qumulo Core 7.11.0
    or later.
  - A bridge at O(mount_path) that is not a Frozen bridge fails the task under either O(state). Manage it with
    M(qumulo.cluster.object_portal_bridge).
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
      - Required for a Frozen bridge on AWS, together with O(notification_queue_url) and O(archive_class).
      - A versioned bucket that holds no objects, without a path, such as V(https://example-frozen.s3.us-east-1.amazonaws.com/).
        A real run reports Qumulo Core's refusal of a bucket that is not versioned or that holds objects.
      - The option is not hidden, so Ansible logs it with the task's options. Never put a SAS token or user information
        in it. The module refuses a URI with a query, a fragment or a user name, without quoting it.
      - The URI the task gives and the one the cluster stores are compared with the scheme and host in lower case and
        one trailing slash dropped. A virtual-hosted AWS URI therefore matches with or without its trailing slash, and the
        module sends it with the slash. Another spelling of the same bucket, such as a path-style AWS URI, fails the task
        naming the URI the cluster stores.
      - A path after the bucket is refused, and so is a slash after a path-style bucket, since a Frozen bridge covers its
        whole bucket.
      - A bucket that another bridge already uses at another path is refused, naming that bridge.
    type: str
  notification_queue_url:
    description:
      - Required for a Frozen bridge on AWS, together with O(bucket_uri) and O(archive_class).
      - The URL of an SQS queue in the bucket's region that an EventBridge rule feeds with the bucket's events. The module
        refuses a queue in another region.
    type: str
  archive_class:
    description:
      - Required for a Frozen bridge on AWS, together with O(bucket_uri) and O(notification_queue_url).
      - The S3 storage class a freeze puts files in.
      - It has no default, since the class sets a minimum storage charge on every object, 90 days for V(GLACIER) and 180
        for V(DEEP_ARCHIVE).
    type: str
    choices: [GLACIER, DEEP_ARCHIVE]
  allow_archived_metadata_changes:
    description:
      - Whether clients may change a frozen file's metadata, such as its owner, permissions and other attributes.
      - It is fixed when the bridge is created.
    type: bool
    default: false
  allow_data_loss:
    description:
      - Delete the Frozen bridge whatever it holds. Ignored with O(state=present).
      - Without it the module deletes only an empty bridge that has no running job or Frozen delete, through the Frozen
        route. A bridge that holds anything fails the task before the delete, in check mode too, naming the first hold the
        module finds, which is a running Frozen delete, then a running freeze or thaw job, then a file or folder. A running
        Frozen delete is waited for, and the task is run again until the cluster has removed the deleted files' data. A
        running freeze or thaw job is waited for, or canceled with M(qumulo.cluster.frozen_job) and waited for until it
        stops. M(qumulo.cluster.bridge_info) shows jobs and Frozen deletes.
      - With it the module deletes through the object portal route with force, whatever the bridge holds. The delete loses
        every file not yet frozen, with its data, since a Frozen bridge keeps that data only on the cluster. It loses the
        owners, permissions, ACLs, times and other attributes of every frozen file, which the cluster keeps and the bucket
        does not.
      - The delete leaves the frozen files' objects in the bucket, at the archive class and still billed. No new Frozen
        bridge can take them back, since a Frozen create refuses a bucket that holds objects, and reading them needs AWS's
        own restore, outside the cluster. It leaves there too the objects of files deleted earlier that the cluster had not
        yet removed from the bucket.
      - The delete ends a running freeze, thaw or Frozen delete. A freeze can leave objects it wrote in the bucket, and
        restores AWS has already accepted can still complete and be billed. It leaves the bucket, its queue and the
        EventBridge rule as they are, pauses file access across the cluster briefly, and cannot be undone.
      - To delete the files and remove their objects instead, delete them first with M(qumulo.cluster.frozen_delete),
        wait for the delete to finish and for the cluster to remove their data, up to a few hours, then run the task
        without O(allow_data_loss). On AWS that removal leaves each archived object as a noncurrent version, billed until
        a lifecycle rule on the bucket or the account's owner removes it.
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
      - Check mode sends no create and no delete, so it does not pause file access. It fails every refusal that a real run
        makes before its write, the holds of a delete included, except a missing parent of O(mount_path), which it notes,
        since an earlier task may create it. For a delete with O(allow_data_loss) it predicts the forced delete, with a note
        that counts what the bridge holds.
      - Check mode cannot see whether Qumulo Core will accept a Frozen bridge on this cluster; a real run reports Qumulo
        Core's refusal. Among what it cannot see are Qumulo Core's probes of the bucket and the queue, a queue that another
        bridge already uses, the number of bridges the cluster holds, the C(fs_api_file_id_omit_fs_id) tunable, the license
        on Qumulo Core 7.11.0, a freeze, thaw or Frozen delete that is stopping, and files deleted from the bridge, or
        their data, that the cluster is still deleting. A real run reports each as Qumulo Core's message.
  diff_mode:
    support: full
    details:
      - The diff lists the bridge's options, with C(provider), C(restore_days_max) and C(filesystem_uuid), before and after.
        For a create in check mode the C(filesystem_uuid) and C(restore_days_max) are null, since the cluster has not given
        them.
      - When another client made the bridge while a create waited to be sent again after Qumulo Core's answer that it did
        not commit, before and after are that bridge.
  idempotent:
    support: full
    details:
      - A bridge's configuration is fixed when it is created (G-BRIDGE-FIXED). A task that matches the bridge changes
        nothing, and one that differs fails before any write.
      - A bridge that another client made at O(mount_path) while a create waited to be sent again after Qumulo Core's
        answer that it did not commit is the bridge the task finds. It is no change when it matches the task, and the task
        fails with the same refusal, with no change, when it differs.
      - A create or a delete pauses file access across the cluster briefly.
notes:
  - "API: GET /v1/object-portal/bridges/ and GET /v1/frozen/bridges/, joined by filesystem UUID; POST /v1/frozen/bridges/;
    DELETE /v1/frozen/bridges/{filesystem_uuid}; and, only with O(allow_data_loss), DELETE
    /v1/object-portal/bridges/{filesystem_uuid}?force=true. Before a create, GET /v1/cluster/protection/status. From
    Qumulo Core 7.11.1, GET /v1/object-portal/bridge-availability is read before a create on AWS, and in check mode before
    a create. GET /v1/files/{ref}/info/attributes reads O(mount_path) and, before a create, its parent."
  - "Before a delete without O(allow_data_loss), GET /v1/frozen/bridges/{filesystem_uuid}/deletes/ and GET
    /v1/frozen/bridges/{filesystem_uuid}/jobs/ with state=IN_PROGRESS, page after page until one is found, and GET /v1/files/{ref}/entries/ of
    O(mount_path) with limit=1. Before a delete with it, GET /v1/files/{ref}/aggregates/ of O(mount_path) with
    max-entries=0, and the same two lists."
  - Before a create the module refuses a cluster whose protection system is not object-backed. From Qumulo Core 7.11.1 it
    also refuses, for a Frozen bridge on AWS, a license that does not permit READ_WRITE bridges.
  - A bridge's configuration is fixed when it is created (G-BRIDGE-FIXED).
  - Reads need the PORTAL_SPOKE_READ privilege. A create and a delete need PORTAL_SPOKE_WRITE, which of the built-in
    roles only Administrators hold. The reads of files follow the permissions of the paths they read.
  - The create and both deletes run inside their requests, so each is sent with a request timeout of at least 300 seconds,
    which is O(request_timeout) raised to 300 when it is lower.
  - Qumulo Core gives one answer, HTTP 503, to a create that did not commit, because storage for bridges was not ready
    yet or because an AWS Frozen create ran out of time, 180 seconds after Qumulo Core started handling it. Nothing was
    created. The module waits 5 seconds, then 10, 20 and 30, and every 30 seconds after, and after each wait it reads
    the bridges just before it sends the create again. It sends it again unless a bridge is then at O(mount_path) or
    another bridge uses the bucket. A Frozen bridge another client made at O(mount_path) during the wait and deleted
    before the module could read it fails the task with no change, since nothing shows whether it matched the task. When
    the next wait would pass O(retry_timeout), counted from the first send, the task fails with Qumulo Core's message
    and the number of sends. Any other 503 fails the task at once with Qumulo Core's message.
  - A create with the AWS options is sent at most twice in a task, whatever O(retry_timeout) allows, since each send that
    passes Qumulo Core's checks bills one probe object. After the answer to the second send, or when O(retry_timeout) ends
    first, the task fails with Qumulo Core's message and no change, and a note that counts the sends.
  - A lost AWS create is never sent again. The module lists the bridges every 5 seconds for 240 seconds from the loss, also
    after a request timeout and whatever O(retry_timeout) says, since Qumulo Core gives up on an AWS Frozen create 180
    seconds after it starts handling it. A bridge it finds is compared with the create, and a match is reported as changed
    with the note C(write reconciled after a lost connection). A bridge that differs fails the task with RV(maybe_applied)
    true. With no bridge by then the task fails with no change and a message that none was likely made and that Qumulo
    Core's checks may have written and removed a probe object, so a new create bills one more. When the lost send was the
    second, after Qumulo Core's answer that the first did not commit, the failure also carries the note that counts both
    sends.
  - Any other lost create is read back for O(retry_timeout) as in M(qumulo.cluster.object_portal_bridge), and fails with
    RV(maybe_applied) true when no bridge appears or the bridge that did differs.
  - A delete whose answer was lost is read back by listing every 5 seconds until no bridge is at O(mount_path), or until
    O(retry_timeout), counted from the loss, ends. A bridge still listed then fails the task with RV(maybe_applied) true.
    Each delete route's own 404 for no such bridge, when the list then shows none at the path, is a bridge that another
    client had already deleted, so the task reports no change.
  - Qumulo Core's 409 on the Frozen route's delete is passed on with Qumulo Core's message and the ways out. It answers a
    hold that appeared after the reads, a freeze, thaw or Frozen delete that is still stopping, and files deleted from the
    bridge, or their data, that the cluster is still deleting, which usually takes up to a few hours.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
- name: Archive finished projects at /archive
  # The create makes /archive, so nothing may exist there. The bucket must be versioned and hold no objects, and the queue
  # must be in the bucket's region and fed by an EventBridge rule with the bucket's events. The create pauses file access
  # across the cluster briefly, and puts one small probe object at the archive class, which AWS bills for that class's
  # minimum storage duration. A second run finds the bridge as declared and changes nothing.
  qumulo.cluster.frozen_bridge:
    mount_path: /archive
    bucket_uri: "{{ archive_bucket_uri }}"
    notification_queue_url: "{{ archive_queue_url }}"
    archive_class: GLACIER

- name: Preview the archive bridge before creating it
  # With no bridge at the path the diff shows the bridge the create would make, with a null filesystem_uuid and
  # restore_days_max. A bridge that differs from these options fails the task, naming each field, as a real run does.
  # Check mode cannot see Qumulo Core's probes of the bucket and the queue, so a real run reports Qumulo Core's refusal of a
  # bucket that is not versioned or that holds objects.
  qumulo.cluster.frozen_bridge:
    mount_path: /archive
    bucket_uri: "{{ archive_bucket_uri }}"
    notification_queue_url: "{{ archive_queue_url }}"
    archive_class: GLACIER
  check_mode: true
  diff: true
  register: archive_preview

- name: Show whether the archive bridge would be created
  ansible.builtin.debug:
    msg: "the bridge would be created: {{ archive_preview.changed }}"

# The module never changes a bridge, since a Frozen bridge's options are fixed when it is created. To change one, create
# the changed bridge over a new empty bucket, at another path or once the old bridge is gone: a forced delete leaves the
# frozen files' objects in the old bucket, and Qumulo Core refuses a Frozen create over a bucket that holds objects or
# that another bridge uses. To remove the old bridge when it is not empty, delete its files with
# qumulo.cluster.frozen_delete, wait for the cluster to remove their data, and delete the empty bridge as below.
# Deleting a bridge pauses file access across the cluster briefly. Without allow_data_loss the delete works only on an
# empty bridge that runs no freeze or thaw job and no Frozen delete, and a task that finds anything else fails, naming it.
# While the cluster still deletes the data of files that were deleted from the bridge, which takes up to a few hours, Qumulo
# Core refuses the delete with its own message, so a play that deleted files first retries the task.
- name: Remove the empty archive bridge
  qumulo.cluster.frozen_bridge:
    mount_path: /archive
    state: absent
  register: archive_removed
  until: archive_removed is not failed or archive_removed.error_class | default('') != 'frozen_api_conflict_error'
  retries: 24
  delay: 600

# allow_data_loss deletes the bridge whatever it holds. It loses every file not yet frozen, with its data, and the owners,
# permissions and other attributes of every frozen file. It leaves the frozen files' objects in the bucket, at the archive
# class and still billed, where no new Frozen bridge can take them back, and it ends any running freeze, thaw or Frozen
# delete. It cannot be undone. A play that wants the files' objects removed deletes the files first with
# qumulo.cluster.frozen_delete, waits for the delete to finish and for the cluster to remove their data, and then runs
# the task above without allow_data_loss.
- name: Remove the archive bridge whatever it holds, giving up its files
  qumulo.cluster.frozen_bridge:
    mount_path: /archive
    state: absent
    allow_data_loss: true
"""

RETURN = r"""
frozen_bridge:
  description:
    - The Frozen bridge after the task, with the option names above and its C(provider), C(restore_days_max) and C(filesystem_uuid). An empty
      dict after O(state=absent). When another client made the bridge while a create waited to be sent again after Qumulo
      Core's answer that it did not commit, it is that bridge.
    - It is built from a fixed list of keys, so nothing a later release adds to a bridge appears.
  returned: always
  type: dict
  contains:
    mount_path:
      description: The path on the cluster where the Frozen bridge is mounted.
      type: str
    allow_archived_metadata_changes:
      description: Whether clients may change the metadata of a file that is archived.
      type: bool
    provider:
      description: The cloud the Frozen bridge's bucket is on. AWS or AZURE.
      type: str
    bucket_uri:
      description: >-
        The bucket the Frozen bridge covers. In check mode, for a bridge the task would create, it is the URI as the module
        would send it. A virtual-hosted AWS URI keeps its trailing slash.
      type: str
    notification_queue_url:
      description: >-
        The URL of the SQS queue that delivers the bucket's change events. Null when C(provider) is AZURE.
      type: str
    archive_class:
      description: >-
        The S3 storage class a freeze puts files in, V(GLACIER) or V(DEEP_ARCHIVE). Null when C(provider) is AZURE.
      type: str
    restore_days_max:
      description: >-
        The largest number of days a thaw on the Frozen bridge may ask to keep files readable. V(null) in check mode, for a
        bridge the task would create. Null when C(provider) is AZURE.
      type: int
    filesystem_uuid:
      description: The UUID the cluster gave the bridge. V(null) in check mode, for a bridge the task would create.
      type: str
  sample:
    mount_path: /archive
    allow_archived_metadata_changes: false
    provider: AWS
    bucket_uri: https://example-frozen.s3.us-east-1.amazonaws.com/
    notification_queue_url: https://sqs.us-east-1.amazonaws.com/123456789012/example-frozen
    archive_class: GLACIER
    restore_days_max: 365
    filesystem_uuid: 2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e03
notes:
  description:
    - What the module noticed. After a delete, C(file access across the cluster paused while the bridge was deleted). After
      a delete whose answer was lost, this note is added only when the list showed the bridge gone.
    - >-
      After a delete with O(allow_data_loss), before the note above, V(deleted the Frozen bridge at <path> with force: it
      held <files> files and <folders> folders (<bytes> bytes in the bucket\) by its aggregates; jobs <ids> and deletes
      <ids> were in progress. The frozen files' objects, and those of files deleted before whose removal had not finished,
      stay in the bucket). The counts are those the module read before the delete, and each <ids> reads V(none) when
      nothing ran.
    - >-
      In check mode, for a delete with O(allow_data_loss), V(would delete the Frozen bridge at <path> with force: it holds
      <files> files and <folders> folders (<bytes> bytes in the bucket\) by its aggregates; jobs <ids> and deletes <ids>
      are in progress. The frozen files' objects, and those of files deleted before whose removal has not finished, would
      stay in the bucket), with each <ids> reading V(none) when nothing ran.
    - C(write reconciled after a lost connection) when a read showed that a write whose answer was lost took effect.
    - How many times a create was sent again after Qumulo Core answered that it did not commit, as C(Qumulo Core answered
      that the create did not commit, as storage for bridges was not ready or the create ran out of time, so the create
      waited and was sent again <n> time), with C(times) for more than one; not noted when the answer to the last send was
      lost.
    - When an AWS create fails with no change after Qumulo Core's answer that it did not commit, or after a lost answer
      to its second send, C(the create was sent <n> times; each send may have written one probe object at the archive
      class, which AWS bills for the class's minimum storage duration; running the task again sends the create again),
      with C(time) for one send.
    - When another client made the bridge at the path while the create waited to be sent again, C(another client made the
      bridge at <path> while the create waited to be sent again after Qumulo Core's answer; this task did not send the
      create again). The task then reports no change.
    - In check mode, that the parent of O(mount_path) does not exist yet, so an earlier task must create it.
    - In check mode, for some creates, C(check mode cannot see whether Qumulo Core will accept a Frozen bridge on this
      cluster; a real run reports Qumulo Core's refusal).
    - With a failure and C(changed) true, when Qumulo Core answered a create that the bridge it made was deleted before the
      create returned, C(a Frozen bridge was created at <path> and deleted before the create returned).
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
  sample: 409
error_class:
  description: The error class the cluster named for that request, or V(unknown).
  returned: on a failure the cluster answered with an HTTP error
  type: str
  sample: frozen_api_conflict_error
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
    - After a lost create, when the bridge that appeared differs from the create or has no directory at O(mount_path) yet,
      or when a read made to read it back failed. After a lost AWS create it is not set when no bridge appeared within 240
      seconds, since the task then fails with no change. After any other lost create, it is also set when no bridge
      appeared within O(retry_timeout).
    - After a lost delete, when the bridge was still listed when O(retry_timeout) ended, with a message that ends C(reading
      back shows the bridge at <path> still exists), or when a read made to read it back failed.
  returned: on such a failure
  type: bool
  sample: true
expected:
  description: >-
    The values the read after a create had to show, for the options that did not converge. The read is compared on
    O(mount_path) and on every key of RV(frozen_bridge) but C(filesystem_uuid) and C(restore_days_max), so any of them can
    appear, such as O(allow_archived_metadata_changes) at its default. O(bucket_uri) appears as the module sent it.
  returned: on a failure when the read after a create did not converge, also when the create's answer was lost, beside
    RV(maybe_applied)
  type: dict
  sample: {archive_class: GLACIER}
observed:
  description: The values the cluster returned on that read, for the options in RV(expected).
  returned: on a failure when the read after a create did not converge, also when the create's answer was lost, beside
    RV(maybe_applied)
  type: dict
  sample: {archive_class: DEEP_ARCHIVE}
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.bridges import FrozenBridge
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "mount_path": {"type": "str", "required": True},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
    "bucket_uri": {"type": "str"},
    "notification_queue_url": {"type": "str"},
    "archive_class": {"type": "str", "choices": ["GLACIER", "DEEP_ARCHIVE"]},
    "allow_archived_metadata_changes": {"type": "bool", "default": False},
    "allow_data_loss": {"type": "bool", "default": False},
}


def main():
    module = qumulo_module(ARGUMENT_SPEC)
    run_resource(module, FrozenBridge)


if __name__ == "__main__":
    main()
