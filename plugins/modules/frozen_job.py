#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: frozen_job
short_description: Start, cancel or remove a freeze or thaw job on a Frozen bridge
version_added: 0.3.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Starts a freeze or a thaw job over paths on one Frozen bridge, or cancels such a job, or removes the record of one
    that has ended. A freeze moves the files under the paths to the bridge's archive storage, and a thaw brings them
    back online. M(qumulo.cluster.frozen_bridge) creates the bridge.
  - >-
    Frozen bridges are a preview feature of Qumulo Core: they may change in later releases, a cluster can create one
    only when its license includes bridges, and they are not yet supported on Cloud Native Qumulo on Azure.
  - A job is an action, not a state. Each start makes a new job, so with O(reuse_existing), which is on by default, a
    matching job counts as done and no job starts (G-ACTIONS).
  - Nothing waits. The module returns the job it started or found, as soon as Qumulo Core has accepted it. A play waits
    for the job to end with M(qumulo.cluster.bridge_info), gathering V(frozen_jobs) for the job's C(mount_path) and
    C(id), and the task's C(until).
  - A canceled freeze leaves the files it has already archived frozen. A canceled thaw keeps paying for the files whose
    restore the cloud provider had already accepted.
  - Every thaw is billed per retrieval, and a thaw with O(priority=HIGH) at a much higher price. On AWS the
    O(restore_days) are billed per day, for each file's restored copy. A thaw on AWS run again extends each copy to
    O(restore_days) from now, and bills that again.
  - A cluster holds Frozen bridges only when it is object-backed, such as Cloud Native Qumulo. The module needs Qumulo
    Core 7.11.0 or later.
