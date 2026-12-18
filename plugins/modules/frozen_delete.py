#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: frozen_delete
short_description: Start, cancel or remove a Frozen delete, which deletes files and folders on a Frozen bridge
version_added: 0.3.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Manages the Frozen deletes of a Frozen bridge, which delete files and folders from it. With O(state=started) the
    module starts one Frozen delete over the paths of O(paths) that are not done. With O(state=canceled) it cancels the
    running deletes the task names. With O(state=absent) it removes the records of the ended deletes the task names, and
    deletes no file.
  - >-
    Frozen bridges are a preview feature of Qumulo Core: they may change in later releases, a cluster can create one
    only when its license includes bridges, and they are not yet supported on Cloud Native Qumulo on Azure.
  - A Frozen delete removes the files and folders at O(paths) and everything under them, whether their data is online or
    archived, without checking file permissions. It cannot be undone. A file created in a folder the delete is still
    emptying is deleted too, and a cancel does not bring back what the delete already removed.
  - A delete follows each file and folder it covers from the moment it starts. One renamed or moved after the start is
    still deleted where it now lies, and something made at its old path afterwards is not. Cancel the delete to keep it.
  - Qumulo Core starts no delete over files a freeze or thaw, which M(qumulo.cluster.frozen_job) starts and cancels, is
    working on, and no freeze or thaw over a delete's paths until the delete ends. A delete removes a file that a
    canceled or failed freeze left short of its goal, though an upload of that freeze may still reach the bucket, and
    such an object stays there, still billed.
  - The cluster removes deleted files' objects from the bucket later, by default within about an hour and sometimes a
    few hours, and for a file a client holds open only after its last close. Until then
    M(qumulo.cluster.frozen_bridge) cannot delete the bridge without
    O(qumulo.cluster.frozen_bridge#module:allow_data_loss).
  - On AWS the removal leaves each archived object in the bucket as a noncurrent version, still billed at its archive
    class until a lifecycle rule on the bucket or the account's owner removes it. AWS bills GLACIER for at least 90 days
    and DEEP_ARCHIVE for at least 180, however soon the file is deleted.
  - A path is done, and a start sends nothing for it, when nothing exists there, when a running delete covers it, or,
    with O(reuse_existing=true), when a finished delete covers it. A canceled or failed delete does not count, so a
    rerun deletes what remains. A delete covers a path that is one of its paths or lies under one.
  - A finished delete keeps counting while its record stands, so a path made again after it is not deleted unless
    O(reuse_existing=false). Removing a finished delete's record, with O(state=absent), makes every task over those
    paths with O(reuse_existing=true) delete what is there on its next run. Named by O(paths), V(absent) removes the
    records of the deletes other tasks started too.
  - >-
    Qumulo Core deletes whatever is at each path when the start arrives. The module compares each path's file ID at its
    first read with the ID it reads just before each send of the start, the first and any resend. When they differ,
    something replaced the path while the task read it, and the task fails with nothing deleted: before any write, in
    check mode too, or, before a resend, with no resend. The module cannot see a replacement in the moment between its
    last read and the send.
  - The counts in RV(estimate) come from the aggregates Qumulo Core keeps for each path, a file or a folder, which can
    trail very recent changes. They describe what the module read.
  - The module needs Qumulo Core 7.11.0 or later.
options:
  state:
    description:
      - V(started) starts one Frozen delete over the paths of O(paths) that are not done.
      - V(canceled) cancels the running deletes that O(paths) or O(delete_id) names. It needs no O(allow_data_loss),
        since a cancel stops deleting. A delete that already ended is no change. One that FINISHED or FAILED gets a
        note naming its state.
      - V(absent) removes the records of the ended deletes that O(paths) or O(delete_id) names, and deletes no file. A
        matching delete that is still running fails the task before any record is removed; cancel it first.
    type: str
    choices: [started, canceled, absent]
    default: started
  paths:
    description:
      - One to 256 cluster paths on one Frozen bridge. None may be given twice, lie under another path in the list, or
        lie on a different Frozen bridge from the others. Required for V(started).
      - For V(started), no path is the bridge's own path, since a Frozen delete cannot cover the whole bridge; the
        refusal points to M(qumulo.cluster.frozen_bridge) with
        O(qumulo.cluster.frozen_bridge#module:allow_data_loss), and each path is at most 2008 bytes long from the
        bridge's root, counted without its leading slash.
      - For V(started), a path on no Frozen bridge where nothing exists counts as gone, which is how a rerun after the
        bridge's own delete reports no change. Where something exists, the task fails.
      - For V(canceled) and V(absent), an alternative to O(delete_id). A delete matches when each of its paths is one of
        these paths or lies under one, so a delete started over the rest of a task's paths still matches that task, and
        a delete over more than the task names does not. A path on no Frozen bridge is no change, with a note.
      - Excludes O(delete_id).
    type: list
    elements: str
  mount_path:
    description:
      - The Frozen bridge's directory, an absolute path.
      - Required with O(delete_id), since each Frozen bridge numbers its own deletes.
      - With O(paths), a path on a Frozen bridge other than the one at this path fails the task; a path on no Frozen
        bridge is handled as O(paths) says. For V(canceled) and V(absent), a O(mount_path) where no Frozen bridge lies
        is no change, with a note.
    type: str
  delete_id:
    description:
      - The ID of one delete, as a string, such as RV(delete.id). It is compared as a number.
      - For V(canceled) and V(absent) only, with O(mount_path). A bridge that lists no delete of that ID is no change,
        with a note.
      - Excludes O(paths).
    type: str
  reuse_existing:
    description:
      - Whether a finished delete that covers a path counts as done, for V(started).
      - With V(true), a standing task never deletes what was made again at its paths while the finished delete's record
        stands; a note names each such path. With V(false), only a running delete counts, and each run deletes what is
        at the paths that no running delete covers.
    type: bool
    default: true
  allow_data_loss:
    description:
      - The consent that every V(started) task needs. Without it the task fails before any request, in check mode too.
      - Ignored for V(canceled) and V(absent).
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
      - Check mode makes every read and every refusal that a real run makes before its first write, and sends no write.
        For V(started) it predicts RV(delete), with C(id) and C(state) null and C(paths) the paths it would send, and
        RV(estimate). For V(canceled) and V(absent) it predicts each cancel or removal.
      - Check mode also refuses a path replaced while the task read it, and a path whose aggregates read answers
        fs_not_a_directory_error, with the messages the notes quote.
      - Check mode cannot see a canceled or failed freeze or thaw that is still stopping, a job's or a delete's root
        that was renamed since it started, or a path made or deleted between the check and the run. A real run passes on
        Qumulo Core's 409 when it sends a start that a stopping job blocks, or that a renamed root makes Qumulo Core
        refuse.
      - A path made again at a running delete's path reads as covered by that delete, in check mode and in a real run.
  diff_mode:
    support: full
    details:
      - For V(started), before holds C(present) with the paths to delete and after holds C(present) with an empty list.
        Both hold an empty list when nothing is to be deleted.
      - For V(canceled), each delete's ID maps from the state V(IN_PROGRESS) to the state V(CANCELED).
      - For V(absent), each delete's ID maps from the delete's record to an empty dict.
  idempotent:
    support: partial
    details:
      - A path that is gone, or that a running delete covers, or that a finished delete covers with
        O(reuse_existing=true), counts as done, so a rerun starts nothing and reports no change (G-ACTIONS).
      - A second client that starts a delete over the same paths between this task's list of the deletes and its start
        is not seen, since Qumulo Core runs both deletes beside each other.
notes:
  - "API: GET /v1/frozen/bridges/; GET /v1/files/{ref}/info/attributes; GET /v1/files/{ref}/aggregates/; GET and POST
    /v1/frozen/bridges/{filesystem_uuid}/deletes/; GET /v1/frozen/bridges/{filesystem_uuid}/jobs/; GET and DELETE
    /v1/frozen/bridges/{filesystem_uuid}/deletes/{id}; POST /v1/frozen/bridges/{filesystem_uuid}/deletes/{id}/cancel."
  - "Registers: G-ACTIONS."
  - A start needs the FS_DELETE_TREE_WRITE and PORTAL_SPOKE_WRITE privileges, which of the built-in roles only
    Administrators hold together. A cancel and a removal need PORTAL_SPOKE_WRITE, and the lists of bridges, deletes and
    jobs need PORTAL_SPOKE_READ. The reads of a path's attributes and aggregates carry no privilege of their own and
    follow the path's file permissions, which FILE_READ_ACCESS or FILE_FULL_ACCESS reads past. Among the built-in roles,
    Administrators hold both, and Data-Administrators hold FILE_FULL_ACCESS.
  - Below Qumulo Core 7.11.0 the module refuses before any request but the version read.
  - A start is sent over the paths that are not done, and the module reads the delete back by its ID. Before it, the
    module refuses, in check mode too, a running freeze or thaw any of whose paths is equal to, under or above a path to
    delete, unless that path lies at or under one of the job's excluded paths, as Qumulo Core refuses the start.
  - A start whose answer was lost is never sent again. The module lists the bridge's deletes until one with a higher ID
    than any listed before the start, over the same paths, appears, or until O(retry_timeout), counted from the loss,
    ends. A delete it finds is reported as changed with the note C(write reconciled after a lost connection). When
    several appear, the newest is reported and a warning names the others. When none appears the task fails with
    RV(maybe_applied) true, and the message tells you to run the task again.
  - >-
    The message for a start whose answer was lost and found no delete is C(the delete's start answer was lost, and no
    new Frozen delete over these paths was listed within retry_timeout; the start may not have reached the cluster. Run
    the task again: it lists first, and starts no delete over paths that are gone or that a running delete covers).
  - >-
    The message for a start refused because a path was replaced while the task read it is C(<path> was replaced while
    this task read it: its first read found file ID <first>, and its last read before the start found file ID <last>.
    Nothing was deleted; look at what is at <path> now and run the task again).
  - >-
    The message for a start refused because a path's aggregates read answered fs_not_a_directory_error is C(<path>
    could not be read as its first read found it: its aggregates read answered fs_not_a_directory_error, so something
    at or above it may have changed while this task read it. Nothing was deleted; look at what is at <path> now and run
    the task again).
  - A start answered 404 for a bridge that Qumulo Core does not serve yet, as just after the bridge's create, is sent
    again every 5 seconds within O(retry_timeout), each time after the paths are read again, a path found gone left
    out. A start that Qumulo Core answers 400 because a path was gone by the
    time it arrived is sent once more, over the paths still not done (the re-read also drops paths that a delete now
    covers), or reports no change when none are left. Qumulo Core answers both before it starts anything, so neither can
    start a second delete. A removal answered 409 because Qumulo Core is still ending a stopped delete is sent again
    every 5 seconds within O(retry_timeout).
  - Any other 400, a 409 such as a freeze or thaw that is still stopping, and a 403 are passed on with Qumulo Core's
    message and no change. A cancel answered 409 is read back by the delete's ID, and is no change when the delete
    ended, or Qumulo Core's 409 when it did not. A lost cancel is sent again, since Qumulo Core answers 200 for a delete
    already canceled. A lost removal is read back by listing, until the record is gone or O(retry_timeout) ends.
  - A failure after an earlier write of the task carries C(changed) true and ends with what the task had already done,
    such as C(this task had already canceled Frozen delete 11).
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
- name: Preview what a delete of the project's folder would remove
  # Check mode makes the reads and refusals of a real run, including the refusal of a start without allow_data_loss, and
  # sends nothing. The diff lists the paths it would send.
  qumulo.cluster.frozen_delete:
    paths: [/archive/projects/2019]
    allow_data_loss: true
  check_mode: true
  diff: true
  register: project_preview

- name: Show how many files the delete would remove
  ansible.builtin.debug:
    msg: "the delete would remove {{ project_preview.estimate.files }} files"
  when: project_preview.estimate is not none

- name: Delete a finished project from a Frozen bridge, its archived files included
  # The delete removes the folder and everything under it, whether the data is online or archived, without checking file
  # permissions, and it cannot be undone, so every start needs allow_data_loss. The task starts the delete and returns;
  # the delete runs on the cluster. A run while the delete runs, or after it finished, starts nothing and reports no
  # change.
  qumulo.cluster.frozen_delete:
    paths: [/archive/projects/2019]
    allow_data_loss: true
  register: project_delete

- name: Stop the project's delete before it removes more
  # An alternative to the wait below, run only when the play sets stop_project_delete: it stops the delete the first
  # task started or found running. A cancel does not bring back what the delete already removed, and it needs no
  # allow_data_loss. A delete that already ended is no change, and one that finished or failed gets a note naming its
  # state.
  qumulo.cluster.frozen_delete:
    state: canceled
    mount_path: /archive
    delete_id: "{{ project_delete.delete.id }}"
  when: project_delete.delete.id is defined and stop_project_delete | default(false) | bool

- name: Wait for the project's delete to end
  # Run only when the start made a delete or found one running, so a rerun after the bridge is gone passes. The delete
  # can end FAILED or CANCELED; read its state and failure_message from project_delete_state.
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_deletes]
    mount_path: /archive
    job_id: "{{ project_delete.delete.id }}"
  register: project_delete_state
  until: project_delete_state.bridges.frozen_deletes[0].state != 'IN_PROGRESS'
  retries: 120
  delay: 30
  when: project_delete.changed or (project_delete.delete.state | default('')) == 'IN_PROGRESS'

