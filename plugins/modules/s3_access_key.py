#!/usr/bin/python
# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

DOCUMENTATION = r"""
module: s3_access_key
short_description: Manage the S3 access keys of a user on a Qumulo cluster
version_added: 0.1.0
author: Qumulo, Inc. (@Qumulo)
description:
  - Makes sure a user has an S3 access key, or removes the user's keys.
  - Keys are matched by O(user) and, when O(access_key_id) is set, by key id.
  - The cluster makes both the id and the secret of a key, and returns the secret only in its response to the request
    that makes the key (G-S3-KEY). The module writes the secret at once to a file of its own in O(secret_destination),
    readable only by its owner, and returns it in RV(secret_access_key) of that run only.
  - The module refuses to make a key in a task that does not set C(no_log), or that has no O(secret_destination).
  - Without O(access_key_id), V(present) means the user holds at least one key, and RV(s3_access_key) is the newest.
  - With O(access_key_id), V(present) means the user holds that key. When it is gone, as after a rebuild, the module
    makes a new key and says so in RV(notes), while the user holds fewer keys than the ids in
    O(declared_access_key_ids) and O(access_key_id) together name; so a rebuild restores each of a user's declared keys.
    Otherwise the module fails, naming the keys the user holds.
options:
  user:
    description:
      - The user that owns the keys, as a trustee such as V(local:svc-backup), V(ad:CORP\\svc-backup) or V(uid:1000). A
        bare name is refused, and so is a group.
      - The user must exist; in check mode one that does not exist yet, because an earlier task creates it, is reported
        as a new key.
    type: str
    required: true
  access_key_id:
    description:
      - The id of the key whose secret the user's S3 clients hold, from C(access_key_id) in RV(s3_access_key) when the
        key was made. Quote it, since an id of digits only would otherwise be read as a number.
      - With O(state=absent), only this key is removed.
    type: str
  declared_access_key_ids:
    description:
      - The ids of every key the inventory declares for O(user), as the C(cluster_baseline) role passes them. A declared
        key that is gone is made again only while the user holds fewer keys than this list and O(access_key_id) name
        together.
      - Without it, only this task's O(access_key_id) counts as declared.
    type: list
    elements: str
    default: []
  secret_destination:
    description:
      - The directory on the controller where the module writes the secret of a key it makes, in
        C(s3-<user>-<access_key_id>.yml), readable only by its owner, where <user> is the user as RV(s3_access_key) names
        it, with each run of characters other than letters, digits, V(.), V(_) and V(-) replaced by one V(_). The file holds C(user), C(access_key_id) and
        C(secret_access_key). It is flushed to disk before its name appears, and never replaces another file.
      - Before a key is made, the module makes the directory, or makes the one there readable only by its owner, and
        writes a file in it and removes it; if it cannot, the task fails before any write. Through a symbolic link, the
        directory it points to is made readable only by its owner.
      - Required to make a key; a task that would make one without it fails before any write, in check mode too.
    type: path
  state:
    description:
      - Whether the key exists. V(absent) without O(access_key_id) removes every key of the user.
      - A removed key stops working at once.
    type: str
    choices: [present, absent]
    default: present
extends_documentation_fragment:
  - qumulo.cluster.connection
  - qumulo.cluster.attributes
  - qumulo.cluster.attributes.actiongroup_qumulo
attributes:
  check_mode:
    support: full
    details:
      - A key that would be made is reported as a change, without a secret.
  diff_mode:
    support: full
    details:
      - The diff lists the user's key ids before and after. In check mode, a key the run would make appears as V((a new key)).
  idempotent:
    support: partial
    details:
      - A run that makes a key returns its secret, which no later run can return; a second run finds the key and
        changes nothing.
notes:
  - "API: GET /v1/s3/access-keys/ with the user, POST /v1/s3/access-keys/, DELETE /v1/s3/access-keys/{id};
    POST /v1/identity/find."
  - A task that would make a key fails before any write unless it sets C(no_log) and O(secret_destination) (G-S3-KEY).
    On ansible-core 2.22 and later the module also registers the secret with Ansible's masking of secret values.
  - A user holds at most two keys. A key cannot be replaced without its consumers losing access (G-S3-ROTATE).
  - A rebuilt cluster has none of the old keys, so the next run makes a new key for each declared one.
  - The module reads a user's keys in one request, since the cluster refuses a page size there (QUIRK-053).
  - When the connection is lost after a key is made, or the module cannot store its secret, or the listing after the
    make does not show the key, the module removes that key and fails; the message says to run the task again. A key
    the listing cannot be read for is kept, since its secret is in its file, with a note. When the cluster refuses to
    remove such a key, the failure names the key, and the file that holds its secret if there is one. When the
    connection is lost as a key is made and the listing that looks for the new key fails too, or the removal of any
    such key loses its answer, the module fails with C(changed) and RV(maybe_applied) true. When the listing fails, the
    message ends with the next step, which names the keys the user held before the make, or says that it held none,
    says that any other key was made by the make and nobody holds its secret, and gives the C(DELETE
    /v1/s3/access-keys/<id>) that removes it. A rerun without O(access_key_id) after such a failure keeps the user's
    newest key, which can be one the lost make left, whose secret nobody holds.
  - With O(state=absent), the module deletes the user's keys, or only the key O(access_key_id) names, one at a time,
    and reports C(changed) true only when one of its own DELETEs removed a key. A DELETE answered 404 with an error class
    makes the module list the user's keys again, since the routes answer a missing key with the class of a missing
    route (QUIRK-051). A 404 without one fails the task with no listing (C(docs/explanation/authentication.md)).
    When that listing lacks the key, another client deleted it first, so the key is not counted, and the module adds the
    note C(another client deleted access key <id> of <user> after this task read it) to RV(notes). The diff's before
    leaves such a key out. When the listing still shows the key, or fails, the DELETE's 404 fails the task, with its
    RV(status) and RV(error_class); C(docs/reference/troubleshooting.md) lists the messages. A task whose every DELETE
    answered 404 for a key that the listing lacks succeeds with C(changed) false. Check mode reports the change the
    task would make.
  - With O(state=absent) and no O(access_key_id), when the cluster refuses the DELETE of a key after this task's
    DELETE removed an earlier one, or does not answer before the retry deadline, the task fails with C(changed) true
    and a message that ends with C(this task had already deleted <id>[, deleted <id>...]), naming the keys this task's
    DELETEs removed. A refusal, or a DELETE the cluster does not answer, after only keys that another client deleted
    fails without C(changed). A DELETE whose answer is lost fails with RV(maybe_applied) instead. When the cluster
    answered the DELETE with an error, the result also has RV(status) and RV(error_class); when it did not answer
    before the retry deadline, it has RV(cluster_unanswered) true; when it answered as a cluster that is not ready, it
    has RV(cluster_not_ready) true.
"""

