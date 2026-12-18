#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: bridge_info
short_description: Read a Qumulo cluster's bridges, its bridge availability, and its Frozen jobs and deletes
version_added: 0.3.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Reads the object portal bridges and Frozen bridges of one cluster, the level of bridges its license permits, and the
    freeze and thaw jobs and the Frozen deletes of its Frozen bridges. It changes nothing.
  - >-
    Bridges are a preview feature of Qumulo Core: they may change in later releases, and a cluster can create one only
    when its license includes bridges or Qumulo has set the cluster up for them.
  - Below Qumulo Core 7.11.0 every requested subset is listed in RV(unavailable_subsets) and the module does not fail.
    On 7.11.0 only V(availability) is listed there, since the route it reads arrives in 7.11.1.
  - A cluster that cannot hold bridges, such as an edge, which is not object-backed, reads empty lists and, from 7.11.1,
    an RV(bridges.availability.level) of V(OFF).
options:
  gather_subset:
    description:
      - The subsets of facts to gather. V(all) gathers every subset.
      - V(all) pages through every Frozen bridge's job and delete records, which stay until removed. A long history is
        cheaper to gather by subset, or limited with O(mount_path) and O(job_id).
    type: list
    elements: str
    choices: [all, object_portal_bridges, frozen_bridges, availability, frozen_jobs, frozen_deletes]
    default: [all]
  mount_path:
    description:
      - Limits V(frozen_jobs) and V(frozen_deletes) to the Frozen bridge at this path. Each is empty when no Frozen
        bridge is there.
      - An absolute path, such as V(/archive). A relative path fails the task with "mount_path '<path>' must be an
        absolute path, such as /data/projects", and a path with an empty, V(.) or V(..) component with "mount_path
        '<path>' has an empty, '.' or '..' component". Both fail when the task gathers V(frozen_jobs) or
        V(frozen_deletes) on Qumulo Core 7.11.0 or later. The other subsets ignore O(mount_path).
    type: str
  job_id:
    description:
      - Limits V(frozen_jobs) to the job of this ID, and V(frozen_deletes) to the delete of this ID, on the Frozen bridge
        at O(mount_path). Each is empty when it has no record of that ID.
      - Jobs and deletes take their IDs from one sequence, so one of the two lists is always empty.
      - Needs O(mount_path).
    type: str
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
  - qumulo.cluster.attributes.info_module
notes:
  - "API: V(object_portal_bridges) GET /v1/object-portal/bridges/; V(frozen_bridges) GET /v1/frozen/bridges/ and GET
    /v1/object-portal/bridges/; V(availability) GET /v1/object-portal/bridge-availability; V(frozen_jobs) GET
    /v1/frozen/bridges/, then GET /v1/frozen/bridges/{filesystem_uuid}/jobs/ for each Frozen bridge, or the one at
    O(mount_path), or GET /v1/frozen/bridges/{filesystem_uuid}/jobs/{id} with O(job_id); V(frozen_deletes) GET
    /v1/frozen/bridges/, then GET /v1/frozen/bridges/{filesystem_uuid}/deletes/ for each Frozen bridge, or the one at
    O(mount_path), or GET /v1/frozen/bridges/{filesystem_uuid}/deletes/{id} with O(job_id)."
  - Every read needs the PORTAL_SPOKE_READ privilege.
"""

EXAMPLES = r"""
# These tasks carry no connection options, except where a task names another cluster. Each takes them from the play
# host's qumulo_* variables or, under a module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from
# that header; for a host with none of the variables, from the QUMULO_* environment variables.
- name: Read every bridge fact of the cluster
  # Below Qumulo Core 7.11.0 each subset is listed under unavailable_subsets and the task does not fail. With a long
  # history of freezes, thaws and deletes, gather the subsets you need, as the next tasks do.
  qumulo.cluster.bridge_info:
  register: bridge_facts

- name: Show the mount path and bucket of each bridge that is not a Frozen bridge
  ansible.builtin.debug:
    msg: "{{ item.mount_path }} reads {{ item.bucket_uri }}"
  loop: "{{ bridge_facts.bridges.object_portal_bridges | default([]) }}"
  loop_control:
    label: "{{ item.mount_path }}"