- name: Remove the record of the project's ended delete
  # This removes the record of the delete that ended, which the wait above saw, and deletes no file. A canceled or
  # failed delete already counts for no path; a finished delete's record keeps its paths done, so removing it makes
  # every task over those paths with reuse_existing true delete what is there on its next run. A delete that still runs
  # fails the task: cancel it first.
  qumulo.cluster.frozen_delete:
    state: absent
    mount_path: /archive
    delete_id: "{{ project_delete.delete.id }}"
  when: project_delete.delete.id is defined

- name: Empty the archive bridge before removing it
  # A Frozen delete cannot cover the whole bridge, so name its top-level files and folders, up to 256. Files made in
  # them while the delete runs are deleted too. The cluster removes the deleted files' objects from the bucket later.
  qumulo.cluster.frozen_delete:
    paths: [/archive/projects, /archive/notes.txt]
    allow_data_loss: true
  register: archive_emptied

- name: Wait for the emptying delete to end
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_deletes]
    mount_path: /archive
    job_id: "{{ archive_emptied.delete.id }}"
  register: archive_emptied_state
  until: archive_emptied_state.bridges.frozen_deletes[0].state != 'IN_PROGRESS'
  retries: 120
  delay: 30
  when: archive_emptied.changed or (archive_emptied.delete.state | default('')) == 'IN_PROGRESS'

