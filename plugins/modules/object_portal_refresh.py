#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: object_portal_refresh
short_description: Refresh one file or directory of an object portal bridge from its bucket now
version_added: 0.3.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Brings one file or directory of the bridge at O(mount_path) up to date with its object in the bucket now, rather
    than when the bucket's change notification arrives, creating or updating the file to match the object. It works on
    a bridge that has no notification queue.
  - >-
    Bridges are a preview feature of Qumulo Core: they may change in later releases, and a cluster can create one only
    when its license includes bridges or Qumulo has set the cluster up for them.
  - The bridge is named by O(mount_path). The module sends the bucket URI as the bridge stores it, so the task never
    gives a bucket.
  - A refresh of an object that is no longer in the bucket deletes the file. A refresh of a directory's marker key whose
    object is gone removes the directory only when no file or directory is left under it, and then any parents left
    empty. A file a client changed on the cluster is kept, as long as the bucket still holds the object version the
    file was read from.
  - On a bridge created with C(metadata_import) V(OFF), a refresh changes no metadata, whatever O(mode).
    O(mode=OVERWRITE) discards the owners, permissions, times and DOS attributes changed on the cluster that the object
    carries, and leaves alone those it does not carry. It cannot be undone, and it does so again on every rerun of the
    task.
  - A refresh is an action, not a state. Qumulo Core's answer does not say whether the file changed, so every run
    reports a change (G-ACTIONS).
  - A refresh does not pause file access.
  - The module needs Qumulo Core 7.11.0 or later, on an object-backed cluster, such as Cloud Native Qumulo.