options:
  state:
    description:
      - V(started) starts the job that O(kind) and O(paths) describe, or returns a matching job that counts as done.
      - V(canceled) cancels each running job that O(job_id), or O(kind) and O(paths), names. A job that has ended, that
        the bridge does not list, or that is named by a mount path that holds no Frozen bridge, or by paths none of
        which lies on one, is no change.
      - V(absent) removes the record of each ended job that O(job_id), or O(kind) and O(paths), names. It deletes no
        file and undoes no job. A job that is still running is refused, so cancel it first. A job the bridge does not
        list, or that is named where no Frozen bridge is, as for a cancel, is no change.
    type: str
    choices: [started, canceled, absent]
    default: started
  kind:
    description:
      - The kind of job. V(FREEZE) moves the files to archive storage and V(THAW) brings archived files back.
      - Required with O(paths), and not with O(job_id).
    type: str
    choices: [FREEZE, THAW]
  paths:
    description:
      - Cluster paths, as C(qq) and the web UI take them, on one Frozen bridge. The bridge's own path is the whole
        bridge.
      - With O(state=started), 1 to 256 paths of files or directories to freeze or thaw. Each is an absolute path with
        no empty, C(.) or C(..) component, and none may repeat or lie under another. A path inside the bridge may be up
        to 2008 bytes long. One path is sent to Qumulo Core as a subtree and several as a file list, each relative to
        the bridge. A path that does not exist is left to Qumulo Core in a real run; check mode notes it. An empty list
        is refused before any request but the version read, with C(Give 1 to 256 paths to cover, not 0).
      - With O(state=canceled) or O(state=absent), the paths the job was started over, together with O(kind), as an
        alternative to O(job_id). An empty list is refused before any request but the version read, with C(give at least
        one path, or job_id, to name the jobs). A job matches when its kind and its set of paths equal the task's. A
        job's O(exclude) is compared only when the task gives it, and then as a set, so O(exclude=[]) matches only jobs
        with no exclusions. For a thaw, its O(priority), O(tier) and O(restore_days) are compared only when the task
        gives them, so O(kind=THAW) and O(paths) with no O(priority) also act on a thaw of V(HIGH) priority. A task that
        matches no job is no change, with a note naming the kind and the paths, and so is one none of whose paths lies
        on a Frozen bridge, with a note.
    type: list
    elements: str
  exclude:
    description:
      - Up to 256 cluster paths, each strictly under a path in O(paths), that the job leaves as they are.
      - Left out, a start excludes nothing, and a cancel or a removal by O(kind) and O(paths) does not compare a job's
        exclusions. Given as an empty list, a cancel or a removal matches only jobs with no exclusions.
      - The check of a start against a running job of another task, which refuses the start when their paths overlap,
        ignores the running job's own exclusions. A thaw of C(/archive/a/b) is refused while a freeze of C(/archive/a)
        that excludes C(/archive/a/b) runs.
    type: list
    elements: str
  priority:
    description:
      - How fast, and at what price, a thaw brings files back. Qumulo Core's default is V(STANDARD). A freeze takes
        none.
      - V(LOW) is AWS only. V(HIGH) is refused on a bridge whose archive class is V(DEEP_ARCHIVE).
    type: str
    choices: [STANDARD, HIGH, LOW]
  tier:
    description: >-
      The online tier a thaw on Azure brings files back to; Qumulo Core's default is V(HOT). A thaw on AWS takes no
      tier, and the module refuses one before any write, once it has read the Frozen bridge list that names the
      bridge's cloud.
    type: str
    choices: [HOT, COOL, COLD]
  restore_days:
    description:
      - AWS only, and required for a thaw on AWS. How many days each file's restored copy stays readable, from 1 to the
        bridge's C(restore_days_max), which is at most 365.
      - A freeze takes none.
    type: int
  mount_path:
    description:
      - The Frozen bridge's path, an absolute path. It names the bridge.
      - Required with O(job_id), since a job's ID is known only on its bridge. With O(paths), each path must lie on this
        bridge, in every state, and the task fails otherwise, naming the bridge the path is on. A path that lies on no
        Frozen bridge is a different case, which the notes give.
    type: str
  job_id:
    description:
      - The ID of the job to cancel or whose record to remove, as the job's C(id) reports it. For O(state=canceled) and
        O(state=absent) only; it needs O(mount_path), and cannot be given with O(kind) and O(paths).
    type: str
  reuse_existing:
    description:
      - Whether a matching job counts as done, so that no job starts and the job is returned with RV(reused) true. With
        V(false) no job counts, and a job starts unless one of the same kind, paths, exclusions and settings still runs.
        It applies to O(state=started) only.
      - A job matches when its kind, its set of paths and its set of exclusions equal the task's and, for a thaw, its
        priority (V(STANDARD) when the task gives none), its tier where the thaw takes one (V(HOT) when none) and its
        restore days on AWS equal the task's.
      - A matching job counts while it runs and after it has finished. A CANCELED or FAILED job never counts, so a job
        starts. A job of the other kind that has a higher ID and covers every path of the match, each path equal to or
        under one of its paths and none under one of its exclusions, can end the count. While that job runs, the match
        does not count and the start is refused (see the notes). Once it has finished, a finished match no longer
        counts and a job starts, and a running match still counts.
      - On AWS a freeze, running or finished, counts whatever thaw follows, since a thaw leaves the file archived. A
        finished thaw counts only until its C(copies_readable_until), judged by the controller's clock, and a finished
        thaw without that time does not count.
      - When several matches count, the one with the highest ID is returned.
      - With V(false), a finished job does not count as done, and the task starts a job again once the last one has
        ended. While a job of the same kind, paths, exclusions and settings still runs, the start is refused, before any
        write and in check mode too (see the notes).
      - A counting finished freeze means that a freeze ran over those paths, not that every file under them is frozen
        now. Files added after it ended stay online. A standing archive task sets this option to V(false), so that it
        walks its tree on each run after its last freeze has ended, which also freezes again, and so ends any thaw of a
        file under it. A run while that freeze still runs fails, as the notes say.
      - Likewise a counting finished thaw means that a thaw ran over those paths, not that every file under them is
        readable now. A later freeze of part of the paths, or an AWS copy that expires before its
        C(copies_readable_until), leaves files offline. V(false) thaws again once the last thaw has ended, and that is
        billed.
      - The returned job's C(end_time) lets a play decide for itself.
    type: bool
    default: true
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
attributes:
  check_mode:
    support: full
    details:
      - Check mode sends no write. It reads the version, the Frozen bridges, the bridge's jobs and, before a start that
        would start a job, its running Frozen deletes. It fails every refusal that a real run makes before its write,
        and for a start that would start a job it reads each path's and exclusion's attributes and notes one that does
        not exist, since an earlier task may create it. It reports the change and returns the job it predicts, with a
        null C(id).
      - Check mode cannot see a freeze, thaw or Frozen delete that is canceled or failed and still stopping, a job's or
        a Frozen delete's root that was renamed since it started, or a job that another client starts after the
        module's reads. A real run reports what Qumulo Core refuses as Qumulo Core's message.
  diff_mode:
    support: full
    details:
      - For O(state=started), when a job counts, before and after are both that job. When a job starts, before is an
        empty dict and after is the job as the task asks for it, with C(id), C(state) and the counts null.
      - For O(state=canceled), before and after list each job whose cancel landed by its ID, with its C(state),
        V(IN_PROGRESS) before and V(CANCELED) after. In a real run a job that ended, or whose record went, before the
        cancel arrived shows no cancel. Check mode lists each running job that it would cancel.
      - For O(state=absent), before lists, by ID, each job whose record the task removed, with the job, and after has an
        empty dict for each. In a real run a record another client removed first shows no removal. Check mode lists each
        record that it would remove.
  idempotent:
    support: partial
    details:
      - A matching job counts as done (G-ACTIONS), so a second run of a start reports no change while the first job
        counts. A job is an action, and each start that finds no counting job makes another. With
        O(reuse_existing=false) no job counts, so each run starts a job, and is refused while the last one still runs.
      - A second client can start a job between this task's list of the jobs and its start, which the task cannot see.
