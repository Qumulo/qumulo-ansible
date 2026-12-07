# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.role, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import role
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
ROLES = "/v1/auth/roles/"
ROLE = "/v1/auth/roles/Backup-Operators"
MEMBERS = "/v1/auth/roles/Backup-Operators/members?limit=1000"
PRIVILEGES = "/v1/auth/privileges/"
KNOWN = {
    "PRIVILEGE_QUOTA_READ": "View quotas",
    "PRIVILEGE_SNAPSHOT_READ": "View snapshots",
    "PRIVILEGE_SNAPSHOT_WRITE": "Create, modify, and delete snapshots",
}
BACKUP = {"description": "Backups", "privileges": ["PRIVILEGE_QUOTA_READ", "PRIVILEGE_SNAPSHOT_READ"]}
OBSERVERS = {"description": "Read-only access", "privileges": ["PRIVILEGE_QUOTA_READ"]}
BUILT_IN = {"Administrators": {"description": "All", "privileges": list(KNOWN)}, "Observers": OBSERVERS}
ARGS = {"name": "Backup-Operators", "description": "Backups", "privileges": ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_QUOTA_READ"]}


def listing(**custom):
    return {**BUILT_IN, **custom}


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method != "GET" and not e.background]


def test_absent_role_is_created(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())
    fake.expect("GET", PRIVILEGES, response=KNOWN)
    fake.expect("POST", ROLES, body={**ARGS, "privileges": sorted(ARGS["privileges"])}, response={"name": "Backup-Operators", **BACKUP}, etag='"AQAAAA"')
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))

    result = run_module(role, {**CONNECTION, **ARGS})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["role"] == {"name": "Backup-Operators", **BACKUP}


def test_a_new_role_without_description_or_privileges_gets_empty_ones(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())
    fake.expect("POST", ROLES, body={"name": "Empty", "description": "", "privileges": []}, response={"name": "Empty", "description": "", "privileges": []})
    fake.expect("GET", ROLES, response=listing(Empty={"description": "", "privileges": []}))

    result = run_module(role, {**CONNECTION, "name": "Empty"})

    assert result["changed"] is True, result.get("msg")
    assert result["role"] == {"name": "Empty", "description": "", "privileges": []}


def test_matching_in_another_case_and_order_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))

    result = run_module(role, {**CONNECTION, **ARGS, "name": "backup-operators"})

    assert result["changed"] is False, result.get("msg")
    assert result["role"] == {"name": "Backup-Operators", **BACKUP}
    assert writes(fake) == []