- name: Read the cluster's Frozen bridges
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_bridges]
  register: frozen_facts

- name: Read what the cluster's license permits
  # The level is "OFF" when the license includes no bridges or the cluster cannot hold them, and READ_ONLY or READ_WRITE
  # otherwise. On Qumulo Core 7.11.0 the availability read is not served: the subset is then listed under
  # unavailable_subsets and bridges has no availability.
  qumulo.cluster.bridge_info:
    gather_subset: [availability]
  register: bridge_availability

- name: Stop when the cluster cannot create a bridge
  ansible.builtin.assert:
    that: bridge_availability.bridges.availability.level != "OFF"
    fail_msg: "This cluster cannot hold bridges, or its license does not include them."
  when: "'availability' in bridge_availability.bridges"

- name: Read the freeze and thaw jobs of the archive bridge
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_jobs]
    mount_path: "{{ archive_mount_path }}"
  register: archive_jobs

- name: Wait for the freeze job to end
  # frozen_job_id is the ID of the job, as the task that started it returned it. job_id reads that job alone instead of
  # paging through the bridge's job history.
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_jobs]
    mount_path: "{{ archive_mount_path }}"
    job_id: "{{ frozen_job_id }}"
  register: freeze_job
  until: >-
    freeze_job.bridges.frozen_jobs | rejectattr('state', 'equalto', 'IN_PROGRESS') | list | length == 1
  retries: 120
  delay: 30

- name: Stop unless the freeze job finished
  ansible.builtin.assert:
    that: freeze_job.bridges.frozen_jobs[0].state == "FINISHED"
    fail_msg: >-
      The freeze job ended {{ freeze_job.bridges.frozen_jobs[0].state }}:
      {{ freeze_job.bridges.frozen_jobs[0].failure_message }}

- name: Read the Frozen deletes of the archive bridge
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_deletes]
    mount_path: "{{ archive_mount_path }}"
  register: archive_deletes

- name: Read the bridges of a cluster, whatever its release
  # A release below 7.11.0 gives an empty bridges and every subset under unavailable_subsets.
  qumulo.cluster.bridge_info:
    api_host: cluster02.example.com
    api_password: "{{ vault_cluster02_admin_password }}"
    expected_cluster_uuid: "{{ hostvars['cluster02'].qumulo_cluster_uuid }}"
  register: cluster02_bridges

- name: Show the subsets that cluster could not read
  ansible.builtin.debug:
    var: cluster02_bridges.unavailable_subsets | default({})