notes:
  - "API: GET /v1/frozen/bridges/; GET and POST /v1/frozen/bridges/{filesystem_uuid}/jobs/; GET and DELETE
    /v1/frozen/bridges/{filesystem_uuid}/jobs/{id}; POST /v1/frozen/bridges/{filesystem_uuid}/jobs/{id}/cancel. Before
    a start that would start a job, GET /v1/frozen/bridges/{filesystem_uuid}/deletes/ with state=IN_PROGRESS, page after
    page. In check mode, for such a start, GET /v1/files/{ref}/info/attributes of each path and exclusion."
  - "Registers: G-ACTIONS."
  - Reads need the PORTAL_SPOKE_READ privilege. A start, a cancel and a removal need PORTAL_SPOKE_WRITE, which of the
    built-in roles only Administrators hold. The reads of the paths' attributes in check mode follow the permissions of
    the paths they read.
  - Below Qumulo Core 7.11.0 the module refuses before any request but the version read, in every state and in check
    mode, with C(managing bridges requires Qumulo Core 7.11.0 or later; <host> runs <version>).
  - A start over a path on no Frozen bridge fails the task with C(<path> is not on any Frozen bridge). Paths on two
    Frozen bridges fail it in every state with C(<a> and <b> lie on two Frozen bridges; give paths on one), and so
    does a path on another bridge than O(mount_path) names, with C(<path> lies on the Frozen bridge at <other>, not at
    <mount_path>).
  - A cancel or a removal named by O(job_id) whose O(mount_path) holds no Frozen bridge, or by O(paths) none of which
    lies on a Frozen bridge, is no change, with the note C(no Frozen bridge is at <mount_path>, so there is no job to
    cancel) or C(no Frozen bridge holds <path>, so there is no job to cancel), and C(remove) in place of C(cancel) for
    O(state=absent). A Frozen bridge's delete takes its jobs' records with it, so a play that deletes a bridge and then
    tidies its job records can run again. O(paths) only some of which lie on no Frozen bridge are a mistake, and fail
    the task in every state with C(<path> is not on any Frozen bridge), whatever their order.
  - An empty O(paths) list is refused before any request but the version read. For O(state=started) it is Qumulo Core's
    C(Give 1 to 256 paths to cover, not 0), and for O(state=canceled) and O(state=absent) it is C(give at least one
    path, or job_id, to name the jobs).
  - The module refuses before any write, in check mode too, the bodies that Qumulo Core refuses, in Qumulo Core's words,
    in two groups, the first before the second. The first, before any request but the version read, holds the number of
    paths or exclusions, a path or exclusion given twice or inside another, and an exclusion not inside a path the job
    covers. The second, after it has read the Frozen bridge list, holds the settings that the job's kind or the bridge's
    cloud does not take and a path too long. Qumulo Core's own order differs between these groups, since it checks the
    settings first and each path's length beside its repeat check, so a task with two faults can get a different message
    from the one Qumulo Core would give. For a freeze that gives a tier, a priority or O(restore_days), the module
    refuses in Qumulo Core's words, on AWS C(A freeze always puts files in the bridge's archive class, so it takes no
    tier, priority or restore_days). For a thaw on AWS it refuses a tier, a missing O(restore_days), a O(restore_days)
    outside 1 to the bridge's C(restore_days_max), and O(priority=HIGH) on a bridge whose archive class is
    V(DEEP_ARCHIVE), with C(AWS restores nothing from DEEP_ARCHIVE at HIGH priority; give STANDARD or LOW).
  - With O(reuse_existing=false), a start is refused, before any write and in check mode too, while a job of the same
    kind, paths, exclusions and settings is still running, with C(<Kind> job <id> over these paths is still in
    progress, and reuse_existing=false starts a job again only once it has ended. Wait for it to end, or cancel it with
    state=canceled).
  - A start is refused, before any write and in check mode too, while a job that does not match it, of either kind, runs
    over paths that overlap its paths, one equal to or above the other, with C(<Kind> job <id> is in progress over
    <paths>; a second job would skip as busy the files it has not finished, and act on those it has. Wait for it to end,
    or cancel it with state=canceled). It is refused too while a Frozen delete, which M(qumulo.cluster.frozen_delete)
    starts, runs over a path equal to, under or above one of its paths, unless the deleted path lies at or under one of
    its O(exclude) paths, with C(Frozen delete <id> is deleting <path>; wait for it to end), and, when the deleted path
    lies under one of the paths, C(, or leave <path> out of the job with exclude) after it. A job that counts under
    O(reuse_existing) is returned without these reads. A Frozen delete that started after the module's reads, or whose
    root was renamed after it started, can still be refused by Qumulo Core with its HTTP 409
    C(frozen_api_conflict_error), which reaches the task with Qumulo Core's message.
  - A start is sent once. Qumulo Core answers a start on a bridge it does not serve yet, as just after the bridge's
    create, with HTTP 404 C(frozen_api_not_found_error) before it starts anything, and the module then sends the start
    again every 5 seconds while O(retry_timeout), counted from the first send, lasts. It then notes that the start
    waited and was sent again. When the next wait would pass O(retry_timeout), the task fails with Qumulo Core's message
    and no change.
  - >-
    A start whose answer was lost is never sent again. The module lists the jobs every 5 seconds until
    O(retry_timeout) from the loss ends, for a job with an ID above the highest one listed before the start that
    matches the task. It takes one as the task's and reports C(write reconciled after a lost connection). Of
    several, the newest is taken, and a warning names the others. With none, the task fails with C(changed) true,
    RV(maybe_applied) true and C(no new job over these paths was listed; the start may not have reached the cluster.
    Run the task again: it lists first).
  - A cancel is sent for each running job named, and is safe to send again, since Qumulo Core answers a canceled job's
    cancel with 200, so a lost cancel is sent again and reports a change. An answer that the job has already ended is
    read back by ID, and reported as no change with C(job <id> is <state>, so there is nothing to cancel) for a job
    that is FINISHED or FAILED, and with C(the bridge at <path> lists no job <id>) for a job whose record is gone.
  - A removal is refused for a running job with C(job <id> is in progress; cancel it first with state=canceled), before
    any removal, so a task that names a running job removes nothing. Qumulo Core refuses the removal of a job that it is
    still stopping, which can take hours, with HTTP 409 C(frozen_api_conflict_error), and the module passes that on,
    carrying C(changed) when an earlier removal of the task landed, for the play to retry. An answer that no such job
    exists reads as another client's removal, no change of this task's, with C(the bridge at <path> lists no job <id>).
    A removal whose answer was lost is read back by listing every 5 seconds until the job is gone, which is reported as
    a change with C(write reconciled after a lost connection), or until O(retry_timeout), counted from the loss, ends. A
    job still listed then fails the task with RV(maybe_applied) true and a message that ends C(reading back shows the
    bridge at <path> still lists job <id>).
  - A task that fails after an earlier start, cancel or removal of the same task landed fails with C(changed) true and a
    message that ends with what the task had already done.