- name: Remove the emptied archive bridge
  # Without allow_data_loss the bridge's delete works only on an empty bridge. While the cluster still removes the
  # deleted files' data, which takes up to a few hours, Qumulo Core refuses the delete, so the task is tried again.
  qumulo.cluster.frozen_bridge:
    mount_path: /archive
    state: absent
  register: archive_removed
  until: archive_removed is not failed or archive_removed.error_class | default('') != 'frozen_api_conflict_error'
  retries: 24
  delay: 600
"""

RETURN = r"""
delete:
  description:
    - The delete the task started. In check mode, the delete it would start, with C(id), C(state) and the other keys but
      C(mount_path) and C(paths) null.
    - When nothing was started, the delete of highest ID that counts for a path, as RV(reused) says. An empty dict when
      nothing was started or counted.
  returned: when O(state=started)
  type: dict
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
    mount_path: /archive
    id: "12"
    paths: [/archive/projects/2019]
    state: IN_PROGRESS
    failure_message: null
    start_time: "2026-12-02T00:00:00Z"
    end_time: null
    files_deleted: 0
    bytes_deleted: 0
reused:
  description: V(true) when nothing was started and RV(delete) is a delete that counts for a path, running or finished.
  returned: when O(state=started)
  type: bool
  sample: false
gone:
  description:
    - The paths of O(paths) where nothing exists, in the task's order, including a path on no Frozen bridge.
    - A path can be gone while RV(reused) is true, when a delete counts for it.
  returned: when O(state=started)
  type: list
  elements: str
  sample: [/archive/projects/2018]