"""

RETURN = r"""
bridges:
  description:
    - The gathered facts. Each key is present only when its subset was gathered and could be read.
    - Every key is built from a fixed list. A cluster's response is never copied, so nothing a later release adds to it
      appears here.
  returned: always
  type: dict
  contains:
    object_portal_bridges:
      description:
        - The cluster's bridges other than Frozen bridges, from the V(object_portal_bridges) subset, sorted by C(mount_path).
        - Frozen bridges are in RV(bridges.frozen_bridges), not here.
      type: list
      elements: dict
      contains:
        mount_path:
          description: The path on the cluster where the bridge is mounted.
          type: str
        bucket_uri:
          description: The bucket URI as the cluster stores it. A virtual-hosted AWS URI keeps its trailing slash.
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
          description: The UUID the cluster gave the bridge.
          type: str
      sample:
        - mount_path: /instruments
          bucket_uri: https://example-bucket.s3.us-east-1.amazonaws.com/
          key_prefix: results/
          delimiter: /
          protocol_access: READ_ONLY
          metadata_import: "OFF"
          key_vault_hostname: null
          notification_queue_url: null
          filesystem_uuid: 2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e01
    frozen_bridges:
      description:
        - The cluster's Frozen bridges, from the V(frozen_bridges) subset, sorted by C(mount_path).
        - A Frozen bridge that the object portal list does not hold, because it was created or deleted between the
          module's two reads, is left out.
      type: list
      elements: dict
      contains:
        mount_path:
          description: The path on the cluster where the Frozen bridge is mounted.
          type: str
        allow_archived_metadata_changes:
          description: Whether the cluster lets a client change the metadata of a file that is archived.
          type: bool
        provider:
          description: The cloud the Frozen bridge's bucket is on. AWS or AZURE.
          type: str
        bucket_uri:
          description: The bucket the Frozen bridge covers.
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
            The largest RV(bridges.frozen_jobs[].restore_days) a thaw on the Frozen bridge may ask for. Null when
            C(provider) is AZURE.
          type: int
        filesystem_uuid:
          description: The UUID the cluster gave the bridge.
          type: str
      sample:
        - mount_path: /archive
          allow_archived_metadata_changes: false
          provider: AWS
          bucket_uri: https://example-frozen.s3.us-east-1.amazonaws.com/
          notification_queue_url: https://sqs.us-east-1.amazonaws.com/123456789012/example-frozen
          archive_class: GLACIER
          restore_days_max: 365
          filesystem_uuid: 2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e03
    availability:
      description:
        - Which bridges the cluster's license permits, from the V(availability) subset. It needs Qumulo Core 7.11.1.
      type: dict
      contains:
        level:
          description:
            - The level of bridges the license permits, V(OFF), V(READ_ONLY) or V(READ_WRITE).
            - V(OFF) on a cluster that cannot hold bridges.
          type: str
        frozen:
          description: >-
            Whether Qumulo Core reports Frozen bridges on this cluster; null when the release does not report it. Qumulo
            Core reports it from 7.11.2.
          type: bool
      sample: {level: READ_WRITE, frozen: null}
    frozen_jobs:
      description:
        - The freeze and thaw jobs of every Frozen bridge, or of the one at O(mount_path), from the V(frozen_jobs) subset.
        - One flat list, sorted by C(mount_path) and then by C(id) as a number, so job 9 comes before job 10.
        - With O(job_id), the one job of that ID, or empty when the bridge holds a delete of that ID or none.
      type: list
      elements: dict
      contains:
        mount_path:
          description: The path of the Frozen bridge the job runs on.
          type: str
        id:
          description: The ID of the job, as a string.
          type: str
        kind:
          description: V(FREEZE) or V(THAW).
          type: str
        paths:
          description: The cluster paths the job works on.
          type: list
          elements: str
        exclude:
          description: The cluster paths the job leaves out.
          type: list
          elements: str
        state:
          description: The state of the job, V(IN_PROGRESS), V(FINISHED), V(CANCELED) or V(FAILED).
          type: str
        priority:
          description: The priority of the job as the cluster reports it, or V(null).
          type: str
        tier:
          description: The online tier a thaw on Azure brings files back to. V(null) for a freeze and for a thaw on AWS.
          type: str
        restore_days:
          description: The days a thaw on AWS keeps the restored copies readable, or V(null).
          type: int
        all_files_started:
          description: Whether the job has started work on every file it covers.
          type: bool
        estimate:
          description:
            - The size the job expects, with the integers C(files), C(cluster_bytes) and C(bucket_bytes).
            - V(null) when the cluster gives no estimate.
          type: dict
        counts:
          description:
            - The work the job has done, as the integers C(files_started), C(bytes_started), C(files_done), C(bytes_done),
              C(files_deleted) and C(bytes_deleted).
          type: dict
        skipped:
          description:
            - The files the job skipped, by reason, as the integers C(symlinks), C(busy), C(already_frozen),
              C(not_frozen), C(key_too_long), C(key_holds_archive), C(changed_while_archived) and
              C(key_holds_online_object).
          type: dict
        failure_message:
          description: The cluster's message for a job that failed, or V(null).
          type: str
        failure_reason:
          description:
            - The reason a job failed, V(CAPACITY_UNAVAILABLE) or V(OTHER), or V(null) for a job that has not failed.
            - A reason this collection does not know reads as V(OTHER).
          type: str
        start_time:
          description: When the job started, as the cluster reports it.
          type: str
        end_time:
          description: When the job ended, or V(null) while it runs.
          type: str
        copies_readable_until:
          description: For a thaw on AWS that has ended, the time until which the restored copies stay readable. V(null) otherwise.
          type: str
      sample:
        - mount_path: /archive
          id: "9"
          kind: FREEZE
          paths: [/archive/projects]
          exclude: []
          state: FINISHED
          priority: null
          tier: null
          restore_days: null
          all_files_started: true
          estimate: {files: 1200, cluster_bytes: 5368709120, bucket_bytes: 0}
          counts: {files_started: 1200, bytes_started: 5368709120, files_done: 1200, bytes_done: 5368709120, files_deleted: 0, bytes_deleted: 0}
          skipped:
            {symlinks: 0, busy: 0, already_frozen: 0, not_frozen: 0, key_too_long: 0, key_holds_archive: 0,
             changed_while_archived: 0, key_holds_online_object: 0}
          failure_message: null
          failure_reason: null
          start_time: "2026-12-01T00:00:00Z"
          end_time: "2026-12-01T00:10:00Z"
          copies_readable_until: null
    frozen_deletes:
      description:
        - The Frozen deletes of every Frozen bridge, or of the one at O(mount_path), from the V(frozen_deletes) subset.
        - One flat list, sorted as RV(bridges.frozen_jobs) is. With O(job_id), the one delete of that ID, or empty when
          the bridge holds a job of that ID or none.
      type: list
      elements: dict
      contains:
        mount_path:
          description: The path of the Frozen bridge the delete runs on.
          type: str
        id:
          description: The ID of the delete, as a string.
          type: str
        paths:
          description: The cluster paths the delete removes.
          type: list
          elements: str
        state:
          description: The state of the delete, V(IN_PROGRESS), V(FINISHED), V(CANCELED) or V(FAILED).
          type: str
        failure_message:
          description: The cluster's message for a delete that failed, or V(null).
          type: str
        start_time:
          description: When the delete started, as the cluster reports it.
          type: str
        end_time:
          description: When the delete ended, or V(null) while it runs.
          type: str
        files_deleted:
          description: The number of files the delete has removed.
          type: int
        bytes_deleted:
          description: The number of bytes the delete has removed.
          type: int
      sample:
        - mount_path: /archive
          id: "11"
          paths: [/archive/projects/2019, /archive/notes.txt]
          state: IN_PROGRESS
          failure_message: null
          start_time: "2026-12-02T00:00:00Z"
          end_time: null
          files_deleted: 2
          bytes_deleted: 20