"""

EXAMPLES = r"""
# These tasks carry no connection options. Each takes them from the play host's qumulo_* variables or, under a
# module_defaults header for group/qumulo.cluster.qumulo that gives api_host, from that header; for a host with none of
# the variables, from the QUMULO_* environment variables.
- name: Freeze a finished project
  # The paths are cluster paths on the Frozen bridge at /archive. The task returns the job as soon as Qumulo Core has
  # accepted it. A second run finds the finished job as a match and changes nothing, even when files were added under
  # the path since: a standing archive task sets reuse_existing to false to freeze them too. A run while its last
  # freeze still runs then fails, so the play waits for that freeze with bridge_info first, or retries the task.
  qumulo.cluster.frozen_job:
    kind: FREEZE
    paths: [/archive/projects/2024]
  register: project_freeze

- name: Wait for the project's freeze to end
  # The module never waits, so a play waits with bridge_info and the job's ID. job_id reads that job alone instead of
  # paging through the bridge's job history.
  qumulo.cluster.bridge_info:
    gather_subset: [frozen_jobs]
    mount_path: "{{ project_freeze.job.mount_path }}"
    job_id: "{{ project_freeze.job.id }}"
  register: project_freeze_job
  until: >-
    project_freeze_job.bridges.frozen_jobs | rejectattr('state', 'equalto', 'IN_PROGRESS') | list | length == 1
  retries: 120
  delay: 30