estimate:
  description:
    - What the module read at the paths the delete was started with, summed, from the aggregates Qumulo Core keeps for
      each path, a file or a folder, which can trail very recent changes.
    - V(null) when no path is left to delete, so no start is sent or predicted.
  returned: when O(state=started)
  type: dict
  contains:
    files:
      description: The number of files at or under the paths.
      type: int
    directories:
      description: The number of directories under the paths.
      type: int
    cluster_bytes:
      description: The bytes the paths take on the cluster.
      type: int
    bucket_bytes:
      description: The bytes of the paths' files that objects in the bucket hold, over every tier. V(0) when none do.
      type: int
  sample:
    files: 1204
    directories: 37
    cluster_bytes: 52428800
    bucket_bytes: 1073741824
deletes:
  description:
    - For V(canceled), each matching delete as its cancel left it, or as listed when it was not running or in check mode.
      A delete whose record was removed before the cancel arrived is not in it.
    - For V(absent), each matching delete as listed, before its record was removed.
    - Each has the keys of RV(delete). Empty when nothing matched.
  returned: when O(state=canceled) or O(state=absent)
  type: list
  elements: dict
  sample:
    - mount_path: /archive
      id: "12"
      paths: [/archive/projects/2019]
      state: CANCELED
      failure_message: null
      start_time: "2026-12-02T00:00:00Z"
      end_time: "2026-12-02T00:05:00Z"
      files_deleted: 310
      bytes_deleted: 8388608