unavailable_subsets:
  description:
    - Each requested subset this cluster could not read, with the reason.
    - Below Qumulo Core 7.11.0 that is every requested subset, with "reading bridges requires Qumulo Core 7.11.0 or
      later". On 7.11.0 it is V(availability), whose route the release lacks.
  returned: when a gathered subset cannot be read on this cluster
  type: dict
  sample: {availability: "GET /v1/object-portal/bridge-availability failed: HTTP 404 http_not_found_error: ..."}
status:
  description: >-
    The HTTP status of a read answered with an error, by the cluster or by a reverse proxy or a load balancer at
    O(api_host). The collection-wide return keys are listed in C(docs/reference/README.md).
  returned: on a failure the cluster, or a proxy at O(api_host), answered with an HTTP error
  type: int
  sample: 503
error_class:
  description: The error class the cluster named for that read, or V(unknown).
  returned: on a failure the cluster answered with an HTTP error
  type: str
  sample: unknown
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
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.bridges import BRIDGE_INFO_SUBSETS, bridge_info_subsets
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_info

ARGUMENT_SPEC = {
    "gather_subset": {"type": "list", "elements": "str", "choices": ["all", *BRIDGE_INFO_SUBSETS], "default": ["all"]},
    "mount_path": {"type": "str"},
    "job_id": {"type": "str"},
}


def main():
    module = qumulo_module(ARGUMENT_SPEC, required_by={"job_id": "mount_path"})
    run_info(module, "bridges", bridge_info_subsets(module.params["mount_path"], module.params["job_id"]))


if __name__ == "__main__":
    main()