- name: Stop unless the project's freeze finished
  ansible.builtin.assert:
    that: project_freeze_job.bridges.frozen_jobs[0].state == "FINISHED"
    fail_msg: >-
      The freeze ended {{ project_freeze_job.bridges.frozen_jobs[0].state }}:
      {{ project_freeze_job.bridges.frozen_jobs[0].failure_message }}

- name: Bring one archived report back online for a week
  # On AWS a thaw makes a temporary copy of the file that stays readable for restore_days, from 1 to the bridge's
  # restore_days_max. AWS bills the retrieval, and each day the copy stays. A second run while the copy is readable
  # finds the finished thaw and changes nothing; reuse_existing false thaws again, billed again, and extends the copy
  # to restore_days from now.
  qumulo.cluster.frozen_job:
    kind: THAW
    paths: [/archive/projects/2024/report.pdf]
    restore_days: 7
  register: report_thaw

- name: Cancel the report's thaw
  # The job is matched by kind and paths, whatever its priority, since the task gives none. A thaw that finished or
  # failed, or that no job matches, or a task where no Frozen bridge is, is no change with a note; one already canceled
  # is no change. Canceling keeps paying for the files AWS had already accepted.
  qumulo.cluster.frozen_job:
    state: canceled
    kind: THAW
    paths: [/archive/projects/2024/report.pdf]