def test_a_role_is_found_in_the_list_never_by_its_own_get(fake_api, run_module):
    """QUIRK-030: a GET of a missing role answers 404 http_not_found_error, as a missing route does; the list tells them apart."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())
    fake.expect("GET", PRIVILEGES, response=KNOWN)

    result = run_module(role, {**CONNECTION, **ARGS}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert [e.path for e in fake.log if not e.background] == [ROLES, PRIVILEGES]


def test_changes_are_patched_with_the_role_s_etag(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", PRIVILEGES, response=KNOWN)
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"privileges": ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_SNAPSHOT_WRITE"]}, if_match='"AQAAAA"', response=BACKUP)
    changed = {**BACKUP, "privileges": ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_SNAPSHOT_WRITE"]}
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": changed}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "privileges": ["PRIVILEGE_SNAPSHOT_WRITE", "PRIVILEGE_SNAPSHOT_READ"]})

    assert result["changed"] is True, result.get("msg")
    assert result["role"]["privileges"] == ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_SNAPSHOT_WRITE"]


def test_a_description_alone_is_patched_without_reading_privileges(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', response=BACKUP)
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**BACKUP, "description": "Nightly backups"}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert result["changed"] is True, result.get("msg")


def test_unknown_privileges_fail_before_any_write(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())
    fake.expect("GET", PRIVILEGES, response=KNOWN)

    result = run_module(role, {**CONNECTION, **ARGS, "privileges": ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_NOPE", "PRIVILEGE_ZAP"]}, check_mode=True)

    assert result["failed"] is True
    assert "PRIVILEGE_NOPE, PRIVILEGE_ZAP" in result["msg"]
    assert writes(fake) == []


def test_check_mode_and_diff_show_the_role_and_send_no_write(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly"}, check_mode=True, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["before"] == {"name": "Backup-Operators", **BACKUP}
    assert result["diff"]["after"] == {"name": "Backup-Operators", **BACKUP, "description": "Nightly"}
    assert writes(fake) == []


def test_a_built_in_role_that_matches_is_unchanged(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())

    result = run_module(role, {**CONNECTION, "name": "observers", "privileges": ["PRIVILEGE_QUOTA_READ"]})

    assert result["changed"] is False, result.get("msg")
    assert result["role"] == {"name": "Observers", **OBSERVERS}


def test_a_built_in_role_is_never_changed(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())

    result = run_module(role, {**CONNECTION, "name": "Observers", "description": "Mine now"}, check_mode=True)

    assert result["failed"] is True
    assert "built-in" in result["msg"]
    assert writes(fake) == []


@pytest.mark.parametrize("name", ["Administrators", "data-administrators", "Qumulo-Support", "Observers"])
def test_a_built_in_role_is_never_deleted(fake_api, run_module, name):
    fake = fake_api()

    result = run_module(role, {**CONNECTION, "name": name, "state": "absent"})

    assert result["failed"] is True
    assert "built-in" in result["msg"]
    assert [e for e in fake.log if not e.background] == []


def test_absent_deletes_the_role_with_its_etag(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, response={"members": {}, "paging": {"next": None}})
    fake.expect("GET", ROLE, response=BACKUP, etag='"AgAAAA"')
    fake.expect("DELETE", ROLE, if_match='"AgAAAA"')

    result = run_module(role, {**CONNECTION, "name": "backup-operators", "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert result["role"] == {}
    assert writes(fake) == [f"DELETE {ROLE}"]


ROLE_MISSING = {"error_class": "http_not_found_error", "description": "not found"}  # QUIRK-030
ROLE_ALREADY_DELETED = "another client deleted role 'Backup-Operators' after this task read it"


def test_absent_on_a_role_another_client_deleted_before_the_read_of_its_etag_is_unchanged(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, response={"members": {}, "paging": {"next": None}})
    fake.expect("GET", ROLE, status=404, response=ROLE_MISSING)
    fake.expect("GET", ROLES, response=listing())

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["role"], result["notes"]) == (False, {}, [ROLE_ALREADY_DELETED])
    assert writes(fake) == []


def test_absent_on_a_role_another_client_deleted_before_the_delete_is_unchanged(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, response={"members": {}, "paging": {"next": None}})
    fake.expect("GET", ROLE, response=BACKUP, etag='"AgAAAA"')
    fake.expect("DELETE", ROLE, if_match='"AgAAAA"', status=404, response=ROLE_MISSING)
    fake.expect("GET", ROLES, response=listing())

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (False, [ROLE_ALREADY_DELETED])


def test_absent_on_a_role_another_client_deleted_before_its_members_were_read_is_unchanged(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, status=404, response=ROLE_MISSING)
    fake.expect("GET", ROLES, response=listing())

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["role"], result["notes"]) == (False, {}, [ROLE_ALREADY_DELETED])
    assert writes(fake) == []


MEMBER = {"domain": "LOCAL", "auth_id": "1001", "uid": None, "gid": None, "sid": "S-1-5-21-1-2-3-1001", "name": "svc-backup"}


def test_absent_with_members_fails_before_the_delete(fake_api, run_module):
    """The cluster answers such a DELETE with non_empty_role_error; the module refuses first, naming what removes them."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, response={"members": {"1001": MEMBER}, "paging": {"next": None}})

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert result["failed"] is True
    assert "1 member" in result["msg"] and "role_member" in result["msg"]
    assert writes(fake) == []


