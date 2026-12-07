#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: s3_bucket
short_description: Manage an S3 bucket on a Qumulo cluster
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Creates, changes or removes one S3 bucket, matched by its name.
  - A bucket serves a directory of the file system; its objects are the files under it. Options left unset are not
    managed, so an existing bucket keeps the values it has.
  - The bucket's policy is managed by M(qumulo.cluster.s3_bucket_policy).
options:
  name:
    description: The bucket's name, which follows the S3 rules for bucket names, such as lower case only.
    type: str
    required: true
  state:
    description:
      - Whether the bucket exists.
      - Removing a bucket keeps its directory and every object in it, so a bucket created again at the same path
        serves them again. It removes the bucket's policy.
      - The cluster removes no bucket with an unfinished multipart upload. Without O(allow_data_loss) the module fails
        when the bucket has one, in check mode too.
    type: str
    choices: [present, absent]
    default: present
  path:
    description:
      - Absolute path of the directory the bucket serves. A trailing slash is ignored.
      - Required to create a bucket. Fixed once the bucket exists, so a different path fails (G-S3-PATH).
      - The directory must exist unless O(create_fs_path) is set. In check mode a missing directory is reported as a
        change, with a note.
      - A path in a portal's spoke root fails before any write; serve the bucket from the hub.
      - Several buckets may serve one directory, or nested ones.
    type: str
  create_fs_path:
    description:
      - Create O(path) and the directories above it when they do not exist.
      - Used only when the bucket is created.
    type: bool
    default: false
  versioning:
    description:
      - Whether the bucket keeps every version of an object.
      - A bucket never returns to V(Unversioned) once versioning has been V(Enabled) or V(Suspended), and a locked
        bucket keeps it V(Enabled); the module refuses those changes before any write (G-S3-LOCK).
    type: str
    choices: [Unversioned, Enabled, Suspended]
  object_lock:
    description:
      - Whether objects can be locked against deletion and overwrite.
      - A lock needs versioning V(Enabled); a new bucket with a lock gets it. On an existing bucket, set
        O(versioning=Enabled) with it.
      - A lock can never be removed, so V(false) on a locked bucket fails before any write (G-S3-LOCK).
    type: bool
  default_retention:
    description:
      - How long a locked bucket locks each new object, by default. Needs O(object_lock).
      - An empty dict, V({}), removes the default retention.
      - Otherwise give both O(default_retention.value) and O(default_retention.units); one without the other fails before
        any request.
    type: dict
    suboptions:
      value:
        description: The number of O(default_retention.units), greater than zero.
        type: int
      units:
        description: The unit of O(default_retention.value).
        type: str
        choices: [days, years]
  allow_data_loss:
    description:
      - Abort a bucket's unfinished multipart uploads, which loses them, so that the bucket can be removed.
      - The objects in the bucket's directory are never removed.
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
      - A directory that does not exist yet, because an earlier task creates it, is reported as a change.
  diff_mode:
    support: full
    details:
      - The diff lists the bucket's name, path, versioning, object lock and default retention before and after.
  idempotent:
    support: full
notes:
  - "API: GET and POST /v1/s3/buckets/; PATCH and DELETE /v1/s3/buckets/{name}; GET /v1/s3/buckets/{name}/uploads/ and
    DELETE /v1/s3/buckets/{name}/uploads/{id}; GET /v2/portal/spokes/ and /v1/files/{ref}/info/attributes to check
    O(path)."
  - The module lists every bucket to find one. The bucket routes carry no ETag, so a change another client makes between
    the module's read and its write is overwritten.
  - Unless O(create_fs_path) is set, the module checks that O(path) exists before it creates the bucket (QUIRK-051).
  - The module always sends the default retention with the lock (QUIRK-052).
  - A bucket's directory cannot change (G-S3-PATH), and neither versioning nor a lock can be turned off (G-S3-LOCK).
  - When the bucket the create's POST made lacks the O(versioning) or O(default_retention) the task sets, the module
    sets them with a PATCH. When that PATCH fails, the task fails with C(changed) true and a message that ends with
    C(this task had already created S3 bucket '<name>'). A write whose answer was lost is read back first, and succeeds
    when the read-back shows every option the task sets, and after a create every field the create sent; otherwise it
    fails with RV(maybe_applied) true. After a lost create with a PATCH to follow, the module lists the buckets, and
    when the bucket is listed with the path and the object lock the create sent, it adds the note C(write reconciled
    after a lost connection) and builds the PATCH on that listing, so the PATCH leaves out what another client already
    set and is not sent when nothing is left. A bucket of that name at another path, or with another lock, is not the
    create's. When the list does not show the create, or fails, the PATCH is not sent, and the message names it;
    C(docs/reference/troubleshooting.md) says what to do.
