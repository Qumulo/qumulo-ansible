<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Serve a bucket's objects through a bridge

This page makes a directory on a Cloud Native Qumulo (CNQ) cluster show the objects of an S3 bucket or an Azure Blob
container as files, checks the result, refreshes a file from its object, and removes the bridge.
When you finish, clients of the cluster read the bucket's objects at the bridge's path, and a second run of the play
changes nothing.

## What a bridge is

A bridge is a directory of the cluster that shows the objects of an AWS S3 bucket or an Azure Blob container as files.
It gives clients one of two kinds of access, and the choice is fixed for the life of the bridge: `READ_ONLY`, where
clients read files and change their permissions and other metadata, and `READ_WRITE_EXPORT`, where clients change
anything.
Export to the bucket is not released, so a writable bridge's changes stay on the cluster and never reach the bucket.

Bridges are a preview feature of Qumulo Core: they may change in later releases, and a cluster can create one only
when its license includes bridges or Qumulo has set the cluster up for them.

Three modules do the work: [object_portal_bridge](../../plugins/modules/object_portal_bridge.py) creates and deletes a
bridge, [object_portal_refresh](../../plugins/modules/object_portal_refresh.py) brings one file or directory up to
date with its object, and [bridge_info](../../plugins/modules/bridge_info.py) reads the cluster's bridges.
Frozen bridges, for archiving, have their own page, [Archive files with a Frozen bridge](frozen-bridges.md); they are
not yet supported on Cloud Native Qumulo on Azure.

## Before you start

- Set up the inventory: [Set up an inventory for your clusters](set-up-inventory.md).
  The play below reads each cluster's connection from it.
- Have a CNQ cluster at Qumulo Core 7.11.0 or later whose license includes bridges.
  From 7.11.1, the `availability` subset of `bridge_info` shows the level the license permits, `OFF`, `READ_ONLY` or
  `READ_WRITE`, and `READ_WRITE_EXPORT` needs `READ_WRITE`.
  The play below reads it and stops on `OFF`.
- Use an API user with the `PORTAL_SPOKE_WRITE` privilege, which of the built-in roles only `Administrators` holds.
  The reads need `PORTAL_SPOKE_READ`.
- The parent directory of the mount path must exist, and nothing may exist at the mount path itself, since the create
  makes the directory.

On AWS, also have:

- The bucket.
- A bucket policy that grants the cluster's node role these actions on the bucket and on its objects, the ones Qumulo
  Core's own provisioning grants: `s3:AbortMultipartUpload`, `s3:DeleteObject`, `s3:DeleteObjectVersion`,
  `s3:GetBucketVersioning`, `s3:GetObject`, `s3:GetObjectTagging`, `s3:GetObjectVersion`,
  `s3:GetObjectVersionTagging`, `s3:ListBucket`, `s3:ListBucketVersions`, `s3:PutObject` and `s3:PutObjectTagging`.
- If the cluster's subnet reaches S3 through a gateway endpoint, an endpoint policy that admits the bucket.

For a writable bridge on AWS, also have:

- A versioned bucket.
- An SQS queue in the bucket's region, fed by an EventBridge rule: turn EventBridge on for the bucket, and give the rule
  the source `aws.s3` with the bucket's object events.
  Give the queue a policy that lets the node role receive and delete messages.
  Classic S3 event notifications sent straight to SQS are not read.
- Time for the events to start: S3 begins to send a new bucket's events to EventBridge some minutes after they are
  turned on.