def test_in_check_mode_absent_with_members_is_a_delete_with_a_note(fake_api, run_module):
    """A check run cannot see an earlier role_member task remove the members, so it predicts the delete."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, response={"members": {"1001": MEMBER}, "paging": {"next": None}})

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert any("1 member" in note and "earlier task" in note for note in result["notes"]), result.get("notes")
    assert writes(fake) == []


def test_every_privilege_removed_is_patched_without_reading_the_privileges(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"privileges": []}, if_match='"AQAAAA"', response=BACKUP)
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**BACKUP, "privileges": []}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "privileges": []})

    assert result["changed"] is True, result.get("msg")
    assert result["role"]["privileges"] == []


def test_absent_role_that_does_not_exist_is_unchanged(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_a_lost_create_is_reconciled_by_reading_back(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing())
    fake.expect("GET", PRIVILEGES, response=KNOWN)
    fake.expect("POST", ROLES, raises=TimeoutError("timed out"))
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))

    result = run_module(role, {**CONNECTION, **ARGS})

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]


PRECONDITION_FAILED = {"error_class": "http_precondition_failed_error"}
NIGHTLY = {**BACKUP, "description": "Nightly backups"}
FEWER = ["PRIVILEGE_QUOTA_READ"]


def test_a_412_keeps_another_writers_change_to_privileges_the_task_leaves_unset(fake_api, run_module):
    """The retry sends the description alone, with the re-read's ETag; the privileges another writer removed stay removed."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ROLE, response={**BACKUP, "privileges": FEWER}, etag='"AgAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AgAAAA"', response={**NIGHTLY, "privileges": FEWER})
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**NIGHTLY, "privileges": FEWER}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["role"] == {"name": "Backup-Operators", "description": "Nightly backups", "privileges": FEWER}


# QUIRK-030: a role another client deleted reads as 404 http_not_found_error, the class of a missing route.
ROLE_GONE = {"error_class": "http_not_found_error", "description": "not found"}
DELETED = "role 'Backup-Operators' was deleted by another client after this task read it"


def test_a_412_whose_reread_finds_the_role_deleted_fails_as_deleted(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ROLE, status=404, response=ROLE_GONE)

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert result["failed"] is True
    assert result["msg"] == f"{DELETED}, so the task's write to it was not applied; re-run the task (HTTP 404 http_not_found_error: not found)"
    assert (result["status"], result["error_class"]) == (404, "http_not_found_error")


def test_a_write_whose_own_read_finds_the_role_deleted_fails_as_deleted(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, status=404, response=ROLE_GONE)

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert result["failed"] is True
    assert result["msg"].startswith(DELETED)
    assert writes(fake) == []


def test_a_patch_answered_404_whose_reread_finds_the_role_deleted_fails_as_deleted(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', status=404, response=ROLE_GONE)
    fake.expect("GET", ROLE, status=404, response=ROLE_GONE)

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert result["failed"] is True
    assert result["msg"] == f"{DELETED}, so the task's write to it was not applied; re-run the task (HTTP 404 http_not_found_error: not found)"


def test_a_patch_answered_404_whose_reread_finds_the_role_fails_with_the_patch_s_answer(fake_api, run_module):
    """The re-read after the PATCH's 404 shows the role, so the 404 is the cluster's answer about something else, as it is."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', status=404, response=ROLE_GONE)
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert result["failed"] is True
    assert result["msg"].startswith("PATCH /v1/auth/roles/Backup-Operators failed: HTTP 404 http_not_found_error")
    assert (result["status"], result["error_class"]) == (404, "http_not_found_error")


def test_the_diff_shows_the_read_the_write_was_built_on_as_before_without_a_412(fake_api, run_module):
    """role reads the role again before its PATCH; another writer's change between the two reads is not the task's."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response={**BACKUP, "privileges": FEWER}, etag='"AgAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AgAAAA"', response={**NIGHTLY, "privileges": FEWER})
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**NIGHTLY, "privileges": FEWER}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["diff"] == {
        "before": {"name": "Backup-Operators", "description": "Backups", "privileges": FEWER},
        "after": {"name": "Backup-Operators", "description": "Nightly backups", "privileges": FEWER},
    }


def test_the_read_back_ignores_another_writers_change_to_privileges_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', response=NIGHTLY)
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**NIGHTLY, "privileges": FEWER}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["role"]["privileges"] == FEWER


def test_a_lost_patch_is_reconciled_when_another_writer_changed_privileges_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', raises=TimeoutError("timed out"))
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**NIGHTLY, "privileges": FEWER}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]