- name: Remove the record of a finished or canceled job
  # Only a job that has ended can be removed, and its files stay as they are. Qumulo Core refuses the removal of a job
  # that it is still stopping, which can take hours, so the task retries on that refusal.
  qumulo.cluster.frozen_job:
    state: absent
    mount_path: /archive
    job_id: "{{ report_thaw.job.id }}"
  register: report_thaw_removed
  until: >-
    report_thaw_removed is not failed or report_thaw_removed.error_class | default('') != 'frozen_api_conflict_error'
  retries: 24
  delay: 600

- name: Preview the freeze of the project
  # Check mode reads the bridge, its jobs, its running Frozen deletes and each path, and fails what a real run would
  # refuse. For a job that would start, the diff shows the job as asked for, with a null id and null counts.
  qumulo.cluster.frozen_job:
    kind: FREEZE
    paths: [/archive/projects/2024]
  check_mode: true
  diff: true
  register: project_freeze_preview

- name: Show whether a freeze would start
  ansible.builtin.debug:
    msg: "a freeze would start: {{ project_freeze_preview.changed }}"
"""

RETURN = r"""
job:
  description:
    - The job the task started, or found when it counted as done, in the same shape as the jobs of
      M(qumulo.cluster.bridge_info).
    - In check mode, for a job the task would start, it is the job as the task asks for it. Its C(id) and C(state) are
      null, and so are C(all_files_started), C(estimate), C(counts), C(skipped), C(failure_message), C(failure_reason),
      C(start_time), C(end_time) and C(copies_readable_until).
  returned: when O(state=started)
  type: dict
  contains:
    mount_path:
      description: The path of the Frozen bridge the job runs on.
      type: str
    id:
      description: The ID of the job, as a string. V(null) in check mode, for a job the task would start.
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
          C(files_deleted) and C(bytes_deleted). V(null) in check mode, for a job the task would start.
      type: dict
    skipped:
      description:
        - The files the job skipped, by reason, as the integers C(symlinks), C(busy), C(already_frozen),
          C(not_frozen), C(key_too_long), C(key_holds_archive), C(changed_while_archived) and
          C(key_holds_online_object). V(null) in check mode, for a job the task would start.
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
      description: >-
        For a thaw on AWS that has ended, the time until which the restored copies stay readable. V(null) otherwise.
      type: str
  sample:
    mount_path: /archive
    id: "21"
    kind: FREEZE
    paths: [/archive/projects/2024]
    exclude: []
    state: IN_PROGRESS
    priority: null
    tier: null
    restore_days: null
    all_files_started: false
    estimate: {files: 1200, cluster_bytes: 5368709120, bucket_bytes: 0}
    counts:
      {files_started: 300, bytes_started: 1342177280, files_done: 120, bytes_done: 536870912, files_deleted: 0,
       bytes_deleted: 0}
    skipped:
      {symlinks: 0, busy: 0, already_frozen: 0, not_frozen: 0, key_too_long: 0, key_holds_archive: 0,
       changed_while_archived: 0, key_holds_online_object: 0}
    failure_message: null
    failure_reason: null
    start_time: "2026-12-09T10:00:00Z"
    end_time: null
    copies_readable_until: null
reused:
  description: V(true) when a matching job counted as done, so no job started and RV(job) is that job.
  returned: when O(state=started)
  type: bool
  sample: false