A `READ_ONLY` bridge on AWS may have a queue or not.
Without one, [a refresh](#refresh-a-file-from-its-object) brings a file up to date.

On Azure, have:

- A StorageV2 account with blob versioning and the change feed turned on, and the container.
- The account registered as a managed storage account in an Azure Key Vault that the cluster's nodes can read, with an
  account SAS definition named `SasTokenDefinition` for the resource types container and object, and the permissions
  create, list, read, write, delete, delete previous version and tag.
  The vault's host name is the bridge's `key_vault_hostname`.
- A vault other than the one the cluster was formed with.
  The Qumulo Terraform provider takes every storage account that is registered in the cluster's own vault and kept in
  the cluster's storage resource group as one of the cluster's accounts, and deletes it when the cluster is destroyed.

Azure needs no queue: the bridge reads the account's change feed.

## What a create and a delete do to the cluster

- Each create and each delete pauses file access across the whole cluster.
  Measured on Qumulo Core 7.11.0 with `READ_ONLY` bridges on AWS, the pause was about 5 seconds, and reads sent during
  it waited and then succeeded.
  A play that loops over several bridges pauses the cluster once for each create and each delete.
  Check mode sends no create and no delete, so it pauses nothing.
- On AWS, Qumulo Core 7.11.0 and 7.11.1 do not check that a `READ_ONLY` bridge's bucket exists.
  A typo in the bucket's name still makes a bridge, which deletes normally.
  Read the bridge's directory after the create to see that it holds what you expect.

## Create a read-only bridge on AWS

Put the bucket's URI in the host's variables, with the other settings of the play, so that the play never carries a
literal one:

```yaml
# host_vars/hub01.yml
instruments_bucket_uri: https://example-instruments.s3.us-east-1.amazonaws.com/
```

Save the play as `bridges.yml` in the project directory.
It creates a bridge at `/data/instruments` over the `results/` prefix of the bucket.
The `module_defaults` block hands the inventory's connection variables to each module
([Set up an inventory](set-up-inventory.md#check-the-connection)).

```yaml
# bridges.yml
- name: Serve the instruments bucket's results through a bridge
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
      qumulo.cluster.bridge_info:
        gather_subset: [availability]
      register: bridge_availability

    - name: Stop when the cluster cannot create a bridge
      ansible.builtin.assert:
        that: bridge_availability.bridges.availability.level != "OFF"
        fail_msg: "This cluster cannot hold bridges, or its license does not include them."
      when: "'availability' in bridge_availability.bridges"

    - name: Serve the instruments bucket's results read-only at /data/instruments
      qumulo.cluster.object_portal_bridge:
        mount_path: /data/instruments
        bucket_uri: "{{ instruments_bucket_uri }}"
        key_prefix: results/
        protocol_access: READ_ONLY
        metadata_import: "OFF"

    - name: Read the cluster's bridges back
      qumulo.cluster.bridge_info:
        gather_subset: [object_portal_bridges]
      register: bridge_read
      when: not ansible_check_mode

    - name: Check that the instruments bridge is there, read-only
      ansible.builtin.assert:
        that: >-
          bridge_read.bridges.object_portal_bridges
          | selectattr('mount_path', 'equalto', '/data/instruments')
          | map(attribute='protocol_access') | list == ['READ_ONLY']
        fail_msg: "No read-only bridge is at /data/instruments."
      when: not ansible_check_mode
```

`metadata_import` is `AUTO` or `"OFF"`.
With `AUTO`, each file takes its owner, permissions, ACLs, times and DOS attributes from metadata that a file-copy tool
stored on its object.
With `"OFF"`, none is read and each file takes them from its parent.
Quote `"OFF"`: YAML reads an unquoted `OFF` as false, and the task fails.

Leave `key_prefix` out to cover the whole bucket.
A prefix ends with the delimiter, which is `/` unless you set `delimiter`.

1. Preview the run:

   ```sh
   ansible-playbook -i inventory bridges.yml -l hub01 --check --diff
   ```

   With no bridge at the path, the diff shows the bridge the create would make, with a null `filesystem_uuid`.
   A run in check mode fails every refusal that the module makes before its write, so a path that is taken or a prefix
   that overlaps another bridge shows now.
   It cannot see Qumulo Core's own refusals, such as its probes of the bucket, so a real run can still fail where the
   preview did not.
   If the parent of the mount path does not exist yet, the preview notes it and does not fail.
2. Apply it:

   ```sh
   ansible-playbook -i inventory bridges.yml -l hub01
   ```

   File access across the whole cluster pauses for a few seconds.
   The create task reports `changed`, and the last task passes.
3. Run it again.
   The create task reports `ok`: a bridge at the path that matches the task is no change, and the recap shows
   `changed=0`.

To see the bridge as the cluster holds it, print `bridge_read.bridges.object_portal_bridges` with a `debug` task, or
read the directory from a client.

### A writable bridge on AWS

A `READ_WRITE_EXPORT` bridge over an AWS bucket needs the queue's URL, from the setup under
[Before you start](#before-you-start):

```yaml
    - name: Serve the incoming bucket at /data/incoming as a writable bridge
      qumulo.cluster.object_portal_bridge:
        mount_path: /data/incoming
        bucket_uri: "{{ incoming_bucket_uri }}"
        notification_queue_url: "{{ incoming_queue_url }}"
        protocol_access: READ_WRITE_EXPORT
        metadata_import: "OFF"
```

Add the task to the play's `tasks` and give the two variables in the host's file, as above.
The queue must be in the bucket's region.
Clients can write to the bridge, and those changes stay on the cluster.

### A bridge on Azure

Give the container's URI and the vault's host name, and no queue.
Put `instruments_container_uri` and `bridge_key_vault_hostname` in the host's file, as the AWS bucket's URI is above.
Use this task in place of the AWS one, or at another `mount_path`:

```yaml
    - name: Serve the instruments container's results read-only at /data/instruments
      qumulo.cluster.object_portal_bridge:
        mount_path: /data/instruments
        bucket_uri: "{{ instruments_container_uri }}"
        key_vault_hostname: "{{ bridge_key_vault_hostname }}"
        key_prefix: results/
        protocol_access: READ_ONLY
        metadata_import: "OFF"
```

The URI names the account and the container and nothing after it, such as
`https://example.blob.core.windows.net/example-container`.
Put the path inside the container in `key_prefix`.
Never put a SAS token or a user name in the URI: Ansible logs the option with the task's options, and the module refuses
such a URI.

## Refresh a file from its object

A bridge with a notification queue learns of changes in the bucket from it.
A bridge without one does not, and any bridge can be told now: [object_portal_refresh](../../plugins/modules/object_portal_refresh.py)
brings one file or directory up to date with its object.
Give it the bridge's `mount_path` and the object's full name in the bucket, its key prefix included.
Run the task in a play with the same `hosts` and `module_defaults` header as `bridges.yml`:

```yaml
- name: Bring one result file up to date after a pipeline step rewrote it in the bucket
  qumulo.cluster.object_portal_refresh:
    mount_path: /data/instruments
    key: results/run-17.csv
```

- The `mode` is `MERGE` unless you set it.
  `MERGE` keeps the attributes that were changed on the cluster.
  `OVERWRITE` replaces every attribute the object carries with the object's, so it discards the owners, permissions,
  times and DOS attributes changed on the cluster that the object carries, and leaves the others alone.
  It cannot be undone, and every rerun does it again.
  On a bridge created with `metadata_import: "OFF"`, a refresh changes no metadata, whatever the mode.
- A directory is named by its marker key, which ends with the delimiter, such as `results/2024/`.
  The refresh brings the directory's own entry up to date, and each file under it needs a refresh of its own.
- A refresh of an object that is no longer in the bucket deletes the file.
- Every run reports `changed`, because Qumulo Core's answer does not say whether the file changed.
  A refresh does not pause file access.

Preview a refresh with `check_mode: true` and `diff: true`: it fails the refusals in [When a task is
refused](#when-a-task-is-refused) and shows the plan.

## Remove a bridge

Run the removal in a play of its own with the same header as `bridges.yml`, not in `bridges.yml` beside the create,
which would then create and remove the bridge on every run.

```yaml
- name: Stop serving the instruments bucket at /data/instruments
  qumulo.cluster.object_portal_bridge:
    mount_path: /data/instruments
    state: absent
```

Removing a bridge pauses file access across the cluster, as a create does.

- A `READ_ONLY` bridge needs nothing more, and loses only the owners, permissions and other metadata that were changed
  on the cluster.
  The data stays in the bucket.
- A `READ_WRITE_EXPORT` bridge needs `allow_data_loss: true`, and loses every change clients made on it.
  Since export to the bucket is not released, that is every change.
  Without the flag the task fails before any write;
  [Delete a bridge that holds client changes](respond-to-a-refusal.md#delete-a-bridge-that-holds-client-changes) says
  what to do.

  ```yaml
  - name: Remove the incoming bridge, giving up the changes clients made on it
    qumulo.cluster.object_portal_bridge:
      mount_path: /data/incoming
      state: absent
      allow_data_loss: true
  ```

A removed bridge leaves any SMB share or NFS export on its path pointing at nothing, and the modules neither warn nor
refuse.
Remove the share with [smb_share](../../plugins/modules/smb_share.py) and the export with
[nfs_export](../../plugins/modules/nfs_export.py) first.

## Change a bridge

The module never changes a bridge, since every field of it is fixed when it is created.
A task that gives another value for a field fails before any write, in check mode too, and names each field with the
bridge's value and the task's.
To change one, remove the bridge as above and create it again with the new options.
[A declaration](respond-to-a-refusal.md#a-declaration) covers the refusal.

## When a task is refused

The module refuses before it writes, in check mode too, unless the row says otherwise.
Each message below is written with `<path>`-style placeholders for what your task fills in.

| The message | What to do |
|---|---|
| `<host> cannot hold bridges: Qumulo Core holds them only on an object-backed cluster, such as Cloud Native Qumulo, and its protection system is <type>` | The cluster is not object-backed, as an edge is not. Use a Cloud Native Qumulo cluster. |
| `the license of <host> does not include bridges (bridge availability reads OFF); Qumulo adds them on request` (from Qumulo Core 7.11.1, an AWS bucket) | Ask Qumulo to add bridges to the license. |
| `the license of <host> permits only READ_ONLY bridges` (from Qumulo Core 7.11.1, a `READ_WRITE_EXPORT` create over an AWS bucket) | Create a `READ_ONLY` bridge, or ask Qumulo for the `READ_WRITE` level. |
| `<path> already exists and is not a bridge; a bridge's create makes its directory, so give a path where nothing exists` | Give a `mount_path` where nothing exists. |
| `the parent <parent> of mount_path does not exist; create it first, for example with qumulo.cluster.directory` | Create the parent. In check mode the module only notes `the parent <parent> of mount_path does not exist yet; an earlier task must create it before this one runs`, since an earlier task may create it. |
| `<path> lies inside the bridge at <other>; a bridge cannot be mounted inside another` | Mount the bridge outside every other bridge. |
| `bucket_uri <uri> with key_prefix <prefix> overlaps the bridge at <other> (key_prefix <other prefix>); a bridge moves when a directory above it is renamed, so give mount_path=<other>, or a key prefix that does not overlap` | Two bridges on one bucket cannot have overlapping prefixes, and a bridge with no prefix overlaps every other bridge on its bucket. `<other>` is where the other bridge is now, which may not be where you created it, since renaming a directory above a bridge moves it. Use that `mount_path`, or give a prefix that does not overlap. |
| `the bridge at <path> is a Frozen bridge; manage it with qumulo.cluster.frozen_bridge` | A Frozen bridge is at the path. Use [Archive files with a Frozen bridge](frozen-bridges.md), or another path. |
| `no bridge is at <path>` (a refresh) | The path is not a bridge's directory. A path inside a bridge is not a bridge: give the bridge's own `mount_path`. |
| `key '<key>' lies outside the bridge's key prefix '<prefix>'` (a refresh) | Give the key with the key prefix in front of it, as the object is named in the bucket. |
| `key '<key>' is the bridge's key prefix, which names the bridge's own directory; a refresh of it changes nothing` (a refresh) | Name a file or a directory under the prefix. |
| `key '<key>' has an empty name where the bridge's key prefix ends, so it names no file or directory on the bridge; a refresh of it changes nothing` (a refresh) | The delimiter follows the prefix at once, as in `results//run-17.csv`. Remove the extra delimiter. |
| `key '<key>' begins with the delimiter '<delimiter>', so its first name is empty and it names no file or directory on the bridge; a refresh of it changes nothing` (a refresh, on a bridge with no key prefix) | Give the key without the leading delimiter. |

Qumulo Core 7.11.0 and 7.11.1 answer a refresh of the last three kinds of key with success, having done nothing.

The refusal of a field that differs from the bridge's and the consent for a writable bridge's delete are in
[Respond to a refusal](respond-to-a-refusal.md).

## Versions

- Every module needs Qumulo Core 7.11.0 or later.
  The writers refuse a cluster below it with `managing bridges requires Qumulo Core 7.11.0 or later; <host> runs
  <version>`, and `bridge_info` lists each subset it could not read under `unavailable_subsets`.
- From 7.11.1, the `availability` subset of `bridge_info` reads the license's level, and with it `object_portal_bridge`
  checks the license before an AWS create.
  On 7.11.0 and for an Azure container, Qumulo Core's own refusal of a create is what a license that does not include
  bridges produces.
- From 7.11.1, Qumulo Core refuses a store that is neither an AWS S3 bucket nor an Azure Blob container.
  Qumulo Core 7.11.0 would store such a `READ_ONLY` bridge, and the cluster could not then start, so on 7.11.0 the
  module refuses it itself: `bucket_uri names neither an AWS S3 bucket nor an Azure Blob container; before 7.11.1 this
  collection sends only those`.

## See also

- [object_portal_bridge](../../plugins/modules/object_portal_bridge.py),
  [object_portal_refresh](../../plugins/modules/object_portal_refresh.py) and
  [bridge_info](../../plugins/modules/bridge_info.py) list every option and return value, and
  `ansible-doc qumulo.cluster.<module>` shows them.
- [Declare common settings in the inventory](inventory-recipes.md#declare-bridges-in-host_vars-and-loop-over-them) declares
  several bridges in a host's file and loops over them.
- [Edges, hubs and portals](../explanation/edges-and-portals.md) explains how a bridge differs from a portal.
- [Refusals and guards](../explanation/refusals-and-guards.md) explains why a module refuses a change to a bridge
  instead of making it.
- [What capture and clone read and write](../reference/capture-and-clone.md) says what each leaves out.