EXAMPLES = r"""
# These tasks take api_host and a credential from module_defaults for group/qumulo.cluster.qumulo.
# A task that makes a key needs no_log and secret_destination, since the cluster shows the secret only once.
- name: Give the backup service an S3 key, writing a new key's secret to a file
  qumulo.cluster.s3_access_key:
    user: local:svc-backup
    secret_destination: "{{ inventory_dir }}/../artifacts/{{ inventory_hostname }}/secrets"
  register: backup_key
  no_log: true

# Give the secret in that file to the key's consumers, then declare the key by its id (next tasks) so that
# later runs keep this key. Any task that reads backup_key.secret_access_key needs no_log too.
- name: Say where a new key's secret is
  ansible.builtin.debug:
    msg: "made S3 key {{ backup_key.s3_access_key.access_key_id }}; its secret is in {{ backup_key.secret_file }}"
  when: backup_key.secret_file is defined

- name: Keep the key the backup service holds, by its id
  qumulo.cluster.s3_access_key:
    user: local:svc-backup
    access_key_id: "{{ backup_s3_access_key_id }}"
    secret_destination: "{{ inventory_dir }}/../artifacts/{{ inventory_hostname }}/secrets"
  no_log: true

# After a rebuild the cluster holds none of these keys, so the run makes a new key for each one; every S3 client then
# needs the new secret from its file, and the ids in backup_s3_access_key_ids must be replaced by the new ids.
- name: Keep both keys the backup service holds, making either again if it is gone
  qumulo.cluster.s3_access_key:
    user: local:svc-backup
    access_key_id: "{{ item }}"
    declared_access_key_ids: "{{ backup_s3_access_key_ids }}"
    secret_destination: "{{ inventory_dir }}/../artifacts/{{ inventory_hostname }}/secrets"
  loop: "{{ backup_s3_access_key_ids }}"
  no_log: true

# Replace a key. Its consumers lose access until they hold the new secret. If the user holds another key, list its id
# with this one in declared_access_key_ids on the second task, or the run fails.
- name: Retire the key the backup service holds
  qumulo.cluster.s3_access_key:
    user: local:svc-backup
    access_key_id: "{{ backup_s3_access_key_id }}"
    state: absent

- name: Make the backup service's replacement key
  qumulo.cluster.s3_access_key:
    user: local:svc-backup
    access_key_id: "{{ backup_s3_access_key_id }}"
    secret_destination: "{{ inventory_dir }}/../artifacts/{{ inventory_hostname }}/secrets"
  register: replacement_key
  no_log: true

- name: Show the id to declare from now on
  ansible.builtin.debug:
    msg: "set access_key_id to {{ replacement_key.s3_access_key.access_key_id }}"
  when: replacement_key.changed

- name: Preview removing every key of a retired service
  qumulo.cluster.s3_access_key:
    user: local:svc-old
    state: absent
  check_mode: true
  diff: true
  register: retired_keys

- name: Show the keys that would go
  ansible.builtin.debug:
    msg: "{{ retired_keys.diff.before.access_key_ids }}"
  when: retired_keys.changed

- name: Remove every key of the retired service
  qumulo.cluster.s3_access_key:
    user: local:svc-old
    state: absent
"""