jobs:
  description:
    - The jobs the task named, each in the shape of RV(job), in the order the bridge listed them. An empty list when no
      job matched.
    - For O(state=canceled), a job that the task canceled is as Qumulo Core reports it after the cancel, with C(state)
      V(CANCELED). A job that ended before the cancel arrived is as the module read it back, with its C(state)
      V(FINISHED) or V(FAILED). Every other job is as it was listed. In check mode, no job has been canceled yet, so
      each is as it was listed.
    - For O(state=absent), each job whose record the task removed, as it was listed before. In check mode, each whose
      record it would remove.
  returned: when O(state=canceled) or O(state=absent)
  type: list
  elements: dict
  sample:
    - mount_path: /archive
      id: "22"
      kind: THAW
      paths: [/archive/projects/2024/report.pdf]
      exclude: []
      state: CANCELED
      priority: STANDARD
      tier: null
      restore_days: 7
      all_files_started: false
      estimate: null
      counts: {files_started: 1, bytes_started: 4096, files_done: 0, bytes_done: 0, files_deleted: 0, bytes_deleted: 0}
      skipped:
        {symlinks: 0, busy: 0, already_frozen: 0, not_frozen: 0, key_too_long: 0, key_holds_archive: 0,
         changed_while_archived: 0, key_holds_online_object: 0}
      failure_message: null
      failure_reason: null
      start_time: "2026-12-09T10:05:00Z"
      end_time: "2026-12-09T10:06:00Z"
      copies_readable_until: "2026-12-17T00:00:00Z"
notes:
  description:
    - What the module noticed.
    - C(nothing exists at <path> yet, so Qumulo Core will refuse the start unless an earlier task creates it), in check
      mode, for each path or exclusion of a start that does not exist.
    - C(Qumulo Core did not serve the bridge yet, as just after its create, so the start waited and was sent again <n>
      time), with C(times) for more than one.
    - C(write reconciled after a lost connection) when a read showed that a start or a removal whose answer was lost
      took effect.
    - C(job <id> is <state>, so there is nothing to cancel) for a job that is FINISHED or FAILED.
    - C(the bridge at <path> lists no job <id>) for a O(job_id) the bridge does not list, or whose record was removed
      before the cancel or the removal reached it, and C(the bridge at <path> lists no <kind> job over <paths>) when
      O(kind) and O(paths) match no job.
    - C(no Frozen bridge is at <mount_path>, so there is no job to cancel) for a cancel by O(job_id) whose O(mount_path)
      holds no Frozen bridge, and C(no Frozen bridge holds <path>, so there is no job to cancel) for a cancel by
      O(paths) none of which lies on a Frozen bridge, with C(remove) in place of C(cancel) for O(state=absent).
  returned: when there is something to note
  type: list
  elements: str
  sample: ["the bridge at /archive lists no THAW job over /archive/projects/2024/report.pdf"]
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
    - V(true) when the connection was lost after a start or a removal was sent, and reading back did not confirm the
      outcome. The module never sends a start again after such a loss, and fails with C(changed) true.
    - After a lost start, when no new matching job was listed within O(retry_timeout), or when a read made to read it
      back failed.
    - After a lost removal, when the job was still listed when O(retry_timeout) ended, or when a read made to read it
      back failed.
  returned: on such a failure
  type: bool
  sample: true
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.bridges import FrozenJob
from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource

ARGUMENT_SPEC = {
    "state": {"type": "str", "choices": ["started", "canceled", "absent"], "default": "started"},
    "kind": {"type": "str", "choices": ["FREEZE", "THAW"]},
    "paths": {"type": "list", "elements": "str"},
    "exclude": {"type": "list", "elements": "str"},
    "priority": {"type": "str", "choices": ["STANDARD", "HIGH", "LOW"]},
    "tier": {"type": "str", "choices": ["HOT", "COOL", "COLD"]},
    "restore_days": {"type": "int"},
    "mount_path": {"type": "str"},
    "job_id": {"type": "str"},
    "reuse_existing": {"type": "bool", "default": True},
}


def main():
    module = qumulo_module(
        ARGUMENT_SPEC,
        required_if=[("state", "started", ("kind", "paths")), ("state", "canceled", ("job_id", "paths"), True), ("state", "absent", ("job_id", "paths"), True)],
        required_together=[("kind", "paths")],
        required_by={"job_id": "mount_path"},
    )
    run_resource(module, FrozenJob)


if __name__ == "__main__":
    main()