"""

EXAMPLES = r"""
# These tasks take api_host and a credential from module_defaults for group/qumulo.cluster.qumulo.
# An S3 client writes only where the file system lets its user write, so make the directory with its owner and mode.
- name: Make the directory the photo bucket serves, owned by the photo service
  qumulo.cluster.directory:
    path: /data/photos
    owner: local:svc-photos
    mode: "0750"

- name: Serve the photo archive over S3
  qumulo.cluster.s3_bucket:
    name: photos
    path: /data/photos

- name: Serve a new project directory over S3, creating the directory with the cluster's defaults
  qumulo.cluster.s3_bucket:
    name: projects
    path: /data/projects
    create_fs_path: true

- name: Keep every version of the archive, and lock new objects for a year
  qumulo.cluster.s3_bucket:
    name: photos
    versioning: Enabled
    object_lock: true
    default_retention:
      value: 1
      units: years

- name: Stop locking new objects of the archive by default
  qumulo.cluster.s3_bucket:
    name: photos
    default_retention: {}

- name: Preview suspending versioning
  qumulo.cluster.s3_bucket:
    name: scratch
    versioning: Suspended
  check_mode: true
  diff: true
  register: scratch_preview

- name: Show what versioning would change from
  ansible.builtin.debug:
    msg: "versioning is {{ scratch_preview.diff.before.versioning }} and would become Suspended"
  when: scratch_preview.changed

- name: Remove the scratch bucket, keeping its directory and objects
  qumulo.cluster.s3_bucket:
    name: scratch
    state: absent

# Aborting the uploads loses what they held. The bucket's objects stay.
- name: Remove the scratch bucket although it has unfinished multipart uploads
  qumulo.cluster.s3_bucket:
    name: scratch
    state: absent
    allow_data_loss: true

# A bucket's directory cannot change. To move a bucket, move its files to the new directory, then remove the bucket
# and create it again there with the same settings. Its policy goes with it, so set the policy again with
# qumulo.cluster.s3_bucket_policy. Run these two tasks once, then keep only the second in the playbook.
- name: Remove the projects bucket so that it can be created at a new directory
  qumulo.cluster.s3_bucket:
    name: projects
    state: absent

- name: Serve the projects bucket from its new directory
  qumulo.cluster.s3_bucket:
    name: projects
    path: /data/archive/projects
"""

RETURN = r"""
s3_bucket:
  description: The bucket after the task, with the option names above; an empty dict after O(state=absent).
  returned: always
  type: dict
  contains:
    name:
      description: The bucket's name.
      type: str
    path:
      description: The directory the bucket serves.
      type: str
    versioning:
      description: V(Unversioned), V(Enabled) or V(Suspended).
      type: str
      choices: [Unversioned, Enabled, Suspended]
    object_lock:
      description: Whether objects can be locked.
      type: bool
    default_retention:
      description: How long a locked bucket locks each new object, by default; null when there is none.
      type: dict
      contains:
        value:
          description: The number of C(units).
          type: int
        units:
          description: The unit of C(value).
          type: str
  sample:
    name: photos
    path: /data/photos
    versioning: Enabled
    object_lock: true
    default_retention: {value: 1, units: years}
notes:
  description:
    - What the module noticed, such as a directory that does not exist yet in check mode, or that a write was
      reconciled after a lost connection.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["path /data/photos does not exist yet; an earlier task must create it before this one runs"]
status:
  description:
    - The HTTP status of a request the cluster answered with an error, such as a refused PATCH of the bucket.
    - After a create it can be the status of the PATCH that failed after the POST, and the task then fails with
      C(changed) true.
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
  description: True when the connection was lost after a write was sent, and reading back did not confirm the write, so the bucket may have changed.
    The module fails with C(changed) true.
  returned: on such a failure
  type: bool
  sample: true
expected:
  description: >-
    The values the read-back had to show, for the options that did not converge. After a create they include every
    option the create set, which can include defaults the task left unset.
  returned: on a failure when the read-back after a write did not converge, also when the write's answer was lost, beside
    RV(maybe_applied)
  type: dict
observed:
  description: The values the cluster returned on that read-back, for the options in RV(expected).
  returned: on a failure when the read-back after a write did not converge, also when the write's answer was lost, beside
    RV(maybe_applied)
  type: dict
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource
from ansible_collections.qumulo.cluster.plugins.module_utils.s3 import S3Bucket

ARGUMENT_SPEC = {
    "name": {"type": "str", "required": True},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
    "path": {"type": "str"},
    "create_fs_path": {"type": "bool", "default": False},
    "versioning": {"type": "str", "choices": ["Unversioned", "Enabled", "Suspended"]},
    "object_lock": {"type": "bool"},
    "default_retention": {
        "type": "dict",
        "options": {
            "value": {"type": "int"},
            "units": {"type": "str", "choices": ["days", "years"]},
        },
    },
    "allow_data_loss": {"type": "bool", "default": False},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), S3Bucket)


if __name__ == "__main__":
    main()