RETURN = r"""
s3_access_key:
  description:
    - The key that meets the declaration after the task, without its secret; an empty dict after O(state=absent).
    - In check mode a key the run would make has no id or creation time yet, and both are null.
  returned: always
  type: dict
  contains:
    user:
      description: The key's owner, as a trustee.
      type: str
    access_key_id:
      description: The key's id.
      type: str
    creation_time:
      description: When the cluster made the key.
      type: str
  sample: {user: local:svc-backup, access_key_id: 00000000000003e8b5a2, creation_time: "2026-11-02T01:58:32Z"}
secret_access_key:
  description: The new key's secret, the only time the cluster returns it.
  returned: when the run made a key, outside check mode
  type: str
  sample: 0123456789abcdef-example-secret
secret_file:
  description: The file in O(secret_destination) that holds the new key's secret.
  returned: when the run made a key, outside check mode
  type: str
  sample: /srv/artifacts/hub01/secrets/s3-local_svc-backup-00000000000003e8b5a2.yml
notes:
  description:
    - What the module noticed, such as a declared key that was gone and the new one made in its place, a user that does
      not exist yet in check mode, a new key whose listing could not be read, or, with O(state=absent), a key that
      another client deleted after the task listed it, which a new listing after the DELETE's 404 confirmed.
  returned: when there is something to note
  type: list
  elements: str
  sample: ["access key 00000000000003e8b5a2 of local:svc-backup does not exist, as after a rebuild; a new key would be made in its place"]
status:
  description:
    - The HTTP status of a request the cluster answered with an error, such as a refused DELETE of a key.
    - After a write of the task, it is the status of the request that failed after it, such as a refused DELETE of a key
      after this task's DELETE removed an earlier one with O(state=absent), and the task fails with C(changed) true.
    - A DELETE answered 404 with an error class fails the task with status 404 when the new listing of the user's keys
      still shows the key or fails.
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
  description:
    - True when the connection was lost, or a gateway answered with HTTP 502 or 504, after a key's removal was sent, so
      the key may be gone.
    - Also true when that happened after a key's creation was sent and the listing that looks for the new key failed
      too, so a key whose secret is lost may have been made. The message then ends with the next step, as the notes say.
    - The module fails with C(changed) true.
  returned: on such a failure
  type: bool
  sample: true
"""

from ansible_collections.qumulo.cluster.plugins.module_utils.common import qumulo_module, run_resource
from ansible_collections.qumulo.cluster.plugins.module_utils.s3 import S3AccessKey

ARGUMENT_SPEC = {
    "user": {"type": "str", "required": True},
    "access_key_id": {"type": "str"},
    "secret_destination": {"type": "path"},
    # Key ids, which the inventory holds in the clear; a secret never passes through this option.
    "declared_access_key_ids": {"type": "list", "elements": "str", "default": [], "no_log": False},
    "state": {"type": "str", "choices": ["present", "absent"], "default": "present"},
}


def main():
    run_resource(qumulo_module(ARGUMENT_SPEC), S3AccessKey)


if __name__ == "__main__":
    main()