options:
  mount_path:
    description:
      - The bridge's directory, an absolute path. It names the bridge.
      - A path inside a bridge is not a bridge, so the task fails with C(no bridge is at <path>).
    type: str
    required: true
  key:
    description:
      - The object's full name in the bucket, its key prefix included, such as V(results/run-17.csv) for a bridge whose
        key prefix is V(results/).
      - A directory is named by its marker key, which ends with the bridge's delimiter.
      - It must lie under the bridge's key prefix, compared exactly, case included. A bridge with no key prefix covers
        the whole bucket. It is refused when empty.
      - It is refused when it is the key prefix itself, which names the bridge's own directory, and when the delimiter
        follows the key prefix at once, such as V(results//run-17.csv), which names no file or directory. On a bridge
        with no key prefix, that is a key that begins with the delimiter, such as V(/run-17.csv).
    type: str
    required: true
  mode:
    description:
      - How the file's attributes are brought up to date. Either mode brings the file's content up to date with the
        object.
      - V(MERGE) keeps the attributes that were changed on the cluster.
      - V(OVERWRITE) replaces every attribute the object carries with the object's, and cannot be undone.
    type: str
    choices: [MERGE, OVERWRITE]
    default: MERGE
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
attributes:
  check_mode:
    support: full
    details:
      - >-
        Check mode reads the version and the bridges, and fails every refusal that a real run makes before it sends the
        refresh: a release below Qumulo Core 7.11.0, an O(mount_path) that is not absolute or that has an empty, C(.) or
        C(..) component, an empty O(key), no bridge at O(mount_path), and, on a bridge that is not Frozen, an O(key)
        outside the bridge's key prefix, an O(key) that is the key prefix itself, and an O(key) with an empty name right
        after the key prefix. It sends no refresh, and reports the change and the plan.
      - Check mode cannot see Qumulo Core's own refusals, such as its 503 when the bucket refuses or fails the read, and
        its 404 when no bridge serves the bucket. A real run reports each as Qumulo Core's message.
  diff_mode:
    support: full
    details: Before is empty, and after is the plan.
  idempotent:
    support: none
    details:
      - Every run refreshes the file again, and reports a change (G-ACTIONS).
      - Running it again after O(mode=OVERWRITE) discards, once more, the attributes changed on the cluster since.
notes:
  - "API: GET /v1/object-portal/bridges/; POST /v1/object-portal/refresh."
  - "Registers: G-ACTIONS."
  - Reading the bridges needs the PORTAL_SPOKE_READ privilege. A refresh needs PORTAL_SPOKE_WRITE, which of the built-in
    roles only Administrators hold.
  - The refresh runs inside its request, so it is sent with a request timeout of at least 300 seconds, which is
    O(request_timeout) raised to 300 when it is lower.
  - Below Qumulo Core 7.11.0 the module refuses before any request but the version read.
  - Qumulo Core strips the key prefix from O(key) and drops a key that is the key prefix itself or that has an empty
    name right after it, answering 200 having done nothing. The refusals are C(key '<key>' is the bridge's key prefix,
    which names the bridge's own directory; a refresh of it changes nothing) and C(key '<key>' has an empty name where
    the bridge's key prefix ends, so it names no file or directory on the bridge; a refresh of it changes nothing), and
    on a bridge with no key prefix C(key '<key>' begins with the delimiter '<delimiter>', so its first name is empty and
    it names no file or directory on the bridge; a refresh of it changes nothing).
  - A Frozen bridge at O(mount_path) is passed to Qumulo Core, which decides what a refresh there does. None of the
    checks of O(key) against the key prefix applies to it, whatever key prefix it lists.
  - A refresh's answer is lost when the connection drops after it is sent, or when a gateway answers 502 or 504, since
    the gateway may have forwarded it. A lost O(mode=MERGE) refresh is sent once more, since a second MERGE leaves the
    file as the first does. When that send succeeds, RV(notes) holds C(the refresh's answer was lost, so the MERGE
    refresh was sent once more). When it fails in any way (lost again, refused by Qumulo Core, or not answered), the
    task fails with C(changed) and RV(maybe_applied) true, and running it again is safe. When the second send's answer
    was lost too, the message is the client's and ends with C(; this was the MERGE refresh's second send, after the
    first answer was lost too; running the task again is safe). Otherwise it is Qumulo Core's or the client's and ends
    with C(; this was the MERGE refresh's second send, after the first answer was lost, so it may have been applied;
    running the task again is safe).
  - A lost O(mode=OVERWRITE) refresh is never sent again, since running it again would discard attribute edits made
    since. The task fails with RV(maybe_applied) true and the message C(the OVERWRITE refresh may have been applied;
    running it again discards any attribute edit made since).
  - A refresh that Qumulo Core answers with 503, as when the bucket refuses or fails the read, or with 404, as when no
    bridge serves the bucket, such as a bridge deleted after the module read the list, is not sent again. On the first
    send the task fails at once with Qumulo Core's message and no change. On a MERGE's second send it fails as the note
    on a lost O(mode=MERGE) refresh says.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
- name: Bring one result file up to date after a pipeline step rewrote it in the bucket
  # A bridge over an AWS bucket with no notification queue is not told of the change, so this refresh brings the file
  # up to date. MERGE keeps the owners, permissions and times changed on the cluster. Every run reports a change, and a
  # second run refreshes the file again.
  qumulo.cluster.object_portal_refresh:
    mount_path: /data/instruments
    key: results/run-17.csv

- name: Bring a directory's own entry up to date from its marker object
  # A directory is named by its marker key, which ends with the delimiter. The refresh brings the directory's own entry
  # up to date, not the files under it; each file under it needs a refresh of its own. When the marker object is gone
  # from the bucket, the directory is removed only when no file or directory is left under it.
  qumulo.cluster.object_portal_refresh:
    mount_path: /data/instruments
    key: results/2024/

# OVERWRITE replaces every attribute the object carries with the object's, so it discards the owners, permissions, times
# and DOS attributes changed on the cluster that the object carries. It cannot be undone, and a rerun discards them
# again. Only a bridge created with metadata_import AUTO takes attributes from its objects; on one created with OFF,
# OVERWRITE does what MERGE does.
- name: Make the file on the cluster match the object's attributes as well as its data
  qumulo.cluster.object_portal_refresh:
    mount_path: /data/instruments
    key: results/run-17.csv
    mode: OVERWRITE

- name: Preview a refresh of one result file
  # Check mode sends no refresh. It fails when no bridge is at the path or the key is one the bridge refuses, such as a
  # key outside its key prefix, as a real run does, and shows the plan, with the bucket as the bridge stores it.
  qumulo.cluster.object_portal_refresh:
    mount_path: /data/instruments
    key: results/run-17.csv
  check_mode: true
  diff: true
  register: refresh_preview

- name: Show what would be refreshed
  ansible.builtin.debug:
    msg: "{{ refresh_preview.plan.key }} would be refreshed in {{ refresh_preview.plan.mode }} mode"
"""

RETURN = r"""
plan:
  description:
    - What the module does, or in check mode would do.
  returned: always
  type: dict
  contains:
    mount_path:
      description: The path on the cluster where the bridge is mounted.
      type: str
    bucket_uri:
      description: The bucket URI as the cluster stores it for the bridge.
      type: str
    key:
      description: The object's full name in the bucket, as given in O(key).
      type: str
    mode:
      description: The refresh mode, V(MERGE) or V(OVERWRITE).
      type: str
  sample:
    mount_path: /data/instruments
    bucket_uri: https://example-bucket.s3.us-east-1.amazonaws.com/
    key: results/run-17.csv
    mode: MERGE
notes:
  description:
    - C(the refresh's answer was lost, so the MERGE refresh was sent once more) when the first send's answer was lost
      and the second send succeeded.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["the refresh's answer was lost, so the MERGE refresh was sent once more"]
status:
  description:
    - The HTTP status of a request answered with an error, by the cluster or by a reverse proxy or a load balancer at
      O(api_host), such as a refresh answered with 503 or 404.
    - A refresh answered by a gateway with 502 or 504 carries no status, since the module takes it for a lost answer,
      as RV(maybe_applied) says.
    - The collection-wide return keys are listed in C(docs/reference/README.md).
  returned: on a failure the cluster, or a proxy at O(api_host), answered with an HTTP error
  type: int
  sample: 503
error_class:
  description: The error class the cluster named for that request, or V(unknown).
  returned: on a failure the cluster answered with an HTTP error
  type: str
  sample: object_bridges_api_not_found_error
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
    - V(true) when the answer to a refresh was lost, through a dropped connection or a gateway's 502 or 504, and the
      refresh may have been applied. The task fails with C(changed) true.
    - After a lost O(mode=OVERWRITE), which the module never sends again.
    - After a lost O(mode=MERGE) whose second send failed in any way, lost too, refused by Qumulo Core, or not answered
      before O(retry_timeout). Running the task again is safe.
  returned: on such a failure
  type: bool
  sample: true
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.bridges import ObjectPortalRefresh
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "mount_path": {"type": "str", "required": True},
    "key": {"type": "str", "required": True, "no_log": False},
    "mode": {"type": "str", "choices": ["MERGE", "OVERWRITE"], "default": "MERGE"},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), ObjectPortalRefresh)


if __name__ == "__main__":
    main()