notes:
  description:
    - What the module noticed.
    - For V(started), C(nothing exists at <path>, and no Frozen bridge holds it) for a path that is gone and on no Frozen
      bridge.
    - >-
      For V(started), for a path left out of the start, C(<path> is not in the delete: nothing exists there) or
      C(<path> is not in the delete: delete <id>, <state>, covers it).
    - >-
      For V(started) with O(reuse_existing=true), C(<path> exists again after delete <id> FINISHED at <end_time>; the
      module does not delete what was made after a delete over it finished. Set reuse_existing=false, or remove that
      delete's record with state=absent, to delete it).
    - C(write reconciled after a lost connection) when a read showed that a write whose answer was lost took effect.
    - C(Qumulo Core answered that the bridge was not found, as just after its create, so the start was sent again <n>
      times), with C(time) for one resend.
    - >-
      After a start that Qumulo Core answered 400, C(Qumulo Core answered the start 400; read again, <paths> was gone or
      covered by another delete, so the start was sent once more over the rest), or, when that left no path,
      C(Qumulo Core answered the start 400; read again, <paths> was gone or covered by another delete, which left
      nothing to delete).
    - For V(canceled), C(Frozen delete <id> is <state>, so there is nothing to cancel) for a delete that FINISHED or FAILED.
    - For V(canceled) and V(absent), C(no Frozen bridge is at <path>), C(no Frozen bridge holds <path>), C(the bridge at
      <path> lists no delete <id>) and C(no Frozen delete of the bridge at <path> lies within <paths>) when nothing
      matched.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["nothing exists at /archive/projects/2018, and no Frozen bridge holds it"]
status:
  description:
    - The HTTP status of a request answered with an error, by the cluster or by a reverse proxy or a load balancer at
      O(api_host), such as a refused start.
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
    - V(true) when the answer to a start or a removal was lost and reading back did not confirm the outcome. The module
      never sends a start again, and fails with C(changed) true.
    - After a lost start, when no delete over the same paths with a higher ID than any listed before the start appeared
      within O(retry_timeout), or when a read made to read it back failed.
    - After a lost removal, when the bridge still listed the delete's record when O(retry_timeout) ended, or when a read
      made to read it back failed. A lost cancel is sent again, so it sets no key.
  returned: on such a failure
  type: bool
  sample: true
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.bridges import FrozenDelete
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "state": {"type": "str", "choices": ["started", "canceled", "absent"], "default": "started"},
    "paths": {"type": "list", "elements": "str"},
    "mount_path": {"type": "str"},
    "delete_id": {"type": "str"},
    "reuse_existing": {"type": "bool", "default": True},
    "allow_data_loss": {"type": "bool", "default": False},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC, mutually_exclusive=[("delete_id", "paths")]), FrozenDelete)


if __name__ == "__main__":
    main()
