<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# State management

This page explains how a declaration in the inventory becomes a change on a cluster, and why the collection works that way.
It covers what an unset variable means, how lists and dictionaries are read, how a capture turns a running cluster into an inventory, what check and diff mode show, how an object is found without its id, how a write is sent, what happens when a connection drops, and why some operations and some values need a rule of their own.

## The model: declare, read, compare, write, read back

The inventory says what a cluster should hold.
The cluster says what it holds.
The collection keeps no third record of what it applied.
Each run reads the cluster, compares what it read with the declaration, writes only what differs, and reads the object back to check the write took effect.
The records the collection does keep, such as a rebuild's or an upgrade's, describe a procedure in progress and not the configuration ([the artifacts directory](architecture.md#the-artifacts-directory) says where they go).

Most modules that manage an object share one implementation of this loop in [resource.py](../../plugins/module_utils/resource.py).
A module only says how to find its object, how to turn the cluster's answer into the shape of its own options, and how to write.
The shared code decides whether a write is needed, so check mode, diff and the read-back behave the same for every such module.

Without a record of past runs, every comparison needs two things.
One is a key that finds the same object on every run, which [Keys, not ids](#keys-not-ids) covers.
The other is a form of each value that the cluster returns the way it was sent, which [Comparing in the form the cluster reads back](#comparing-in-the-form-the-cluster-reads-back) covers.
Where either is missing, the collection says so in a rule, in a refusal, or in an entry of the [gap register](../reference/gaps.md) or the [quirk register](../reference/quirks.md).

The order in which [cluster_baseline](../../roles/cluster_baseline/) applies the areas is a separate matter, and [The order of areas](architecture.md#the-order-of-areas) owns it.

## Unset means unmanaged

An area whose `qumulo_*` variable is unset is left alone, and so is an option a module is not given.
`cluster_baseline` skips the step of an undeclared area.
A variable set to null, such as `qumulo_ad: ~`, declares nothing to the [ownership check](terraform-ownership.md#why-a-declared-area-is-refused-not-skipped), whatever its type.
A variable set to null, other than a [connection variable](../reference/variables.md#connection) (that section says what its null does) or one of `clone_edge.yml`'s own `clone_edge_*` variables, also counts as unset, whatever its type, to every step that reads it in `cluster_baseline`, [edge_rebuild](../../roles/edge_rebuild/), [cluster_upgrade](../../roles/cluster_upgrade/), [replication_failover](../../roles/replication_failover/), [edge_cache_resize](../../roles/edge_cache_resize/), the restore of [replication_pair](../../roles/replication_pair/), and the playbooks [upgrade.yml](../../playbooks/upgrade.yml), [edge_license_complete.yml](../../playbooks/edge_license_complete.yml), [replication_restore.yml](../../playbooks/replication_restore.yml), [replication_failover.yml](../../playbooks/replication_failover.yml), [clone_edge.yml](../../playbooks/clone_edge.yml) and [capture.yml](../../playbooks/capture.yml).
The step it gates is skipped, a list reads as empty, a scalar is left out of the module call, and a setting whose default the role computes takes that default.
The exception is a variable whose argument specification gives it a default or requires it, which Ansible's role argument check refuses when it is null, before any task runs; [the variables reference](../reference/variables.md#areas) names those of `cluster_baseline`.
A key of a dict variable set to null, such as `qumulo_capacity: {free_threshold: ~}`, reads as left out too, in the same steps and in the capacity gate of `replication_pair`.
So `qumulo_time.use_ad_for_primary: ~` does not turn the Active Directory time source off, `qumulo_ssl.ca_path_after: ~` does not switch the run's certificate verification, nor waive the certificate step's refusal, and `qumulo_portal.roots: ~` reads as no roots.
Two kinds of key are the exception.
Ansible's role argument check refuses null, with `Validation of arguments failed` before any task runs, for a key whose argument specification lists choices, as it does for a top-level variable with a default; [the variables reference](../reference/variables.md#areas) names those keys.
A key the specification requires passes that check when it is null, since the key is present and its type, a string or raw, takes null, so `cluster_baseline` refuses such a key itself before it writes anything, the predestroy phase and preconditions of `edge_rebuild` before they read or form the edge, and `edge_cache_resize` before it reads the edge; [the variables reference](../reference/variables.md#areas) names them.
A key of an entry of a list variable set to null, other than a required one, reads as left out too, so a `qumulo_directories` entry's `mode: ~` reads as no mode and `purge: ~` on a `qumulo_local_groups` entry reads as false.
The role argument check refuses a null entry key whose argument specification lists choices or gives a default, such as an entry's `state` or the replication entry's `strict_capacity`, as it does for a top-level variable with a default; [the variables reference](../reference/variables.md#areas) says what each other key reads as and names the refused ones.
A null is not an empty list: `qumulo_user_defined_mappings: []` removes every mapping, and an empty list declares its area to the ownership check, while null declares nothing and skips the step.
A host's `qumulo_ad: ~` in `host_vars`, over a `qumulo_ad` in `group_vars`, opts that one host out of the area.
[nfs_export](../../plugins/modules/nfs_export.py), [smb_share](../../plugins/modules/smb_share.py) and [snapshot_policy](../../plugins/modules/snapshot_policy.py) each say that options left unset are not managed, so an existing object keeps the values it has.
[dns_settings](../../plugins/modules/dns_settings.py) keeps the servers and search domains it is not given.

The inventory is rarely the whole truth about a cluster, and the rule lets it be partial without harm.
A new cluster already holds objects nobody declared: the users `admin` and `guest`, the groups `Users` and `Guests`, the SMB share `Files` and the NFS export `/`.
Terraform may own part of the cluster ([Terraform ownership](terraform-ownership.md) says which parts and why).
On an edge, the data inside a spoke root belongs to the hub.
If silence meant "remove", declaring one share would put all of these at risk.

The rule trades away one thing.
Omission carries no intent.
A setting that is left unset and that someone changes by hand stays changed, and no run reports it, because the collection never compared it.
To have the collection hold a value, declare it.

Unset is not empty.
An empty list is a declaration: `dns_settings` clears a list it is given empty, and `user_defined_mappings` with `[]` removes every mapping.
Which one a variable holds is a decision about intent, and the collection never infers it.

Where a declaration meets an area that belongs to Terraform, the baseline stops before it writes anything.
That check is step 2 of the role.

### A declared portal type is applied on every run

The rule has a converse: a declared value is compared on every run, and a difference is written back, so a change made by hand to a declared setting is undone by the next run, which a check run with diff shows beforehand.
The portal's type is the case where that matters most, because pausing is deliberate.
`qumulo_portal.type`, and the `portal_pair` role's `portal_pair_type`, take `read_write` (the default when `qumulo_portal` is declared without a type), `read_only`, `paused` and `suspended`, and the role names the type to `portal_hub` on every run.
A portal that someone paused by hand while the inventory says `read_write` is therefore returned to `read_write` by the next run.
The collection holds a portal paused when the inventory declares it paused.
A cluster whose inventory declares no `qumulo_portal` is left alone, as an unset area is ([Edges and portals](edges-and-portals.md#paused-and-suspended-portals) has the rest).

## Lists add, dictionaries set the keys they give

The same idea decides how a list or a dictionary is read.

A **list of objects** adds to what the cluster holds.
A share, export, quota, snapshot policy, directory, bucket, policy, key, user or group that the list leaves out stays as it is.
To remove one, declare it with `state: absent`.
Removal is a statement in the inventory, so a deleted line in a YAML file never deletes an object on a cluster.
Deleting is also where data is lost, and the collection asks for it by name.

Two lists can take members away, and only when asked.
An item of `qumulo_local_groups` or `qumulo_role_members` with `purge: true` makes its `members` the whole set.
A membership is a relation between objects that already exist, so removing one deletes no data, but the cluster may hold members that something else put there.
Hence the flag is per item and opt-in, and the modules keep what the server requires.
A user whose primary group this is always stays in a local group, and the local `admin` and `system` users always stay in `Administrators`.

Tenants follow the list-of-objects rule: a tenant that `qumulo_tenants` leaves out stays, and `state: absent` deletes
one, after the networks, shares, exports and overrides declared under it.
A share or export that several tenants carry is declared once, in a shared entry with `tenants`, and the entry acts
only on the pairs of a tenant and a name that it claims.
A tenant that leaves an explicit `tenants` list keeps its copy until a `state: absent` entry names that pair, so the
list adds like every other, and `tenants: all` is the form in which a tenant leaves through its own `state: absent`.
A tenant's [smb_settings](../../plugins/modules/smb_settings.py) and [nfs_settings](../../plugins/modules/nfs_settings.py) follow the dictionary rule below, with one more word: `inherit` removes the
override, and leaving the key out leaves it as it is.
[Tenants and the continuity rule](multitenancy.md#why-the-baseline-removes-a-deleted-tenants-content-first) gives the
reasons.

A few lists are **complete sets**: what the list leaves out is removed.
They are the network list in `qumulo_network`, which becomes the whole set together with the networks that the tenants
declare once one present tenant declares `networks`, `qumulo_user_defined_mappings`, the DNS servers and search domains, `qumulo_dns.lookup_overrides`, the cipher suites of `qumulo_ssl_ciphers`, and a bucket's policy, which is one document whose missing statements are removed.
Each of these is one document or one ordered value in the REST API, which reads and writes it as a whole.
An entry has no route or id of its own to add or remove it by, so the declared list is the value the module writes.
Order is part of three of them: the DNS servers, compared in the order the cluster asks them, the search domains, in the order they are appended, and the cipher suites, in the order the cluster prefers them.

A **dictionary variable** such as `qumulo_smb_settings` sets only the keys it gives.
The cluster keeps its values for the rest, which is the same rule as an unset option.
A list inside such a dictionary is one setting, so `qumulo_dns.servers` and `qumulo_dns.lookup_overrides` are each the whole list.

Do not confuse that rule with Ansible's.
Across inventory files, Ansible's default is that a dictionary set at a higher precedence replaces the lower one whole.
A host that sets `qumulo_capacity` must therefore give every key it needs, whatever its group gave.
The first rule decides what a module sends to the cluster, and the second decides what the module is given.
[Inventory variables](../reference/variables.md#precedence) lists the precedence, and [Set up an inventory for your clusters](../how-to/set-up-inventory.md) shows where to put a variable.

## Capture and adoption

A cluster you already run holds settings the inventory does not know yet.
[capture_info](../../plugins/modules/capture_info.py) reads them and returns them as the `qumulo_*` variables of the baseline, in the shape the role passes to its modules.
Because the shape is the baseline's own input, a check run of the baseline from a capture changes nothing.
That is the point of the shape, and it is why [identity_info](../../plugins/modules/identity_info.py) and the other `*_info` modules return each area in the shape of the module that manages it, and list users and groups by name and role members as trustee strings, never by server id.

A capture declares only what something names.
It declares a directory when a share, an export, a quota, a snapshot policy, an S3 bucket, the S3 base path or a replication target names it, and the directories above one, the root included.
No other directory can be told from data the cluster merely holds.
Declaring every directory would turn data the cluster merely holds into configuration.
A directory whose mode cannot express its ACL is captured with the ACL in place of the mode, for the reason given in [One fact, declared once](#one-fact-declared-once).

A capture writes no secret.
Some values the cluster never returns, and the capture names each one under `supply` for the inventory to provide: local passwords, the certificate and its private key, the Active Directory join credentials, the keytab of a standalone Kerberos KDC, a Nexus join key and a license document the cluster does not hold.
One-shot operations are not configuration and are not captured: forming a cluster, applying a license document, clearing a cache, taking a snapshot.
Neither are the home directories and attributes of identities the cluster does not own, because the cluster lists no identity that has attributes ([G-ID-ATTRIBUTES](../reference/gaps.md)).

**Adoption is a one-time import.**
[playbooks/capture.yml](../../playbooks/capture.yml) with `qumulo_adopt=true` writes the capture into the inventory once.
From then on the inventory is the source of truth, and nothing replays a capture.
Adoption never rewrites an existing `host_vars` file, because that file is yours by then.
A `host_vars` file outranks the variables of the Terraform inventory plugin, so adoption leaves out every variable the plugin defines and every area Terraform owns.
[Adopt a cluster you already run](../how-to/adopt-a-cluster.md) has the procedure.

An edge's rebuild replays the inventory and never state read from the edge it destroys.
Because the inventory is the only source, the rebuild can check, before it destroys anything, that the inventory declares everything the edge holds.
A replay that read the old edge would leave nothing to check against.
The preflight fails when the edge has tenants, tenant networks, unbound networks, shares, exports, quotas, snapshot policies, users, groups or portal roots that the inventory does not declare, unless `edge_rebuild_ignore_drift` accepts losing them.
[Rebuilds](rebuilds.md) explains the replay.

### Cloning

A clone reads a source cluster's capture and derives the `host_vars` of a new cluster that is to take the source's configuration.
[clone_host_vars](../../plugins/modules/clone_host_vars.py) connects to nothing.
It copies configuration and no data, and a replication relationship is the way to copy data.
[Architecture](architecture.md#reading-deriving-and-then-writing-the-clone) shows how the playbook strings the pieces together, and [What capture and clone read and write](../reference/capture-and-clone.md) lists what each variable becomes.

The module gives each variable a rule of its own, and a variable without a rule fails the module.
The failure is deliberate.
A variable that a later release of the collection adds to the capture is never copied unseen, because the first clone that meets it stops and names it.

What the module leaves out, it leaves out because the value belongs to the source.

- The portal, each replication relationship and the network are left out.
  The peer's record of a portal or a replication relationship is the source's, and so are the addresses.
- The CloudWatch audit destinations name a log group and region in the source's AWS account.
- `qumulo_authoritative_dns` is copied without `enabled` and `fqdn`, because the name is the source's.
- `qumulo_saml` is left out, because its `cluster_dns_name` is the source's Web UI address, for which the identity provider's application was set up.
  When the source requires Active Directory users to sign in through the identity provider, the clone's users sign in with a password until the clone's own `qumulo_saml` is declared.
- `qumulo_s3_access_keys` is left out, with a note for each key, because the source's S3 clients hold the source's secrets.
  The clone's keys are its own to declare ([Values the cluster shows once](#values-the-cluster-shows-once)).

A variable that the clone's inventory already defines outside the file `clone_host_vars` writes is left out too, with a note.
A `host_vars` file outranks the inventory, so writing it would mask the inventory's value from then on.
One exception keeps the rest: a variable whose inventory mapping holds only the variable's secrets, such as a `qumulo_capacity` holding only `license_document`, is kept.
Leaving it out would lose the source's other settings, so the module keeps it and says that the file's mapping now outranks the inventory's.

## The zero-diff gate

The collection is safe to let change a cluster once a check run shows it agrees with the cluster.
A check run reads the cluster, compares it with the inventory and reports what it would change, without changing anything.
Right after adoption it should report nothing.
That is the zero-diff gate: an inventory that shows no change against the cluster it came from is one you can trust to change it.

The gate exists because of the rule that unset means unmanaged.
An inventory may be partial, but whatever it does declare is a claim about the cluster, and the first write acts on every claim that is wrong.
The gate turns each wrong claim into a diff that you read before anything is sent.
Once the gate is passed, a change to the cluster is a change to the inventory, the check diff shows exactly that change, and the real run writes that change, provided nothing else changed the cluster in between.

A diff at the gate means one of three things.
You edited the inventory since the capture.
The cluster changed since the capture.
Or the module cannot compare the value, which [Comparing in the form the cluster reads back](#comparing-in-the-form-the-cluster-reads-back) covers.

Two things can look like a diff and are not one.
The license step reads the license when `qumulo_capacity` is declared, and a cluster without a license for its UUID gets a message that says what the license needs.
That is a hand-off and not a change ([Licensing and capacity](licensing-and-capacity.md) explains it).
And a step whose variable is unset reports `skipping`, which is the rule above made visible.

[Your first cluster](../tutorials/first-cluster.md) walks the gate on a cluster you already run.

## Check and diff

Check mode stops before the write.
The module reads, compares and builds the same result it would build for a real run.
It skips only the request that changes the cluster, so `changed` in a check run says what a real run would change.
Diff mode adds the before and after, in the option shape, to the result.
A value the cluster never returns is not shown: the diff says `changed, not shown` and lists the keys.

Because every module compares before it writes, a real run against a cluster that already matches its inventory changes nothing, apart from the exceptions below, and a rerun after a failure picks up where the first stopped.
This is the property that lets a pipeline run the check in one job and the apply in a later one, after someone has read the check's output ([Run the playbooks from a pipeline](../how-to/pipeline.md)).
It has a consequence.
The apply is not a replay of the check, because nothing is saved between them.
The apply reads the cluster again and writes whatever differs then, so a cluster that changed between the two jobs gets the change that is due at the second read.

A check run is a prediction, not a rehearsal.
Each module reads the cluster as it is, and a step that depends on an earlier step's write sees the cluster without that write.
A module then reports what it cannot know and does not fail on it.
[s3_settings](../../plugins/modules/s3_settings.py) notes a base path that does not exist yet and that an earlier task must create, [role_member](../../plugins/modules/role_member.py) notes a role that an earlier task may create, and [local_group](../../plugins/modules/local_group.py) reports a user who does not exist yet as a change with a note.
These notes come back in the `notes` key of the module's result.
A role predicts where it can: in a check run, the replication step takes the edge's license step's prediction in place of reading a license that the license step has not applied yet.

There are two kinds of check run, and the roles tell them apart.
`--check` sets `ansible_check_mode`.
The `check_mode:` keyword on a play or a task does not.
`cluster_baseline` takes `cluster_baseline_check_mode` for the keyword's case, and [playbooks/clone_edge.yml](../../playbooks/clone_edge.yml) sets it from `clone_edge_check_only`.
The [portal_pair](../../roles/portal_pair/) and [replication_pair](../../roles/replication_pair/) roles read `ansible_check_mode` alone and skip the pairing only under `--check`, so the clone playbook refuses a check-only run for a target that declares a portal or replication relationships and points to `--check --diff`, which skips the pairing correctly.
The distinction matters because some steps would otherwise wait for a result that a check run never produces.

A check run can be the whole of what a playbook offers.
The [edge_cache_resize](../../roles/edge_cache_resize/) role under `--check` only reports the route it would take and the inputs it read.
The `edge_predestroy` playbook under `--check` drains nothing and writes no record: the record says an edge was safe to destroy, and a run that changed nothing must not leave evidence that it did.

Diff mode shows state that is hard to compare by eye.
A check run with diff shows an ACL that drifted from the declared one, with the entries the cluster holds.
Replication runs both of its modules in check mode first and reports every unmet condition of both sides before any write on either cluster ([Replication](replication.md) explains why).

## Comparing in the form the cluster reads back

A write is only as idempotent as the comparison that decides it.
The cluster often returns a value in another form than the one it was sent in, and a module that compared the two as strings would report a change on every run.
So each module compares in the form the cluster reads back, and many of them also verify the write in that form.
The shared code reads the object after a write and fails with `did not converge` when the cluster shows other values than the declared ones.
A module that passes its own read-back therefore reports no change the next time.

Examples, from the plain to the specific:

- Address ranges are compared as sets of addresses, so `10.1.1.20-21`, `10.1.1.20-10.1.1.21` and the two single addresses are the same.
  A netmask of `24` is `255.255.255.0`.
- The cluster adds one TLS suite of its own to the end of each cipher list that leaves it out.
  [ssl_ciphers](../../plugins/modules/ssl_ciphers.py) adds them the same way before it compares, so a second run changes nothing ([QUIRK-060](../reference/quirks.md)).
- An NFS user id with leading zeros, such as `uid:0065`, is written as the decimal 65.
  The module drops the zeros before it compares and sends, because the cluster would read a leading zero as octal and store a different user.
- The cluster reads a multipart upload interval back in the largest unit it fits, rounding down.
  `s3_settings` compares in that form.
  It refuses an interval that would read back as a shorter one, such as `36hours`, which reads back as `1days`, before it sends any request, because the module could never tell whether that value is set.
- The cluster reads an S3 bucket policy back with its own names for the principals, and may name a principal outside the trustee grammar.
  [s3_bucket_policy](../../plugins/modules/s3_bucket_policy.py) sends each principal as the identity it resolves to, so `uid:1000` is stored and read back as `sid:S-1-5-88-1-1000`.
  It then finds each principal that comes back through the identity routes, and fails, naming the principal and the cluster's answer, when it cannot resolve it, as for a name no identity holds or more than one identity source holds.
  It resolves identities again on every run, because local identities change when a cluster is rebuilt.
  The actions in a statement compare as a set, and the principals by the identity they resolve to, so `Everyone` and the cluster's `world:Everyone` are one principal.
  A declaration in either form therefore reports no change.

Some values cannot be compared at all, because the cluster never returns them.
A local user's password is written and not read.
The collection cannot tell whether the stored password matches the declared one ([G-PASSWORD](../reference/gaps.md)).
With `update_password: on_create`, the default, the password is sent when the user is created.
With `update_password: always` it is sent on every run and reported as a change each time, so a baseline that declares it never reaches `changed=0`.
That is the only thing a baseline sends on every run.

## One fact, declared once

Two views of one fact must not both be declared, because each would undo the other on every run.

An ACL and a POSIX mode are the example.
Setting a mode rewrites the directory's ACL to match it, and writing an ACL changes the mode the cluster reports ([G-FS-ACL-MODE](../reference/gaps.md)).
If an inventory declared a mode with [directory](../../plugins/modules/directory.py) and a different ACL for the same path with [file_acl](../../plugins/modules/file_acl.py), one run would write the mode and a second would restore the ACL, and neither would converge.
So a path gets a mode or an ACL, never both, and the baseline refuses a path that has both before it writes anything.
A capture declares an ACL in place of the mode only when setting the mode would leave a different ACL.
A mode is enough for owner, group and everyone.
Deny entries, inheritance and more trustees need an ACL.

The rule that an area has one owner is the same idea at a larger scale.
Terraform and the collection must never fight over one setting, so a variable is refused when its area belongs to the other side.

## Keys, not ids

The cluster assigns ids to the objects it holds, and the ids change when a cluster is rebuilt and differ between clusters.
An inventory that named an object by id would be wrong after the first rebuild, and a capture that wrote ids would write values that mean nothing on the clone.
So each module finds its object by a key that the inventory can state and that survives a rebuild, and resolves the cluster's id from the key on every run.

- A share is found by its name, without regard to case as the cluster matches it, and by its tenant when given.
  An export is found by its export path, and by its tenant when given.
- A tenant is found by its name, compared exactly, and never by its id.
  The cluster numbers tenants in the order it creates them and never reuses a number, so a tenant deleted and made again
  has a new id and a rebuilt cluster numbers them from the start.
  A rename is declared with `previous_name`, since a name that no tenant has would otherwise be a create.
  A network's tenant is its tenant's name, `tenant`, and so is a share's or an export's: the result of a share, export or network carries the name and no id.
  (`network_config`'s `expected` and `observed`, and the sessions of `smb_info`, show the cluster's own form, which has `tenant_id`.)
  Release 0.3.0 removed `tenant_id`, which the collection now refuses wherever a task or an inventory sets it, and a capture never wrote an id.
- A local user and a local group are found by name, without regard to case as the cluster matches it.
  Trustees, in role members and in bucket policies, are named and resolved on every run.
  [identity_attributes](../../plugins/modules/identity_attributes.py) names the identity and resolves it on every run.
- A snapshot policy is found by its name.
  [snapshot_info](../../plugins/modules/snapshot_info.py) returns a policy in the option shape of `snapshot_policy`, so it carries its name and no id.
- A quota is found by the path of its directory.
  The REST API names a quota by the directory's id, so the module resolves the path to the id on every run and never keeps it.
- A replication relationship is found by its source path, the target cluster's UUID and the target path, never by a server id.
  The address and port the source reaches the target at are settings, so a relationship made by hand at another address of the same target is adopted with one change.
  After a create, the module reads which cluster the address reached and deletes the new record at once if it is not the declared target.
- A frontend network is the exception.
  Its id is chosen by the client and is stable across runs, so the inventory states it.

A relationship also names its other side by inventory host.
A portal names its hub, and a replication relationship names its `target`, as an inventory host and never as a UUID or an address.
The host entry carries the UUID and the addresses, so when an edge is rebuilt and gets a new UUID, the relationships that name the host follow the host entry.
This is why a capture writes a portal's hub and a replication target as inventory hosts, and leaves out one that no inventory host names.
The addresses a portal or a replication source reaches the other side at are declared as settings, because the cluster records only the other side's addresses ([Edges and portals](edges-and-portals.md) and [Replication](replication.md) go into which address to choose).

A snapshot has no key the inventory can state.
The cluster prefixes each snapshot's name with an id it generates, `<id>_<name>`, so a name alone never finds a snapshot.
For that reason a run of [snapshot](../../plugins/modules/snapshot.py) takes another snapshot every time, which [Actions are not settings](#actions-are-not-settings) explains.

The one identity the collection does check by value is a cluster's UUID.
Every module that connects reads it before it sends credentials, when `expected_cluster_uuid` is set, as the connection takes it from the host's `qumulo_cluster_uuid` ([The identity guard](authentication.md#the-identity-guard)).
A rebuilt edge has a new one, and the rebuild report gives it as a `host_vars` patch to apply.

## How a write is sent

A comparison that finds a difference leads to a request, and the form of the request is also part of the model.

**If-Match.**
By default a module reads an object together with its ETag and sends its change with that ETag as `If-Match`.
If another client changed the object between the read and the write, the cluster refuses the write with HTTP 412.
The module then reads again, builds its change again, and tries again, up to three attempts.
Some writes are not retried.
[security_key](../../plugins/modules/security_key.py) sends three writes once, each with the ETag of the read just before it: the replacement of a public key, the PATCH of the comment or of `enabled` after a replacement, and the PATCH that disables a key the task has just created.
The collection never replaces key material over another client's concurrent change, never writes to a key whose public key another client replaced after the task read it, and never changes a key it has just registered or replaced over another client's change.
A rerun makes the change deliberately, from a fresh read.
A 412 on one of the three fails the task with a message that says what the task had done and what it had not, and with the 412's `status` and `error_class`; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives the messages.
A delete that carries the ETag the module read is retried too, up to three attempts in all, for `smb_share`, `nfs_export`, [role](../../plugins/modules/role.py), [tenant](../../plugins/modules/tenant.py), [audit_destination](../../plugins/modules/audit_destination.py), the source record of [replication_relationship](../../plugins/modules/replication_relationship.py), and the tenant overrides of `smb_settings` and `nfs_settings` with `tenant` and `state: inherit`.
After a 412 the module reads the object again by its id, never by its name, runs again on that read the checks it ran before the first DELETE, and deletes again with the re-read's ETag.
A change that no check looks at does not stop the delete, since the task said absent.
What the re-read must still show, besides an object that exists:
- `smb_share` and `nfs_export`: the task's name, with the case ignored, or the task's export path, and the task's tenant, or the tenant of the first read when the task names none.
  These are the checks the retry of an update makes.
  The first read by id is judged by them too, so a share or export renamed or moved to another export path between the module's list and that read, or moved to another tenant when the task names its tenant, is not deleted.
- `role`: its members are read again, and a member another client added is refused with the first attempt's message, `... has N member(s) ... remove them with qumulo.cluster.role_member first`.
- `tenant`: the task's name, which the first read by id is also judged on.
  The tenant list is read again just before each DELETE, the first included, after the read by id and before the checks.
  The refusal to delete the last tenant counts that list.
  The refusal while the tenant holds a network (from the read by id), share or export, and the read of the overrides for `removed_overrides`, run on their own reads made then.
  After a 412 the continuity rule runs again too, and judges the re-listed bindings on the network document as the re-read finds it, not on the one read before the first DELETE.
  The listener-rebind warning after the DELETE (G-TENANT-LISTEN) counts that list, so a tenant another client created or deleted before the DELETE gives no missing or false warning.
  A run that reaches the DELETE reads the list once more; check mode, and a run that finds no tenant or is refused on its first read, do not.
  A list that no longer holds the tenant is another client's delete, which the lookup by the task's key decides, as below.
- `audit_destination`: the task's name, which the first read by id is also judged on, and the [`terraform_owned_areas`](terraform-ownership.md#parts-of-an-area-dnsfqdn-and-auditcloudwatch) refusal on the re-read's type.
- `nfs_settings` with `state: inherit`: the refusal of an inherit that would turn NFSv4.1 on from the global settings over the tenant's nested exports (QUIRK-114), judged on the re-read override and on the global NFS settings read again after the 412, since a change to the global settings does not move the override's ETag.
  `smb_settings` has no check.
- `replication_relationship`: the record's status is read, just before the first DELETE and again after a 412, and the test that chose the record for deletion runs again on each read.
  A source record's ETag covers only its configuration (the target address and port, `replication_enabled`, the blackout windows and their timezone, the mode and the like), not its state, its target cluster or its last job's error, so another client's change to those alone gets no 412, and the read before the DELETE is what catches it.
  For `state: absent`, the record has this relationship's paths and a target UUID of the declared or a previous UUID.
  For a leftover, or a record that a create replaces, it is an ENDED record of this key or a changed peer.
  For `create: false`, it is a changed peer of a previous UUID that is at the declared address or unreachable.
  For the withdrawal of a create that reached the wrong cluster, its target UUID is still not the declared one.

A re-read that passes is deleted with its ETag, and with `--diff` the diff's before is that re-read, as in the updates below, except in `replication_relationship`, whose before stays the module's first read.
A re-read that shows another name, export path or tenant deletes nothing, and the task fails as an update's does, naming the delete.
A re-read that fails a check fails the task with that check's own message, and a record that no longer passes the test of `replication_relationship` fails it with a message that names the record as it now is.
[Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives these messages, and when such a failure reports a change.
A re-read that answers 404 is another client's delete, as the rule for a delete that another client has already done, below, says.
When every attempt answers 412, the task fails with the 412 as it is.
Where a write is retried, a module that writes a settings document builds it again from the re-read and the options the task sets, so a value another client gave an option the task leaves unset stands, and an option the task sets that another client changed is written back.
For a settings document, if the read after a 412 shows that another client already set every option the task sets, nothing is written.
[filesystem_settings](../../plugins/modules/filesystem_settings.py) writes three documents, for permissions, atime and notify, and builds each write this way.
Its permissions document returns no ETag, so only the atime and notify writes can be refused with a 412 and retried.
`directory`, `file_acl`, `role`, [local_user](../../plugins/modules/local_user.py), `tenant`, [directory_quota](../../plugins/modules/directory_quota.py), `audit_destination`, [network_config](../../plugins/modules/network_config.py), `smb_share`, `nfs_export`, `snapshot_policy` and `security_key` build each retry the same way, from the re-read of the directory's attributes, of the path's ACL, of the role, of the user, of the tenant, of the quota, of the destination, of the network document, of the share, of the export, of the policy or of the key.
`directory` sends those of the mode, owner and group that the task sets and the re-read shows at another value.
`file_acl` sends the task's entries in place of the re-read's, and keeps the re-read's control flags and special permission bits where the task leaves them unset.
`role` sends those of the description and the privileges that the task sets and the re-read shows at another value.
`local_user` sends the whole user, since its PUT replaces it: the primary group, uid and home directory that the task sets, and the re-read's value of each that the task leaves unset.
`tenant` sends those of the name and the switches that the task sets and the re-read shows at another value.
`directory_quota` sends the task's limit, in a PUT, where the re-read shows another value.
`audit_destination` sends the whole configuration, since its PUT replaces it: the options that the task sets, and the re-read's value of each option that the task leaves unset, except that a change of `type` drops the old type's options.
Where the task leaves `type` unset, `audit_destination` keeps the re-read's type, which another client may have changed, and an option the task sets that belongs to another type fails the task before the retry writes.
The retry also applies the [`terraform_owned_areas`](terraform-ownership.md#parts-of-an-area-dnsfqdn-and-auditcloudwatch) refusal to the re-read, so when `audit.cloudwatch` is owned and another client has made the destination a CloudWatch destination, a retry that still has an option to write is refused.
`replication_relationship` builds each retry from the re-read of the relationship's configuration, and sends, in a PATCH, those of the target address and port (the port at its default, 3712, when the task leaves it out), `replication_enabled`, `map_local_ids_to_nfs_ids`, `source_root_read_only`, and the blackout windows and their timezone that the task sets and the re-read shows at another value.
`network_config` sends the whole network document, since its PUT replaces it: the task's settings over the re-read, so the parts outside `owned_parts` and the fields it leaves unset keep the cluster's value.
`smb_share` sends those of the options the task sets that the re-read shows at another value, and `create_fs_path` on every write, the retry included (QUIRK-007).
`nfs_export` sends those of the options the task sets that the re-read shows at another value, and applies to the re-read its refusal of a change to an export whose restriction maps users to a deleted user (G-MAPTO).
`snapshot_policy` sends those of the options the task sets that the re-read shows at another value, and the schedule only when the re-read's schedule still differs on the fields the task gives, so a retry never resends a schedule another client already set (QUIRK-006).
When it does send the schedule, it sends every field its frequency uses, since the cluster refuses a schedule without any of them, on a create and on a PATCH alike, and fills in no default.
The task's own fields go as given, and each field it leaves out is taken from the read the write is built on: the first read, the re-read after a 412, or, for a recreate, the old policy.
So the task manages only the fields it gives, and a value another client gave a field the task leaves out stands, also when the task changes the frequency: the time zone, and `on_days` or `hour` and `minute` where the old frequency had them, come from the read.
The fields taken from the read equal it, so they are no change, and with `--diff` the after shows the whole schedule.
The fill, and the refusal below, run only when the task's schedule fields differ from the policy's or there is no policy; a task whose fields match the policy's is no change.
A create that leaves out a field, and an update to another frequency whose fields the read lacks, fail before any write, in check mode too.
A schedule that gives a field of another frequency, or an empty `on_days`, is refused before any request whatever the policy holds, since the cluster refuses both; [Troubleshooting](../reference/troubleshooting.md#the-inventory-and-the-cluster-disagree) gives the messages.
It also refuses a disabled lock key on a policy that does not already hold it, as the first attempt does, judged on the lock key's state as this run read it before the first write; the key is not read again.
`security_key` sends those of the comment and `enabled` that the task sets and the re-read shows at another value, and applies to the re-read its refusal to disable a key that a snapshot policy or a replication target uses, when the re-read shows the key enabled, since the first read may have shown it disabled and read no usage.
A retry never writes to an object the re-read shows under another key than the first read's: another name or export path than the task gives, with `smb_share` comparing the name without regard to case, or, for `smb_share` and `nfs_export`, another tenant than the first read showed, whether or not the task names its tenant, since another client's PATCH can change a share's or export's `tenant_id`.
For `security_key` the same holds for another public key than the first read showed, whatever the task sets, under the credential rule above.
The update of `audit_destination` and of `tenant` is judged on the first read by id too, because their PUT and PATCH carry the task's name and would rename the object back.
A destination or tenant that the read shows under another name than the list showed is not written.
With `state: present`, `audit_destination` and `snapshot_policy` judge that read right after it, so a destination or policy the read shows under another name is refused even when the task has nothing to write, and in check mode too; `tenant` refuses only an update that has something to write.
`audit_destination` has no rename option, so any name but the task's fails.
`tenant` also accepts the name the task renames it to with `previous_name`, which another client's identical rename leaves, so a rename by `previous_name` still retries, and a re-read that already holds the new name and every switch the task sets writes nothing more.
Such a task writes nothing and fails with a message that names the object and what another client did to it.
The failure has no `status` or `error_class`, since the module, not the cluster, refuses the write, and reports no change; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives the messages.
When the re-read already shows every option the task sets, or already holds the document `network_config` wants, none of these thirteen modules writes, and the task reports no change, except that `local_user` always writes a password sent with `update_password: always`, which cannot be read back.
When one of these modules other than `network_config` writes nothing and the read-back that follows fails, the task fails with `changed: false`; `network_config` does not read back when it writes nothing.
`user_defined_mappings` and a module that sends a settings document with `If-Match` also write nothing when the re-read after a 412 already shows the task's change, and a failed read-back then fails the task with `changed: false` too.
`local_group` writes nothing when, by the time of its writes, the group already has the gid the task sets, if it sets one, already holds every member the task would add, and no longer holds any member the task would remove with `purge: true`; a failed read-back then fails the task with `changed: false` too.
The cluster answers such an add with 409 `auth_user_already_in_group_error` and such a removal with 404 `auth_user_not_in_group_error`, and a member whose user was deleted is not removed at all.
`role_member` takes the cluster's answers to such writes the same way: 400 `duplicate_member_error` to the assignment of an identity that is already a member, and 400 `no_such_member_error` to the removal of one that is no member, as Qumulo Core 7.10.0.3, 7.10.3 and 7.11.0 answer them.
Either is a write that another client made after the task's read, so the task carries on, and the write is not named in the `; this task had already ...` ending of a later failure.
When the task made none of its writes, it reports `changed: false` and the diff's before is the read-back, so before equals after, and a failure to converge after only such writes has `changed: false` too.
After a create, or after a write the cluster accepted or whose answer was lost, a failed read-back still fails the task with `changed: true`.
In `local_group`, `role_member`, `s3_bucket` and `filesystem_settings`, when a later request fails after an earlier write of the task was accepted, the task fails with `changed: true` and a message that ends `; this task had already <write>[, <write>...]`; [Troubleshooting](../reference/troubleshooting.md#a-failure-after-a-write-that-took-effect) lists the writes and the failed requests of each.
In `role_member` the read of the role's members after the writes is such a request; in the other three, the read-back after the writes is not, and fails with `changed: true` and no such ending, as does `role_member`'s failure to converge, unless every write of the task was another client's.
`local_group`'s gid PUT is the first write of an update, so its failure has no such ending, and a gid PUT that finds the group deleted fails as below, with no change.
In all four, a later write whose answer was lost is read back instead, as [Maybe applied](#maybe-applied) describes, and the failure has no such ending.
In all four, a lost write that the read shows took counts among the task's writes in the ending of a failure that a later request has; in `s3_bucket` that is the create, and in `filesystem_settings` the lost write's document.
When `directory`, `file_acl`, `role`, `local_user`, `tenant`, `directory_quota`, `audit_destination`, `replication_relationship`, `smb_share`, `nfs_export`, `snapshot_policy` or `security_key` changes an object in place, `network_config` writes the network document, or a module writes an existing settings document, the diff's before is the read the write was built on, which after a 412 is the re-read.
So a value another client gave an option the task leaves unset shows on both sides of the diff and not as a change the task made.
When a retry after a 412 finds nothing left to write, the diff's before is the latest read too, so no option shows as changed.
`role`, `local_user`, `tenant` and `replication_relationship` build even their first attempt on a new read of the role, the user, the tenant or the relationship's configuration, not on the module's first read, so without a 412 their before is that new read.
The before of `replication_relationship` takes only its settings from the latest read of its configuration, and keeps its status fields, such as the state and the job state, from the module's first read, while its after takes them from the read-back, so a job that ran between the module's first read and the read-back shows in the diff.
In `directory`, `file_acl`, `local_user`, `local_group` when it changes `gid`, `tenant`, `directory_quota`, `audit_destination`, `replication_relationship`, `role`, `smb_share`, `nfs_export`, `snapshot_policy`, `security_key`, `portal_spoke` when it changes `hub_hosts`, `portal_hub` when it changes `spoke_hosts` or `type`, and `smb_settings` and `nfs_settings` with `tenant`, when the cluster answers 404 because another client deleted the object after the task read it, the task fails with `<object> was deleted by another client after this task read it, so the task's write to it was not applied; re-run the task`, followed in parentheses by the 404's status, error class and description.
In `file_acl` the object is the path.
The 404 can answer the read before a write, or the write itself.
When the write is answered with a 404, the module reads the object again and does not send the write a second time: if that read answers 404 too, the task fails as above, and if it finds the object, the task fails with the write's own 404 as it is, since that names another object the write refers to, such as a primary group another client deleted.
In these modules the read before a write is the re-read after a 412.
`portal_spoke` and `portal_hub` have no ETag (G-PORTAL-ETAG), so they never get a 412 and retry nothing; their gain is the 404 alone, for the PATCH of `hub_hosts`, and of `spoke_hosts` or `type`.
A 404 to one of their POSTs, which propose a root, accept a portal and authorize a root, fails with the cluster's error as it is.
After an accept or an authorize, `portal_hub`'s failure names it and has `changed: true`; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives the message.
In `local_user`, `local_group` when it changes `gid`, `role`, `tenant` and `replication_relationship` it is also the read each write is built on, and in `directory` it is also the read before it sets the mode, owner or group the task gives, of a directory it has just created.
The result keeps the `status` and `error_class` of the 404 of the read that found the object gone: the read before the write, or the re-read after the write's own 404.
A task that had already created the object, as a `directory` create that made a directory has by then, also has `changed: true`, and its message says the object was deleted after this task created it, so the task's writes after the create were not applied.
When another client made every directory first, the create made nothing, so if the directory is deleted before the task sets its mode, owner or group, the message says `after this task read it` and the task reports no change.
`security_key` is the same when the 404 answers the challenge read, the replace, the read of the ETag before the PATCH of a create or a replace, or that PATCH, and a read of the key by id answers 404 too; the PATCH is not retried, and the credential rule above stands.
After a replace or a create the failure has `changed: true`, and its message says which; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives it.
The module does not create the object again itself: another client deleting what the task manages is a conflict for a person to see, an update route cannot create, and a re-run reads the cluster afresh.
Running the task again goes as it would for an object that does not exist, so it creates the object when the task gives what a create needs.
It fails instead in `file_acl`, and in `directory_quota` when its directory is gone too, because the path does not exist; in `smb_settings` and `nfs_settings` when the tenant is gone too; in `local_user` without `password`; in `audit_destination` without `type`; in `smb_share` without `fs_path` and `permissions`; in `nfs_export` without `fs_path` and `restrictions`; in `snapshot_policy` without `path` and `schedule`; in `security_key` unless it gives `private_key`, or `public_key` with `verification_signature`; in `portal_hub`, which cannot create a portal, since the spoke proposes it; and in `replication_relationship` with `relationship_id`, which never falls back to a create.
A 404 with no Qumulo Core error class, as a gateway's while a node restarts, is none of these: the client raises it as a cluster that is not ready, so no module reads it as a missing object ([Authentication](authentication.md#the-identity-guard)).
`http_not_found_error` is the error class of a route the cluster's release lacks, so a 404 with it fails with the cluster's error as it is, except in `role`, where the cluster answers a read of a role that does not exist with it ([QUIRK-030](../reference/quirks.md)), so `role` takes a 404 to its read of the role, or to its change when the read that follows answers 404 too, as the role deleted.

A `directory` create that fails after one of its POSTs made a directory, other than because another client deleted it, also has `changed: true`: a later POST of a deeper directory, the read or PATCH of the new directory's mode, owner or group, a trustee that does not resolve, or a cluster that stops answering.
Its message then ends `; this task had already created <paths>`, which lists the directories this task made, comma separated, parents first.
A directory that another client made first, which the POST answers as existing, is not listed, so a failure after only that reports no change.
A write whose answer was lost goes to the read-back instead, as in every module: the task has `changed: true` either way, and when it fails, its message lists no directories.
When another client made every directory first, and the directory already has the mode, owner and group the task gives, the create reports `changed: false`, since the task made nothing.

A delete that another client has already done is not a failure.
When the cluster answers a 404 to the delete, or to a read the module makes for it, such as `role`'s read of the role for its ETag, `tenant`'s read of the tenant, `security_key`'s read of what uses the key or `s3_bucket`'s list of unfinished uploads, the module reads the object again through its own lookup.
The re-read by id after a 412 on a delete that answers 404, or in `tenant` a tenant list read again just before a DELETE, or after a 412, that lacks the tenant, is treated the same way: the module looks the object up again through its own lookup, by the task's key, as for a DELETE that answers 404.
If this new read finds the object missing, the state the task asks for already holds: the task succeeds with `changed: false`, the note `another client deleted <object> after this task read it`, and an empty `before` in the diff.
This covers `audit_destination`, `directory`, `directory_quota`, `identity_attributes`, `local_group`, `local_user`, `nfs_export`, `portal_hub`, `portal_spoke`, `role`, `s3_bucket`, `s3_bucket_policy` when the bucket is gone, `security_key`, `smb_share`, `snapshot_policy` and `tenant` with `state: absent`, and `smb_settings` and `nfs_settings` with `tenant` and `state: inherit`.
If the new read finds the object, the 404 is about something else, such as a route the release lacks, and if the read fails it says nothing about the object, so in both cases the task fails with the 404 as it did before.
After a 412 the lookup by the task's key that finds an object does not leave the 404 as the answer: that object is another that holds the name now, so the task fails with no change and a message of its own, and a lookup that fails fails the task with its own error.
[Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives the message.
The error class does not decide here, since the new read does, so `role`, whose read and DELETE answer a missing role with `http_not_found_error` ([QUIRK-030](../reference/quirks.md)), and `s3_bucket` and `s3_bucket_policy`, whose routes answer a missing bucket with it ([QUIRK-051](../reference/quirks.md)), take this path too.
When the tenant's delete was another client's, `tenant` leaves out `removed_overrides`, since the task removed none.
For `s3_bucket_policy` the object in the note is the bucket, since the policy goes with it.
`s3_bucket` with `allow_data_loss` aborts the bucket's unfinished uploads before it deletes the bucket, so when an abort was accepted and the bucket's DELETE then answers 404 for a bucket that is gone, the task still succeeds with the note, but with `changed: true`.
`role` with `state: absent` reads the role's members while it looks the role up, so a role that another client deleted between the list of roles and that read is absent too: no change, and the same note.
`smb_settings` and `nfs_settings` with `tenant` and `state: inherit` read the tenant list before the override, so a tenant that another client deleted between the two has no override: the task is satisfied with no change and no note.
The delete that `recreate: true` makes before a create still fails on a 404, because the create after it would be built on the deleted object's values.
Some deletes handle another client's delete in their own way.
`kerberos_keytab`'s DELETE succeeds whether or not a keytab is held ([QUIRK-161](../reference/quirks.md)), so a keytab another client deleted is deleted again and the task reports a change.
`s3_bucket_policy` deletes by writing an empty policy, which the cluster answers with a 404 only for a missing bucket ([QUIRK-051](../reference/quirks.md)), so a policy another client removed is written again and the task reports a change.
`access_token` with `state: absent` takes a DELETE's 404 with the error class `unknown_access_token_error`, right after its listing, as another client's delete, without a new read, since the listing was a moment before, and fails on a 404 of another class.
`s3_access_key` with `state: absent` follows the rule above: after a DELETE answered 404 it lists the user's keys again, and takes the 404 as another client's delete only when that listing lacks the key.
The routes answer a missing key with `http_not_found_error`, the class of a missing route ([QUIRK-051](../reference/quirks.md)), so no error class names an unknown key, and the listing is how the module tells the two apart.
When the new listing shows the key, or fails, the task fails with the DELETE's `status` and `error_class` and a message that says which of the two it was; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) gives the message.
This holds for every DELETE the module sends, including the removal of a key that the module made and whose secret it lost.
They count only the DELETEs of their own: the task reports `changed: true` only when one of them removed a token or key, the diff's before leaves out a token or key whose DELETE's 404 counts as another client's delete, and each token or key whose DELETE's 404 counts as another client's delete adds the note `another client deleted access token <id> of <user> after this task read it`, or `another client deleted access key <id> of <user> after this task read it`.
A task whose every DELETE's 404 counts as another client's delete therefore succeeds with `changed: false` and the notes, so it does not notify its handlers, and a `when:` on the `changed` of its registered result is false.
Check mode reports the change the task would make, since it sends no DELETE.
`access_token` with `state: rotated` makes a token, which is a change, and the 404 of an old token's DELETE adds no note.
With `state: absent`, a failure after such a DELETE never names a token or key whose DELETE answered 404, and has `changed: true` only when one of the task's own DELETEs had removed one first or when the failed DELETE's answer was lost.
`replication_relationship` and `replication_target` skip a record that is already gone, with a note such as `source record <id> was already gone` or `target record <id> was already gone`, and report no change for it.

Where the ETag drifts, the module tries up to five times.
The monitoring settings share one ETag with `/v1/nexus/connection` and `/v1/nexus/registration`, and the cluster's background Nexus secret rotation changes it.
A 412 there does not mean that someone else edited the settings, so [monitoring_settings](../../plugins/modules/monitoring_settings.py) and [nexus_connection](../../plugins/modules/nexus_connection.py) read and send again, up to five times.
The network document's ETag hashes the nodes' addresses, which change as they are allocated, so it changes without any client editing the document.
A directory's ETag is its revision, which any change to its children bumps, so `directory` and `file_acl` also try up to five times.

**No If-Match, on every release or on some.**
Some routes return an ETag that cannot be used for a write, and the module sends those writes without one.
Before Qumulo Core 7.11.2 the SMB settings route returns an ETag that never matches what it checks when the two `hide_shares` options differ, so `smb_settings` sends its global PATCH without one whatever the options, on every release ([QUIRK-001](../reference/quirks.md)).
The authoritative DNS route returns one that never matches once the settings were written, on Qumulo Core 7.10.3 to 7.11.1, so before 7.11.2 [authoritative_dns](../../plugins/modules/authoritative_dns.py) sends its PATCH without one, and the last writer wins (QUIRK-024).
From 7.11.2 it sends the ETag of its read as `If-Match` and, after a 412, reads again and tries again, up to three attempts, as any settings document does.
Before 7.11.2 the snapshot DELETE and the snapshot policy DELETE accept `If-Match` and ignore it, and from 7.11.2 they refuse a stale one with 412 (QUIRK-008); `snapshot_policy` sends its DELETE without one on every release.
The S3 routes, the portal spoke and hub routes, the global NFS settings and the file system permissions document return no ETag.
The portal eviction-settings route may return none too, and then [portal_eviction_settings](../../plugins/modules/portal_eviction_settings.py) sends its PATCH without one (G-PORTAL-ETAG).
Before 7.11.2 the Kerberos keytab route returns the same ETag whatever keytab the cluster holds, so [kerberos_keytab](../../plugins/modules/kerberos_keytab.py) sends its PUT and DELETE without one, on every release (QUIRK-160).
The SSL certificate route has no GET to read an ETag from, so [ssl_certificate](../../plugins/modules/ssl_certificate.py) sends its PUT without one.
The cluster's background Nexus secret rotation changes the ETag of the Nexus registration route, and no registration write depends on what the module read, so [nexus_registration](../../plugins/modules/nexus_registration.py) sends its PUT and DELETE without one.
The access token routes return no ETag and ignore an `If-Match`, so [access_token](../../plugins/modules/access_token.py) sends its PATCH and DELETE without one.
The target side of a replication relationship has no configuration route, and no answer from it carries an ETag, so [replication_target](../../plugins/modules/replication_target.py) sends its authorize and delete, and [replication_reverse](../../plugins/modules/replication_reverse.py) its make-writable, reverse and reconnect, without one.
`replication_reverse` also sends none when it deletes the snapshot it takes before a reconnect to compare the directory with the recovery point's snapshot (QUIRK-008), since it took that snapshot earlier in the same run.
The PUT that creates a tenant's SMB or NFS override carries none either; with an `If-Match` the cluster refuses the SMB one as if the override did not exist (QUIRK-113).
Some modules also send writes to existing objects without `If-Match`.
They are the member POST and DELETE of `local_group` and `role_member`, the DELETE of `local_user`, `local_group`, `directory_quota`, `directory` and `security_key`, the PUT and DELETE of `identity_attributes`, and the PUT of [capacity_clamp](../../plugins/modules/capacity_clamp.py).
For all of these the last writer wins: a change another client makes between the module's read and its write is overwritten, and a delete removes the object as it is by then.
The module's diff still decides whether a write happens, so the exposure is the short window between the read and the write and not the whole run.
Apart from the replacement of a `security_key` public key, no POST that acts on existing state carries `If-Match`. Examples are the lock and unlock of [snapshot_lock](../../plugins/modules/snapshot_lock.py), the join, reconfigure and leave of [ad_domain](../../plugins/modules/ad_domain.py), the rotate of `nexus_registration`, the rotation of [encryption_key_rotation](../../plugins/modules/encryption_key_rotation.py), the prepare and commit of [upgrade](../../plugins/modules/upgrade.py), and the activation of a [license](../../plugins/modules/license.py).
The module decides from its read whether to send one, and nothing in the request checks that the state it read still holds.

**PATCH, PUT and the whole document.**
A PATCH carries only the keys that differ, which leaves unmanaged keys alone and agrees with the rule that unset means unmanaged.
A PUT carries the whole document, so a module that uses one has to read the rest and send it back.
Some documents have no PATCH, and then the module sends the whole document, with every unmanaged key as it read it.
Two modules show the choice.
`monitoring_settings` always PATCHes and never PUTs, because a PUT also writes the pending Nexus join key and clears it when it is null ([QUIRK-010](../reference/quirks.md)).
`audit_destination` always PUTs the destination's whole configuration, because before Qumulo Core 7.11.0 a PATCH of a destination answers success and changes only `enabled`, and the module supports 7.10.3 (QUIRK-062).

**Writes that must not depend on earlier ones.**
Some servers remember what an earlier write set.
`smb_share` sends `create_fs_path` with every create and every change, because the cluster otherwise keeps the value of an earlier write and applies it to a later change of the path ([QUIRK-007](../reference/quirks.md)).
Others restart something when they receive a field, whatever its value.
`snapshot_policy` sends the schedule only when it differs, because any schedule the cluster receives restarts its timing (QUIRK-006).
`network_config` writes only when the document differs, because the cluster reallocates addresses on every write (QUIRK-002), and `capacity_clamp` writes only on a difference and never resends, because every PUT of the clamp abandons quorum to reprovision ([G-CLAMP-BOUNCE](../reference/gaps.md)).
The two policies look opposite, to always send and to send only on a difference, and each follows from how the cluster treats that field.

**Confirming a write.**
The read-back after a write is the module's check that the cluster took the change.
Where the cluster's own pointer to that check is wrong, the module uses the route that works.
A PATCH of the monitoring settings names `/v1/support/status` as the place to follow the change, and the server does not serve it.
The module reads `/v1/support/status/` instead ([QUIRK-003](../reference/quirks.md)).

The [quirk register](../reference/quirks.md) lists every quirk with the module that carries its workaround.

## Maybe applied

A write whose connection drops after the request was sent may or may not have reached the cluster.
The collection never sends such a write again blindly.
It reads the cluster back instead.

The shared client resends a request after a lost connection or an HTTP 502, 503 or 504 only when the route declares that method safe to repeat, and a route's GET is safe to repeat by default.
A few POST, PUT and PATCH routes are declared safe too, each with the reason in the code, such as a login, a read-only lookup sent as a POST, and a DNS cache clear, since clearing a cache twice does no more than clearing it once.
A refused connection is the one failure that proves nothing was sent, so any request is sent again after one.
Every other write that loses its connection after it was sent, or that a gateway answers with 502 or 504 after perhaps forwarding it, raises an error marked `maybe_applied`, and the module goes to the cluster to find out.
A write answered with a 404 that has no Qumulo Core error class, or with a 2xx body that is not JSON, was not served by Qumulo Core, so it fails as a cluster that is not ready, without `maybe_applied`.

Three outcomes follow.

- **The read shows the change.**
  The task succeeds, and most modules note `write reconciled after a lost connection`; some name the write they reconciled, such as `the reverse was reconciled after a lost connection`, and some add no note, among them `ad_domain`, `ssl_certificate` and `license`.
  An object that exists after a lost create was made by that create.
  The read cannot tell the task's write from another client's identical one; the state is the same either way.
  A module that writes a settings document compares that read on the options the task sets, so another client's change to an option the task leaves unset does not fail the task, except after creating a tenant's override, which compares every option, with the global settings' value for each one the task leaves unset.
  Those modules are every `*_settings` module, and also `dns_lookup_overrides`, `ssl_ciphers`, `authoritative_dns` and `nexus_connection`.
  `directory`, `file_acl`, `role`, `local_user`, `tenant`, `smb_share`, `nfs_export`, `snapshot_policy`, [s3_bucket](../../plugins/modules/s3_bucket.py), `local_group`, `security_key`, `audit_destination` and `portal_spoke` compare that read the same way.
  `role_member` reads the role's members and succeeds when they show every assignment and removal the task made.
  `local_group`, `role_member`, `security_key`, `filesystem_settings`, `s3_bucket` and `portal_hub`, for its accept and its root authorizations, also read after a lost write that the task has writes after, to learn whether that write took.
  When the read shows it did, the module notes `write reconciled after a lost connection` once and sends the writes after it.
  Those were never sent, so this is no resend, and a later lost write is handled the same way.
  The task then succeeds with `changed: true` and no `maybe_applied`, after the usual read-back.
  `role_member` reads the role's members for it, and judges only the lost write's own member, the assignment present or the removal gone, where the read after the task's last write, lost or answered, must show every assignment and removal of the task.
  When that read shows that another client already made a write still to send, `role_member` drops it and does not send it.
  When that leaves no write to send, the lost write counts as the task's last, and the read is held to the whole change, so a task that an earlier assignment or removal is not in place for fails with `maybe_applied`.
  `local_group` reads the list of groups after a lost create, looking for the group by name with the gid the create sent, the group by id after a lost gid PUT, for its gid, and the group's members after a lost member POST or DELETE.
  `filesystem_settings` reads the lost write's own document, permissions, atime or notify, and carries on when it holds every option of that document that the task sets.
  A document it confirms this way counts among the task's writes in the ending of a later failure.
  `s3_bucket` lists the buckets after a lost create POST that a PATCH is to follow, and carries on when the bucket is listed with the path and the object lock the create sent; a bucket of that name at another path, or with another lock, is not taken as the create's.
  It builds the PATCH on that listing, so the PATCH leaves out what another client already set, and is not sent at all when nothing is left, as when another client already set the versioning.
  `security_key` reads the key after a lost create of a key with `enabled: false`, or a lost replace with `comment` or `enabled` also to set, and carries on when the key holds the public key the task sent.
  `portal_hub` reads the portal after a lost accept or a lost root authorization that has writes after it, once, repeated until `retry_timeout` through no answer, a 5xx and an answer not from Qumulo Core, as it does with `wait: false`.
  It carries on when that read shows the write took and the portal in the state the task planned the later writes for.
  After an accept, the read must show the portal ACCEPTED with each root the accept authorized among its authorized roots and the accept's `spoke_hosts`, since another client's accept reads ACCEPTED too.
  After a root authorization, it must show the root among the authorized roots and the portal in the state the task read before its writes, and not ACCEPTED, DISCONNECTED and of another type for a task that names `paused` or `suspended`, which `portal_hub` refuses before any write.
  A portal that another client has set moving since, or that reads DELETING or is gone, does not carry on.
  The PATCH after a carry-on leaves out each of `type` and `spoke_hosts` that the read already shows, and is not sent when none is left.
  A lost write that is the task's last needs no such read, and is read back as above.
  With `purge: false`, `local_group` checks only that the group includes every member the task names, compared in any letter case, so another client's change to any other member, or to the letter case of one the task names, does not fail the task; with `purge: true` it compares the whole member list, the task's members and the users whose primary group it is.
  A role, a user, a tenant, a group, a security key or an S3 bucket the task created is compared on every field, since its create sends them all, and so is a snapshot policy, apart from a `snapshot_name_template` the task leaves unset.
  An NFS export the task created is compared on the options the task sets and on its `description`, which its create sends as an empty string when the task leaves it unset.
  A group's members are the exception: with `purge: false`, a group the task created need only include every member the task names, as an existing one does.
  An audit destination the task created is compared on every option its create sent, `enabled` included, which a create sends as true when the task leaves it unset.
  `portal_spoke` compares `hub_cluster_uuid`, `hub_hosts` when the task sets it, and the roots the task lists, and checks only that the read holds each of those roots, so another client's proposal of another root does not fail the task.
  It never sends the proposals after a lost write, since a root proposal cannot be retried safely (G-PORTAL-ONESHOT), so a read that does not show them fails the task and names the proposals not sent.
  On an existing portal it does not compare `type`, since the hub decides it.
  A spoke portal the task created is also compared on `type`, which its create sends as `read_write` when the task leaves it unset.
  `portal_hub` with `wait: false` makes one read of the portal after its write, repeated until `retry_timeout` through no answer, a 5xx and an answer not from Qumulo Core, and after a lost write succeeds only when that read shows what the task declared: a state other than PENDING or DELETING, each root in `authorized_roots` authorized, `spoke_hosts` when the task sets it, and `type` when the task sets it.
  A portal QUIESCING, PAUSING or SUSPENDING is judged by the type it is moving to, not the type it reads, which is its old one, or `read_only` on the way from `read_write` to `paused` or `suspended`.
  So one moving to the declared type shows it, and one moving to another type does not, whatever type it reads.
  A write whose answer arrived is not compared, and with `wait: true` the wait for the portal to be ACCEPTED and settled is the read-back.
  With `wait: true`, `portal_hub` compares the first answered read the same way when a lost accept or root authorization did not carry on as above, since waiting cannot bring a change that was never sent; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) names those writes.
  A read that shows all of it, because another client made the unsent change, is waited on as after any write, and so is a lost write with nothing after it.
- **The read shows the old state.**
  The task fails with `maybe_applied: true` and a message that says `the change may or may not have been applied`.
  The read could not confirm the change.
  In `portal_hub`, a lost accept or root authorization that the read does not show took, or after which the portal is not as the later writes were planned for, as above says, stops the writes after it, so the read cannot show the whole change, and the message names them; [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) says what to do.
  In `local_group`, `role_member`, `security_key`, `filesystem_settings` and `s3_bucket`, the read of a lost write that has writes after it can show that it did not take.
  The writes after it are then not sent either, and the message names them, after the usual read-back in all but `role_member`, and from that read in `role_member`, which leaves out a write that the read shows another client already made.
  A module that returns `expected` and `observed` when its read-back after a write differs returns them here too, when the read shows the object with other values: the values the read had to show and the values it showed, for the options that differ.
  After a lost join, change or leave, `ad_domain` with `wait` first compares the AD monitor's `last_action_time`, `status` and `domain` with the read it made before the request, and reads the monitor once more after a poll interval when none changed.
  When none changed, the monitor still shows the operation before the request, so the request may not have reached the cluster, and the task fails with `maybe_applied: true`.
  A join or a change that the monitor shows failed after the request fails with `maybe_applied: true` too, since nothing ties the operation that ended to the request.
  When the operation ran and did not fail, `ad_domain` compares the membership it reads after the wait with what the task declared, and on a difference fails with `maybe_applied: true`, `expected` and `observed`, since a new `last_action_time` can also come from another client's join, change or leave, a cancel, or a dismissal of the AD error.
  [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) lists the messages.
- **The module cannot tell.**
  When the read itself fails, it shows no state at all.
  Most modules then fail with `maybe_applied: true` too, with the read's error in the message.
  When that read is the one `local_group`, `role_member`, `security_key`, `filesystem_settings`, `s3_bucket` or `portal_hub` makes after a lost write with writes still to send, the message names those writes too, and the task has `changed: true`.
  When the cluster answered the read with an error, the result also has that error's `status` and `error_class`; when it did not answer before the retry deadline, the result has `cluster_unanswered: true`; when it answered as a cluster that is not ready, `cluster_not_ready: true`.
  `replication_reverse` fails the same way when the read of the record that checks a lost verb fails, and so does `ad_domain` with `wait` when the read of the AD monitor, or of the membership after it, fails after a lost join, change or leave.
  A wait that runs out after such a request also fails with `maybe_applied: true`, in `ad_domain` and in `ssl_certificate` after a lost PUT of the certificate.
  In `ad_domain` and `replication_reverse`, and the other modules that [Troubleshooting](../reference/troubleshooting.md#a-failure-after-a-write-that-took-effect) lists, when the request was answered, a failed read after it fails with `changed: true` and no `maybe_applied`, and the message names what the task had already done, except that, for the read-back of `local_group`, `s3_bucket` and `filesystem_settings`, the message does not name them.
  A check that waits, such as `portal_hub`'s for the portal to be ACCEPTED and ACTIVE, takes an unanswered read, a cluster that is not ready or a 5xx status as one more poll, so a check that runs out carries none of `status`, `error_class`, `cluster_unanswered` or `cluster_not_ready`.
  So does `portal_hub`'s read after a lost accept or root authorization, and its one read with `wait: false`: each that reads nothing until `retry_timeout`, through no answer, a 5xx or an answer not from Qumulo Core, fails with `changed` and, after a lost write, `maybe_applied`, and none of those keys.
  `ad_domain`'s wait does not: it fails on the first monitor read that fails, after the client's own retries.
  `upgrade` fails with the status read's own error, without `maybe_applied`, when that read after a lost prepare or commit is refused with a 4xx.
  A value that cannot be read back, such as a password, leaves nothing to compare, and the module says so and fails with `maybe_applied: true`.

In the second and third cases, a second run of a module that compares state is safe.
It reads first and writes only what still differs, so it does the right thing whether or not the first write arrived.
For an action, such as `snapshot` without a `name`, a second run repeats the action, so look at the cluster first.
[Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) lists what each message means by symptom.

The rule exists because a repeated write is not always harmless.
A second snapshot is a second snapshot.
A second clamp PUT bounces quorum again.
A second create of a replication relationship can leave two records of one key.
A second S3 key create uses up the second of the two keys a user may hold.
So `snapshot` never requests a snapshot again, and with a `name` it lists the directory's snapshots to find the one the lost request took.
`encryption_key_rotation` never sends the rotation twice and confirms it by reading the key store.
`replication_relationship` never sends a create twice and reconciles by listing, and two records of the key fail the module, naming both ids.
[s3_access_key](../../plugins/modules/s3_access_key.py) removes a key it cannot account for and fails, as when the connection is lost after the key is made or the listing after the make does not show it, so that a rerun starts clean.
When the listing that looks for the new key after a lost make fails, the module cannot tell whether a key was made, and fails with `maybe_applied: true`.
The message names the keys the user held before the make, or says it held none, so any other key is the one the make left, and gives the `DELETE` that removes it, as [Troubleshooting](../reference/troubleshooting.md#a-change-that-may-or-may-not-have-been-applied) shows in its "reading back failed" row.
A rerun without `access_key_id` keeps the user's newest key, which can be the one that make left, whose secret nobody holds.

The [gap register](../reference/gaps.md) says which operations the REST API does not let the collection make idempotent.

## Actions are not settings

A setting has a state that a module can read, compare and write.
An action has none.
Clearing the DNS cache, taking a snapshot, rotating the encryption key, running an upgrade and starting a replication job are things the cluster does, not things it holds, so running them again repeats them ([G-ACTIONS](../reference/gaps.md)).
There is nothing to read back that says whether the cache holds anything, so a module for a clear cannot tell that the work is already done.

The collection handles an action in one of three ways.

**Report a change on every run.**
[dns_cache_clear](../../plugins/modules/dns_cache_clear.py) and [auth_cache_clear](../../plugins/modules/auth_cache_clear.py) always report a change, and in check mode report the change they would make without sending it.
The baseline does not run them on every run.
It clears the DNS cache when the DNS servers changed, including when the DNS step fails after a write that landed, since the next run would see matching servers and never clear the cache.
It clears the authentication cache when the user-defined mappings or identity attributes changed.

The DNS case shows why the trigger is exact.
The cluster checks its lookup overrides before its cache on every lookup, and never caches their answers, so a change to `dns_lookup_overrides` needs no clearing.
A change to the servers does, because the cache still holds what the old servers answered, failed lookups included, and the domain join that follows would meet it.
A clear that a lost connection interrupts is sent again, since clearing twice does no harm, which is why its route is declared safe to repeat.

**Let the cluster say whether it is due.**
`encryption_key_rotation` rotates the key only when it was last rotated more than `max_age_days` ago.
The time of the last rotation comes from the cluster, so a scheduled run rotates once per period and changes nothing between.
With a KMS key store, the cluster rotates only to another key the KMS holds, so the module rotates when `key_id` differs from the key in use.
A schedule with one fixed `key_id` therefore rotates once and never again.
[Rotate the encryption key](../how-to/rotate-encryption-key.md) has the play.

**Find the result of the last run by name.**
A snapshot is a record the cluster keeps, so a module can look for one.
Since a name alone never finds a snapshot ([Keys, not ids](#keys-not-ids)), `reuse_existing` makes `snapshot` look for a snapshot of the directory whose name is the given one after its id, returns it and takes none.
A rerun of a play then finds the snapshot it took before.
The trade is that a rerun never takes a fresh snapshot, so the name is what ties a snapshot to one change ([Take a snapshot before a change](../how-to/snapshot-before-a-change.md)).

The baseline takes no snapshots and rotates no keys, and the reason is the model.
A declaration is something the collection can hold true, and "a snapshot was taken" is true only at one moment.
What the inventory declares is a snapshot policy, which is a setting with a schedule, and the cluster takes the snapshots.

## Values the cluster shows once

Some values exist only in the response that creates them, and the collection manages two: S3 access keys and access tokens.
For an S3 access key, the cluster makes both the key's id and its secret, returns the secret only in the response to the request that makes the key, holds at most two keys per user, and offers no route that imports a key you already have ([G-S3-KEY](../reference/gaps.md)).
An access token is the same case: the cluster returns its bearer only in the response to the create, holds at most two tokens per user, and imports none ([G-TOKEN](../reference/gaps.md)).
A write-only password is a different case, because the inventory chooses it.
Here the cluster chooses the value, so a declaration can ask for a key or a token and can never supply one.

Each rule of the S3 key step follows from that, and `access_token` follows the same rules of the file and `no_log`; [Authentication](authentication.md#access-tokens-the-collection-makes) gives the token's own.

**The secret goes to a file, and the module refuses to make a key without a safe place for it.**
`s3_access_key` writes the secret at once to a file of its own in `secret_destination`, readable only by its owner, and returns it in that run's result only.
Without `no_log`, Ansible would print that result, secret included, to the terminal and to every log and callback.
So the module refuses to make a key in a task without `no_log`, or without `secret_destination`.
The baseline writes the file under `cluster_baseline_artifact_dir`, names it in the run's output, and lists each key made in `cluster_baseline_s3_access_keys` without its secret.

**The key step runs last.**
It is step 22, after every other step, so that no later step's failure can stop the run once a key is made.
Within the step the removals come first.
Removals go first so that a user at the limit of two can be given a new key in the same run.
The step runs every entry and then fails, naming each entry that failed.

**Declare the key's id once the key exists.**
An entry with only `user` means that the user holds a key.
Such a declaration cannot tell a key whose secret its consumers hold from one whose secret was lost.
The declaration names the key's id once the key exists.
The id makes the declaration precise in the way a rebuild needs.
A rebuilt cluster has none of the old keys, so the replay's baseline makes a key for each declared id, and only while the user holds fewer keys than its entries declare.
A run after the rebuild that still names the old ids fails and names the keys the user holds, and does not make more of them.
An entry without an id makes a key only if the user holds none.

**A key cannot be replaced without an outage for its consumers.**
The cluster picks a key's id when it makes the key and takes no name for it, so a declaration can name only a key that exists, never a second key to hand out before the first goes ([G-S3-ROTATE](../reference/gaps.md)).
To replace a key, you remove it with `state: absent` and its `access_key_id`.
The next run of the entry that names the removed id makes a new key, unless the user already holds as many keys as its entries declare.
The entry then needs the new id.
Its consumers lose access until they hold the new secret.
[Serve a directory as an S3 bucket](../how-to/s3.md) has the procedure.

A capture cannot read a key's secret either.
It names each key by its user and id, and each secret under `supply`.
The edge rebuild preflight counts the keys a cluster holds and refuses to destroy it unless `s3_keys` is acknowledged, since the replay can only make keys again.
Every S3 client needs its new secret after a rebuild, and the rebuild report names each key it made and each entry that failed.

Other values the cluster never returns are supplied by the inventory instead: the certificate and its private key (G-SSL-READBACK), and a Nexus join key, which registers one cluster only ([G-NEXUS-KEY](../reference/gaps.md)).
They go in encrypted with ansible-vault, and the capture's `supply` comments name each one.

## What this model will not do

The collection does not guess what you meant.
It will not remove an object because a line is gone, copy a value from a cluster it is destroying, resend a write it cannot account for, or turn an action into a setting by pretending it can be compared.
Where it cannot decide, it stops and says what would settle it, and [Refusals and guards](refusals-and-guards.md) describes the shapes those stops take.

## Learn more

- [Your first cluster](../tutorials/first-cluster.md) takes a cluster you already run through adoption and the zero-diff gate.
- [Adopt a cluster you already run](../how-to/adopt-a-cluster.md), [Declare common settings in the inventory](../how-to/inventory-recipes.md) and [Set up an inventory for your clusters](../how-to/set-up-inventory.md) put these rules to work.
- [Serve a directory as an S3 bucket](../how-to/s3.md), [Rotate the encryption key](../how-to/rotate-encryption-key.md) and [Take a snapshot before a change](../how-to/snapshot-before-a-change.md) are the recipes behind the sections on shown-once values and actions.
- [Respond to a refusal](../how-to/respond-to-a-refusal.md) says what to do when a run stops, including after a lost connection.
- [Inventory variables](../reference/variables.md) lists every variable and its step, and [What capture and clone read and write](../reference/capture-and-clone.md) lists what a capture holds.
- [Replication](replication.md), [Edges and portals](edges-and-portals.md) and [Identity](identity.md) apply the keys-not-ids and check-and-diff rules to their own objects.
