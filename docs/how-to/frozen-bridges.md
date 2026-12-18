<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Archive files with a Frozen bridge

A Frozen bridge is a bridge for archiving.
The files under its path behave as ordinary files until a freeze moves their data to the bucket's archive class,
`GLACIER` or `DEEP_ARCHIVE`.
Clients cannot change or delete a frozen file (they can change its metadata only when the bridge was created with
`allow_archived_metadata_changes`).
A thaw makes a temporary readable copy of a frozen file for `restore_days`, and a Frozen delete removes files, frozen or
not.
[frozen_bridge](../../plugins/modules/frozen_bridge.py) creates and deletes the bridge,
[frozen_job](../../plugins/modules/frozen_job.py) starts and cancels freezes and thaws,
[frozen_delete](../../plugins/modules/frozen_delete.py) starts and cancels Frozen deletes, and
[bridge_info](../../plugins/modules/bridge_info.py) reads the bridges, their jobs and their deletes.

Frozen bridges are a preview feature of Qumulo Core: they may change in later releases, a cluster can create one only
when its license includes bridges, and they are not yet supported on Cloud Native Qumulo on Azure.

This page creates a Frozen bridge, freezes a folder, thaws a file, deletes archived files, and removes the bridge.
When you finish, the cluster has a Frozen bridge at `/archive` with one folder frozen, and you know how to thaw a file,
delete archived files and remove the bridge.
Bridges that serve a bucket's objects instead have their own page,
[Serve a bucket's objects through a bridge](bridges.md).

## Before you start

- A Cloud Native Qumulo cluster on AWS at Qumulo Core 7.11.0 or later.
- A license that permits `READ_WRITE` bridges.
  From Qumulo Core 7.11.1 the module checks this before the create, and the `availability` subset of `bridge_info`
  shows the level.
  On 7.11.0 only Qumulo Core checks it, and a real run reports its refusal.
- An API user with the `PORTAL_SPOKE_WRITE` privilege, which of the built-in roles only Administrators hold.
  A Frozen delete needs `FS_DELETE_TREE_WRITE` too, and only Administrators hold both.
- A versioned bucket that holds no objects.
  A Frozen bridge covers its whole bucket, so give the bucket without a path.
- An SQS queue in the bucket's region, fed by an EventBridge rule with the bucket's events.
  Turn EventBridge on for the bucket and give the rule the source `aws.s3`.
  Classic S3 event notifications sent straight to SQS are not read.
  The queue's policy must let the node role receive and delete messages.
- A bucket policy that grants the node role the bridge actions, plus `s3:RestoreObject`.
  [Serve a bucket's objects through a bridge](bridges.md) lists the bridge actions in its prerequisites.
- A node subnet that reaches SQS.
  A subnet without a NAT route needs an SQS interface endpoint.
- A parent for the mount path that exists, and nothing at the mount path.
  The create makes the directory.
  The examples use `/archive`.
- The inventory set up as [Set up an inventory for your clusters](set-up-inventory.md) shows, and these variables on the
  cluster's host, which every example reads:
  `archive_bucket_uri` is the bucket's virtual-hosted URI without a path,
  `archive_queue_url` is the queue's URL, and
  `archive_bridge_class` is `GLACIER` or `DEEP_ARCHIVE`.
  The class has no default, because it sets a minimum storage charge on every object.

## What it costs, and what cannot be undone

Read this before you run anything below.

- **Minimum storage time.**
  AWS bills a `GLACIER` object for at least 90 days and a `DEEP_ARCHIVE` object for at least 180 days, however soon
  the object is deleted, and charges for the rest of that time when it is.
  This holds for every object a freeze writes and for every object a Frozen delete removes.
- **The probe object.**
  A create that passes Qumulo Core's checks writes one small probe object at the archive class, which AWS bills for the
  class's minimum storage time.
  The module sends a create at most twice in a task, so a task bills at most two.
  A create that Qumulo Core refuses earlier writes nothing billed.
- **Thaw.**
  Every thaw is billed per retrieval.
  The priority is `STANDARD` by default, `HIGH` or `LOW`, and `HIGH` costs much more.
  `HIGH` is refused on a `DEEP_ARCHIVE` bridge.
  AWS bills each restored copy for each of its `restore_days`.
  A thaw run again extends each copy to `restore_days` from now and bills again.
- **Cancel.**
  A canceled thaw keeps paying for the files that AWS had already accepted.
  A canceled freeze leaves the files it had already archived frozen.
- **A Frozen delete is permanent.**
  It removes files and their archived objects without checking file permissions, and nothing brings them back.
  On AWS it leaves each archived object in the bucket as a noncurrent version, billed at its archive class until a
  lifecycle rule on the bucket or the account's owner removes it.
  It also removes a file that a canceled or failed freeze left short of its goal, though an upload of that freeze may
  still reach the bucket, and such an object stays there, still billed.
- **A forced delete of the bridge** (`allow_data_loss: true`) loses every file not yet frozen, loses the attributes of
  the frozen ones, and leaves the frozen files' objects in the bucket, still billed, where no new Frozen bridge can take
  them back.
  [Remove it whatever it holds](#remove-it-whatever-it-holds) has the whole list.
- **Pauses.**
  A create or a delete of a bridge pauses file access across the cluster briefly.
  It was measured only for read-only bridges, at about 5 seconds on Qumulo Core 7.11.0, and requests sent during the
  pause waited and then succeeded.
  Nothing was measured for Frozen bridges.

## Create the bridge

Put the play in a file of your own.
The `module_defaults` block hands the inventory's connection variables to each module
([Set up an inventory](set-up-inventory.md)).
The first two tasks read the license's level and stop the play when it is known not to permit a Frozen bridge, the next
two show the diff of the create in check mode, and the last creates the bridge.

```yaml
# frozen-archive.yml
- name: Archive finished projects on a Frozen bridge
  hosts: qumulo_clusters
  gather_facts: false
  module_defaults:
    group/qumulo.cluster.qumulo:
      api_host: "{{ qumulo_api_host }}"
      api_port: "{{ qumulo_api_port | default(8000) }}"
      api_username: "{{ qumulo_api_username | default('admin') }}"
      api_password: "{{ qumulo_api_password | default('') }}"
      api_token: "{{ qumulo_api_token | default('') }}"
      validate_certs: "{{ qumulo_validate_certs | default(true) }}"
      ca_path: "{{ omit if qumulo_ca_path | default(none) is none else qumulo_ca_path }}"
      expected_cluster_uuid: "{{ qumulo_cluster_uuid | default('') }}"
  tasks:
    - name: Read what the cluster's license permits
      # The availability read needs Qumulo Core 7.11.1. On 7.11.0 the subset is listed under unavailable_subsets, and
      # Qumulo Core checks the license itself when the create arrives.
      qumulo.cluster.bridge_info:
        gather_subset: [availability]
      register: bridge_availability

    - name: Stop when the license does not permit a Frozen bridge
      ansible.builtin.assert:
        that: bridge_availability.bridges.availability.level == "READ_WRITE"
        fail_msg: "This cluster's license does not permit READ_WRITE bridges, which a Frozen bridge needs."
      when: "'availability' in bridge_availability.bridges"

    - name: Preview the archive bridge before creating it
      # With no bridge at the path the diff shows the bridge the create would make, with a null filesystem_uuid and
      # restore_days_max. Check mode cannot see Qumulo Core's probes of the bucket and the queue, so only a real run
      # reports a bucket that is not versioned or that holds objects.
      qumulo.cluster.frozen_bridge:
        mount_path: /archive
        bucket_uri: "{{ archive_bucket_uri }}"
        notification_queue_url: "{{ archive_queue_url }}"
        archive_class: "{{ archive_bridge_class }}"
      check_mode: true
      diff: true
      register: archive_preview

    - name: Show whether the archive bridge would be created
      ansible.builtin.debug:
        msg: "the bridge would be created: {{ archive_preview.changed }}"

    - name: Create the archive bridge
      # Pauses file access across the cluster briefly and writes one probe object at the archive class. A second run
      # finds the bridge as declared and changes nothing.
      qumulo.cluster.frozen_bridge:
        mount_path: /archive
        bucket_uri: "{{ archive_bucket_uri }}"
        notification_queue_url: "{{ archive_queue_url }}"
        archive_class: "{{ archive_bridge_class }}"
      register: archive_bridge
```

Run it with `ansible-playbook -i inventory frozen-archive.yml`, adding `--ask-vault-pass` when the inventory holds
vault values.
The second run reports no change.

The bucket, the queue and the class are fixed when the bridge is created, and so is `allow_archived_metadata_changes`,
which defaults to `false`.
A task that describes a different bridge at the path fails before any write, in check mode too, naming each field with
the bridge's value and the task's.
[A declaration](respond-to-a-refusal.md#a-declaration) says what to do about a changed field.
The route is the same for every field: create the changed Frozen bridge over a new empty bucket, at another path, or at
this one once the old bridge is removed, since Qumulo Core refuses a Frozen create over a bucket that holds objects or
that another bridge uses.

## Freeze a folder

A freeze works on files already on the bridge, so first let clients write the finished projects under
`/archive/projects/2024`.
A path that does not exist fails the start with Qumulo Core's refusal; check mode only notes it.

Then put these tasks in a second play, `frozen-jobs.yml`, with the same `hosts` and `module_defaults` header as
`frozen-archive.yml`, and run it with `ansible-playbook -i inventory frozen-jobs.yml`.
The paths are cluster paths on the bridge.
The task returns the job as soon as Qumulo Core has accepted it, and does not wait for it.
A play waits with `bridge_info`, gathering `frozen_jobs` for the bridge's `mount_path` and the job's `id`, and then
checks that the job `FINISHED`: a freeze can also end `FAILED` or `CANCELED`.
The waits skip in check mode, where the job has no `id` yet.

```yaml
    - name: Freeze the finished 2024 projects
      qumulo.cluster.frozen_job:
        kind: FREEZE
        paths: [/archive/projects/2024]
      register: project_freeze

    - name: Wait for the project's freeze to end
      # job_id reads that job alone instead of paging through the bridge's job history.
      qumulo.cluster.bridge_info:
        gather_subset: [frozen_jobs]
        mount_path: "{{ project_freeze.job.mount_path }}"
        job_id: "{{ project_freeze.job.id }}"
      register: project_freeze_job
      until: >-
        project_freeze_job.bridges.frozen_jobs | rejectattr('state', 'equalto', 'IN_PROGRESS') | list | length == 1
      retries: 120
      delay: 30
      when: not ansible_check_mode

    - name: Stop unless the project's freeze finished
      ansible.builtin.assert:
        that: project_freeze_job.bridges.frozen_jobs[0].state == "FINISHED"
        fail_msg: >-
          The freeze ended {{ project_freeze_job.bridges.frozen_jobs[0].state }}:
          {{ project_freeze_job.bridges.frozen_jobs[0].failure_message }}
      when: not ansible_check_mode
```

The wait lasts up to an hour here.
Raise `retries` for a larger folder.

`reuse_existing` is `true` by default, so a job that matches the task counts as done and no job starts: a second run
returns the finished freeze with `reused: true` and changes nothing.
A running match counts too.
A freeze counts as done even when files were added under the path after it ended, since it means that a freeze ran over
those paths, not that every file under them is frozen now.
A standing archive task sets `reuse_existing: false`, so that each run freezes the tree again once the last freeze has
ended.
A run while its own last freeze still runs is refused, as [When a task is refused](#when-a-task-is-refused) shows, so
the play waits for that freeze first, as above.

## Thaw a file

A thaw makes a temporary copy of the file that stays readable for `restore_days`, from 1 to the bridge's
`restore_days_max`, which is at most 365 and which `bridge_info` shows under `frozen_bridges`.
`restore_days` is required for a thaw.
`priority` is `STANDARD` unless the task gives `HIGH` or `LOW`; [What it costs](#what-it-costs-and-what-cannot-be-undone)
says what a thaw costs.
A `STANDARD` or `LOW` thaw takes hours, so the wait below polls every 10 minutes for up to 12 hours; raise `retries` for
a `LOW` thaw or a `DEEP_ARCHIVE` bridge.
Add these tasks to `frozen-jobs.yml`:

```yaml
    - name: Bring one archived report back online for a week
      # A second run while the copy is readable finds the finished thaw and changes nothing. reuse_existing: false thaws
      # again, billed again, and extends the copy to restore_days from now.
      qumulo.cluster.frozen_job:
        kind: THAW
        paths: [/archive/projects/2024/report.pdf]
        restore_days: 7
      register: report_thaw

    - name: Wait for the report's thaw to end
      qumulo.cluster.bridge_info:
        gather_subset: [frozen_jobs]
        mount_path: "{{ report_thaw.job.mount_path }}"
        job_id: "{{ report_thaw.job.id }}"
      register: report_thaw_job
      until: >-
        report_thaw_job.bridges.frozen_jobs | rejectattr('state', 'equalto', 'IN_PROGRESS') | list | length == 1
      retries: 72
      delay: 600
      when: not ansible_check_mode

    - name: Show when the report's copy stops being readable
      ansible.builtin.debug:
        msg: "readable until {{ report_thaw_job.bridges.frozen_jobs[0].copies_readable_until }}"
      when: not ansible_check_mode
```

A finished thaw counts as done only until its `copies_readable_until`, so a rerun after that time thaws again, and is
billed again.

## Cancel a job or remove its record

A cancel and a record's removal are one-off tasks, not steps of `frozen-jobs.yml`, which would run them after its waits.
Put each in a play of its own with the same header, and run it when you need it.

A cancel stops a running job.
The task finds the job by its kind and paths, or by `mount_path` and `job_id`.
A job that has finished or failed, or that the bridge does not list, is no change, with a note; one already canceled is
no change.
A canceled freeze keeps the files it already archived frozen, and a canceled thaw keeps paying for the files AWS had
accepted.

```yaml
    - name: Cancel the report's thaw
      # The job is matched by kind and paths, whatever its priority, since the task gives none.
      qumulo.cluster.frozen_job:
        state: canceled
        kind: THAW
        paths: [/archive/projects/2024/report.pdf]
```

The bridge keeps a record of every job until the record is removed.
Removing a record deletes no file and undoes no job, and only a job that has ended can be removed.
A job counts as done only while its record stands, so once the thaw's record is gone the next run of
`frozen-jobs.yml` starts a new thaw, billed again.
Qumulo Core refuses to remove the record of a job it is still stopping, which can take hours, so the task retries on
that refusal:

```yaml
    - name: Remove the record of the report's thaw
      # Matched by kind and paths, as the cancel is; mount_path and job_id name one job instead.
      qumulo.cluster.frozen_job:
        state: absent
        kind: THAW
        paths: [/archive/projects/2024/report.pdf]
      register: report_thaw_removed
      until: >-
        report_thaw_removed is not failed or report_thaw_removed.error_class | default('') != 'frozen_api_conflict_error'
      retries: 24
      delay: 600
```

## Delete archived files

A Frozen delete removes the files and folders at `paths` and everything under them, whether their data is online or
archived, without checking file permissions.
It cannot be undone, so every start needs `allow_data_loss: true`.
Qumulo Core starts no delete over files that a freeze or thaw is working on, and no freeze or thaw over a delete's paths
until the delete ends.

Put these tasks in a play of their own with the same header, such as `frozen-delete.yml`.
Preview the delete first.
Check mode makes the reads and refusals of a real run, sends nothing, and returns an `estimate` of what the delete would
remove:

```yaml
    - name: Preview what a delete of the 2019 projects would remove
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
```

The estimate comes from the aggregates Qumulo Core keeps for each path, a file or a folder, which can trail very recent changes.

Then start the delete and wait for it, as for a freeze.
The wait runs only when the start made a delete or found one running, so a rerun after the delete is done passes:

```yaml
    - name: Delete the 2019 projects from the Frozen bridge, their archived files included
      # The task starts the delete and returns; the delete runs on the cluster.
      qumulo.cluster.frozen_delete:
        paths: [/archive/projects/2019]
        allow_data_loss: true
      register: project_delete

    - name: Wait for the 2019 delete to end
      # The delete can end FAILED or CANCELED; read its state and failure_message from project_delete_state.
      qumulo.cluster.bridge_info:
        gather_subset: [frozen_deletes]
        mount_path: /archive
        job_id: "{{ project_delete.delete.id }}"
      register: project_delete_state
      until: project_delete_state.bridges.frozen_deletes[0].state != 'IN_PROGRESS'
      retries: 120
      delay: 30
      when: >-
        not ansible_check_mode and
        (project_delete.changed or (project_delete.delete.state | default('')) == 'IN_PROGRESS')
```

On AWS each archived object stays in the bucket as a noncurrent version after the delete, billed at its archive class
until a lifecycle rule on the bucket or the account's owner removes it.
The minimum storage time applies however soon the file was deleted.

The cluster removes the deleted files' objects from the bucket later, by default within about an hour and sometimes
within a few hours, and for a file a client holds open only after its last close.
Until then Qumulo Core refuses to delete the bridge without `allow_data_loss`, as
[Remove a Frozen bridge](#remove-a-frozen-bridge) shows.

A cancel stops a running delete and keeps what it already removed.
It needs no `allow_data_loss`.
Like a job's cancel, it is a one-off task: run it in a play of its own, not after the wait above.
Named by `paths`, it cancels each running delete whose paths lie at or under them:

```yaml
    - name: Stop the 2019 delete before it removes more
      qumulo.cluster.frozen_delete:
        state: canceled
        paths: [/archive/projects/2019]
```

A path counts as done, and a start sends nothing for it, when nothing exists there, when a running delete covers it, or,
with `reuse_existing: true`, which is the default, when a finished delete covers it.
A canceled or failed delete does not count, so a rerun deletes what remains.
A finished delete keeps counting while its record stands, so a path made again afterwards is not deleted: the task notes
it.
Set `reuse_existing: false` to delete what is at the paths on each run, or remove the finished delete's record, in a
one-off play of its own:

```yaml
    - name: Remove the record of the 2019 delete
      # Deletes no file. A delete that still runs fails the task: cancel it first.
      qumulo.cluster.frozen_delete:
        state: absent
        paths: [/archive/projects/2019]
```

After that, every task over those paths with `reuse_existing: true` deletes what is there on its next run.
Named by `paths` instead of by `delete_id`, `state: absent` removes the records of the deletes that other tasks started
too.

## Remove a Frozen bridge

Qumulo Core deletes a Frozen bridge without force only when it is empty and runs no freeze, thaw or Frozen delete.
The forced delete removes it whatever it holds, and loses data.
Choose the first play unless you mean to give the files up.

### Empty the bridge, then remove it

A Frozen delete cannot cover the bridge's own path, so name the bridge's top-level files and folders, up to 256.
Files made in them while the delete runs are deleted too.
The wait runs only when the delete task reports a change or a delete that is still `IN_PROGRESS`, so a rerun after the
bridge is gone passes: a path on no Frozen bridge where nothing exists counts as gone, and the bridge delete finds no
bridge.
Then the cluster removes the deleted files' data, which by default takes about an hour and sometimes a few hours, and
Qumulo Core refuses the bridge's delete with `frozen_api_conflict_error` until it has.
The task retries on that refusal for four hours.

```yaml
# frozen-remove.yml
- name: Empty and remove the archive bridge
  hosts: qumulo_clusters
  gather_facts: false
  module_defaults:
    group/qumulo.cluster.qumulo:
      api_host: "{{ qumulo_api_host }}"
      api_port: "{{ qumulo_api_port | default(8000) }}"
      api_username: "{{ qumulo_api_username | default('admin') }}"
      api_password: "{{ qumulo_api_password | default('') }}"
      api_token: "{{ qumulo_api_token | default('') }}"
      validate_certs: "{{ qumulo_validate_certs | default(true) }}"
      ca_path: "{{ omit if qumulo_ca_path | default(none) is none else qumulo_ca_path }}"
      expected_cluster_uuid: "{{ qumulo_cluster_uuid | default('') }}"
  tasks:
    - name: Empty the archive bridge before removing it
      # Name every top-level file and folder of the bridge, up to 256. Whatever is left makes the bridge's delete fail,
      # naming the first hold it finds.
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
      when: >-
        not ansible_check_mode and
        (archive_emptied.changed or (archive_emptied.delete.state | default('')) == 'IN_PROGRESS')

    - name: Remove the emptied archive bridge
      # Retries while the cluster still removes the deleted files' data, which takes up to a few hours. Any other
      # failure ends the retries and fails the task.
      qumulo.cluster.frozen_bridge:
        mount_path: /archive
        state: absent
      register: archive_removed
      until: archive_removed is not failed or archive_removed.error_class | default('') != 'frozen_api_conflict_error'
      retries: 24
      delay: 600
```

The delete pauses file access across the cluster briefly.
The bucket, the queue and the EventBridge rule stay as they are.

### Remove it whatever it holds

`allow_data_loss: true` on the bridge's delete removes the bridge without emptying it.
It cannot be undone, and it:

- loses every file not yet frozen, with its data, since a Frozen bridge keeps that data only on the cluster;
- loses the owners, permissions, ACLs, times and other attributes of every frozen file, which the cluster keeps and the
  bucket does not;
- leaves the frozen files' objects in the bucket at the archive class, still billed.
  No new Frozen bridge can take them back, since a Frozen create refuses a bucket that holds objects, and reading them
  needs AWS's own restore, outside the cluster;
- leaves there too the objects of files deleted earlier that the cluster had not yet removed from the bucket;
- ends a running freeze, thaw or Frozen delete.
  A freeze can leave objects it wrote in the bucket, and restores that AWS had already accepted can still complete and
  be billed;
- leaves the bucket, its queue and the EventBridge rule as they are;
- pauses file access across the cluster briefly.

Run the play in check mode first, with `ansible-playbook -i inventory frozen-force-remove.yml --check`.
It reads what the bridge holds, changes nothing, and reports a note that counts the files, the folders, the bytes in the
bucket, and the running jobs and deletes.
A real run reports the same counts.

```yaml
# frozen-force-remove.yml
- name: Remove the archive bridge whatever it holds
  hosts: qumulo_clusters
  gather_facts: false
  module_defaults:
    group/qumulo.cluster.qumulo:
      api_host: "{{ qumulo_api_host }}"
      api_port: "{{ qumulo_api_port | default(8000) }}"
      api_username: "{{ qumulo_api_username | default('admin') }}"
      api_password: "{{ qumulo_api_password | default('') }}"
      api_token: "{{ qumulo_api_token | default('') }}"
      validate_certs: "{{ qumulo_validate_certs | default(true) }}"
      ca_path: "{{ omit if qumulo_ca_path | default(none) is none else qumulo_ca_path }}"
      expected_cluster_uuid: "{{ qumulo_cluster_uuid | default('') }}"
  tasks:
    - name: Remove the archive bridge whatever it holds, giving up its files
      qumulo.cluster.frozen_bridge:
        mount_path: /archive
        state: absent
        allow_data_loss: true
      register: archive_force_removed

    - name: Show what the bridge held
      ansible.builtin.debug:
        var: archive_force_removed.notes
```

To delete the files and remove their objects instead, empty the bridge as above and run the delete without
`allow_data_loss`.

## When a task is refused

Each refusal comes before any write, in check mode too, unless the table says otherwise.
Messages are quoted with `<path>`, `<id>` and `<kind>` in place of what they name.
`<kind>` reads `Freeze` or `Thaw`.

| You asked for | The message | What to do |
|---|---|---|
| A freeze or thaw with `reuse_existing: false` while an identical job runs | `<kind> job <id> over these paths is still in progress, and reuse_existing=false starts a job again only once it has ended. Wait for it to end, or cancel it with state=canceled` | Wait for the job with `bridge_info`, or cancel it. |
| A freeze or thaw over paths that a running job overlaps, one equal to or above the other, where the running job does not match the task | `<kind> job <id> is in progress over <paths>; a second job would skip as busy the files it has not finished, and act on those it has. Wait for it to end, or cancel it with state=canceled` | Wait for it, or cancel it. The check ignores the running job's own exclusions. |
| A freeze or thaw over a running Frozen delete | `Frozen delete <id> is deleting <path>; wait for it to end`, and when the deleted path lies under one of the job's paths, `, or leave <path> out of the job with exclude` | Wait for the delete, or add the deleted path to `exclude`. |
| A Frozen delete over a running freeze or thaw | `<kind> job <id> is in progress over <paths>, which overlap <path>; Qumulo Core starts no Frozen delete over files a freeze or thaw is working on. Wait for it to finish, or cancel it with qumulo.cluster.frozen_job state=canceled and wait for it to stop` | Wait, or cancel the job and wait for it to stop. |
| A Frozen delete of the bridge's own path | `<path> is the whole Frozen bridge, which a Frozen delete cannot cover; give its top-level files and folders in paths, up to 256, or delete the bridge with its files with qumulo.cluster.frozen_bridge state=absent allow_data_loss=true` | Name the top-level files and folders, as [Empty the bridge](#empty-the-bridge-then-remove-it) shows. |
| A Frozen delete of a path that something replaced while the task read it | `<path> was replaced while this task read it: its first read found file ID <first>, and its last read before the start found file ID <last>. Nothing was deleted; look at what is at <path> now and run the task again` | Look at what is at the path now, and run the task again. Nothing was deleted. |
| A Frozen delete of a path whose aggregates read answered `fs_not_a_directory_error` | `<path> could not be read as its first read found it: its aggregates read answered fs_not_a_directory_error, so something at or above it may have changed while this task read it. Nothing was deleted; look at what is at <path> now and run the task again` | Look at what is at the path now, and run the task again. Nothing was deleted. |
| Paths on two Frozen bridges | `<a> and <b> lie on two Frozen bridges; give paths on one` | Use one task per bridge. |
| Paths on another bridge than `mount_path` names | `<path> lies on the Frozen bridge at <other>, not at <mount_path>` | Correct `mount_path` or the paths. |
| A thaw without `restore_days` | `A thaw on AWS needs restore_days: how many days, from 1 to <most>, each file's restored copy stays readable` | Give `restore_days`. |
| A thaw with `restore_days` outside the range | `Give restore_days from 1 to <most>, not <days>` | Give a number from 1 to the bridge's `restore_days_max`. |
| A thaw with `priority: HIGH` on a `DEEP_ARCHIVE` bridge | `AWS restores nothing from DEEP_ARCHIVE at HIGH priority; give STANDARD or LOW` | Give `STANDARD` or `LOW`. |
| A thaw that gives `tier` (Azure only) | `A thaw on AWS makes a temporary copy of each file, and the object stays in its archive class, so it takes no tier` | Leave `tier` out. |
| The removal of a running job's record | `job <id> is in progress; cancel it first with state=canceled` | Cancel the job, wait for it to stop, and remove the record. |
| The removal of a running delete's record | `Frozen delete <id> is in progress; cancel it first with state=canceled` | Cancel the delete, wait for it to stop, and remove the record. |
| The bridge's delete while a Frozen delete runs | `Frozen delete <id> is in progress on <path>; wait for it to finish (...)` | Wait for the delete and run the task again, then again until the cluster has removed the deleted files' data. |
| The bridge's delete while a freeze or thaw runs | `<kind> job <id> is in progress on <path>; wait for it to finish (...), or cancel it ...` | Wait for the job, or cancel it with `frozen_job` and wait for it to stop. |
| The bridge's delete while it still holds files or folders | `the Frozen bridge at <path> still holds files or folders, and Qumulo Core deletes a Frozen bridge without force only when it is empty. ...` | Empty it with `frozen_delete`, as above, or force the delete. |
| The bridge's delete while the cluster still removes deleted files' data (a real run only) | Qumulo Core's `frozen_api_conflict_error` message, then `Run the task again later; allow_data_loss=true deletes the bridge now, ...` | Retry, as the play above does. |
| A create on a license that does not permit `READ_WRITE` bridges (from Qumulo Core 7.11.1) | `a Frozen bridge on AWS needs a license that permits READ_WRITE bridges; the license of <host> permits <level>` | Ask Qumulo to add the level to the license. |

A Frozen delete that is started without `allow_data_loss`, and the bridge's forced delete, are consents:
[A consent flag](respond-to-a-refusal.md#a-consent-flag) says what to read and do.

Paths that lie on no Frozen bridge are handled differently by each module:

- `frozen_job` with `state: started` fails with `<path> is not on any Frozen bridge`.
- `frozen_job` with `state: canceled` or `state: absent`, and `paths` only some of which lie on no Frozen bridge, fails
  the same way, whatever their order.
  With `paths` none of which lie on a Frozen bridge, or a `mount_path` that holds none, it is no change, with a note
  such as `no Frozen bridge holds <path>, so there is no job to cancel`, since a bridge's delete takes its jobs' records
  with it and a play that deletes a bridge and then tidies its job records can run again.
- `frozen_delete` with `state: started` leaves out a path on no Frozen bridge where nothing exists, noting
  `nothing exists at <path>, and no Frozen bridge holds it`, which is how a rerun after the bridge's delete reports no
  change.
  Where something exists, it fails with `<path> is not on any Frozen bridge`.
- `frozen_delete` with `state: canceled` or `state: absent` does not fail on a mixed set.
  It notes `no Frozen bridge holds <path>` for each path on no bridge and acts on the deletes within the paths that lie on
  one.
  When none do, or `mount_path` holds no Frozen bridge, it is no change, with a note.

## Versions

Every module needs Qumulo Core 7.11.0 or later.
Below it, a writing module fails with `managing bridges requires Qumulo Core 7.11.0 or later; <host> runs <version>`,
and `bridge_info` lists each subset under `unavailable_subsets` without failing.
From Qumulo Core 7.11.1 the `availability` subset reads the license's level, and the create checks it before it writes.
On 7.11.0 Qumulo Core refuses a Frozen bridge that the license does not permit, and a real run reports its message.
From 7.11.2 Qumulo Core also reports `availability.frozen`.

## See also

- [Serve a bucket's objects through a bridge](bridges.md): bridges that serve a bucket's objects, and the bucket policy
  a bridge needs.
- [Respond to a refusal](respond-to-a-refusal.md): the consents and the declaration.
- [Refusals and guards](../explanation/refusals-and-guards.md): why a module refuses.
- The modules: [frozen_bridge](../../plugins/modules/frozen_bridge.py), [frozen_job](../../plugins/modules/frozen_job.py),
  [frozen_delete](../../plugins/modules/frozen_delete.py) and [bridge_info](../../plugins/modules/bridge_info.py).