def test_a_lost_patch_that_did_not_apply_fails_as_maybe_applied_on_the_description_alone(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', raises=TimeoutError("timed out"))
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**BACKUP, "privileges": FEWER}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"})

    assert result["failed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"].endswith("did not converge on description")


def test_a_412_whose_reread_holds_the_description_writes_nothing_more_whatever_its_privileges(fake_api, run_module):
    """The re-read shows the task's description; the privileges another writer changed are not the task's to put back."""
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"description": "Nightly backups"}, if_match='"AQAAAA"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ROLE, response={**NIGHTLY, "privileges": FEWER}, etag='"AgAAAA"')
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": {**NIGHTLY, "privileges": FEWER}}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "description": "Nightly backups"}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == [f"PATCH {ROLE}"]
    assert result["diff"]["before"] == {"name": "Backup-Operators", "description": "Nightly backups", "privileges": FEWER}


def test_a_privilege_the_task_lists_twice_matches_a_role_that_holds_it_once(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))

    privileges = ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_QUOTA_READ", "PRIVILEGE_SNAPSHOT_READ"]
    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "privileges": privileges})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["role"]["privileges"] == ["PRIVILEGE_QUOTA_READ", "PRIVILEGE_SNAPSHOT_READ"]
    assert writes(fake) == []


def test_a_412_whose_reread_holds_the_privileges_in_another_order_writes_nothing_more_whatever_its_description(fake_api, run_module):
    wanted = ["PRIVILEGE_SNAPSHOT_READ", "PRIVILEGE_SNAPSHOT_WRITE"]
    fake = fake_api()
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", PRIVILEGES, response=KNOWN)
    fake.expect("GET", ROLE, response=BACKUP, etag='"AQAAAA"')
    fake.expect("PATCH", ROLE, body={"privileges": wanted}, if_match='"AQAAAA"', status=412, response=PRECONDITION_FAILED)
    raced = {"description": "Nightly backups", "privileges": list(reversed(wanted))}
    fake.expect("GET", ROLE, response=raced, etag='"AgAAAA"')
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": raced}))

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "privileges": wanted}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == [f"PATCH {ROLE}"]
    assert result["diff"]["before"] == {"name": "Backup-Operators", "description": "Nightly backups", "privileges": wanted}


# A 412 on the DELETE reads the role again, checks its members again, and deletes again (#489).
NO_MEMBERS = {"members": {}, "paging": {"next": None}}


def expect_delete_412(fake):
    fake.expect("GET", ROLES, response=listing(**{"Backup-Operators": BACKUP}))
    fake.expect("GET", MEMBERS, response=NO_MEMBERS)
    fake.expect("GET", ROLE, response=BACKUP, etag='"AgAAAA"')
    fake.expect("DELETE", ROLE, if_match='"AgAAAA"', status=412, response=PRECONDITION_FAILED)


def test_a_412_on_the_delete_reads_again_and_deletes_a_role_another_client_changed(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_delete_412(fake)
    fake.expect("GET", ROLE, response=OBSERVERS, etag='"AwAAAA"')
    fake.expect("GET", MEMBERS, response=NO_MEMBERS)
    fake.expect("DELETE", ROLE, if_match='"AwAAAA"')

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["diff"]["before"]["privileges"] == ["PRIVILEGE_QUOTA_READ"]  # the role as the delete found it


def test_a_412_on_the_delete_whose_reread_has_a_member_deletes_nothing(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_delete_412(fake)
    fake.expect("GET", ROLE, response=BACKUP, etag='"AwAAAA"')
    fake.expect("GET", MEMBERS, response={"members": {"1001": MEMBER}, "paging": {"next": None}})

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert result["failed"] is True
    assert result["msg"].startswith("role 'Backup-Operators' has 1 member, and the cluster refuses to delete a role that still has members")
    assert writes(fake) == [f"DELETE {ROLE}"]


def test_a_412_on_the_delete_whose_reread_finds_the_role_gone_is_satisfied(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_delete_412(fake)
    fake.expect("GET", ROLE, status=404, response=ROLE_MISSING)
    fake.expect("GET", ROLES, response=listing())  # the lookup by name finds no role of the name either

    result = run_module(role, {**CONNECTION, "name": "Backup-Operators", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (False, [ROLE_ALREADY_DELETED])
