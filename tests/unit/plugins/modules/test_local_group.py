# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.local_group, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import local_group
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID, NO_HEADER

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
GROUPS, USERS = "/v1/groups/", "/v1/users/"
SID = "S-1-5-21-1534280521-3995163514-3722741250-"
BUILT_IN = [{"id": "513", "name": "Users", "sid": SID + "513", "gid": ""}, {"id": "514", "name": "Guests", "sid": SID + "514", "gid": "65534"}]


def group(gid="5000", group_id="1000", name="edge-admins"):
    return {"id": group_id, "name": name, "sid": SID + group_id, "gid": "" if gid is None else gid}


def user(name, user_id, primary="513"):
    return {"id": user_id, "name": name, "primary_group": primary, "sid": SID + user_id, "uid": "", "home_directory": None, "can_change_password": True}


ADMIN = user("admin", "500")
BACKUP = user("svc-backup", "1001")
OPERATOR = user("svc-ops", "1002")
PRIMARY = user("svc-primary", "1003", primary="1000")  # a member because edge-admins is its primary group
ALREADY = {"error_class": "auth_user_already_in_group_error", "description": "user is already in the group"}
NOT_IN_GROUP = {"error_class": "auth_user_not_in_group_error", "description": "user is not in the group"}


def expect_group(fake, found=True, members=(), gid="5000"):
    fake.expect("GET", GROUPS, response=[*BUILT_IN, group(gid)] if found else BUILT_IN)
    if found:
        fake.expect("GET", "/v1/groups/1000/members/", response=list(members))


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method != "GET" and not e.background and e.path != "/v1/identity/find"]


def test_absent_group_is_created_then_its_members_added(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[ADMIN, BACKUP])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, if_match=NO_HEADER, response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}


def test_group_without_members_is_created_with_no_gid(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": ""}, response=group(None))
    expect_group(fake, gid=None)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins"})

    assert result["changed"] is True, result.get("msg")
    assert result["local_group"] == {"name": "edge-admins", "gid": None, "members": []}


def test_matching_group_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP, PRIMARY])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["local_group"]["members"] == ["svc-backup", "svc-primary"]
    assert writes(fake) == []


def test_members_are_additive_without_purge(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[OPERATOR, BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert result["changed"] is True
    assert result["local_group"]["members"] == ["svc-backup", "svc-ops"]
    assert writes(fake) == ["POST /v1/groups/1000/members/"]


def test_purge_removes_unlisted_members_but_never_a_primary_group_member(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP, OPERATOR, PRIMARY])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR, PRIMARY])
    fake.expect("DELETE", "/v1/groups/1000/members/1002")
    expect_group(fake, members=[BACKUP, PRIMARY])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert result["changed"] is True
    assert writes(fake) == ["DELETE /v1/groups/1000/members/1002"]


def test_gid_change_puts_the_group_with_if_match_from_its_get(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "edge-admins", "gid": "5000"}, if_match='"K8z0Sw"', response=group())
    expect_group(fake)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert result["changed"] is True, result.get("msg")
    assert result["local_group"]["gid"] == 5000


def test_gid_another_writer_set_since_the_read_is_not_written_again(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', status=412, response={"error_class": "http_precondition_failed_error"})
    fake.expect("GET", "/v1/groups/1000", response=group(), etag='"L9a1Tx"')
    expect_group(fake)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == ["PUT /v1/groups/1000"]


def test_member_added_by_another_writer_since_the_read_is_not_an_error(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["local_group"]["members"] == ["svc-backup"]


def test_a_member_another_writer_added_since_the_read_is_not_reported_as_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}


def test_a_task_that_writes_nothing_shows_another_writers_other_member_change_in_neither_side_of_the_diff(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    expect_group(fake, members=[BACKUP, OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup", "svc-ops"]}


def test_a_member_added_beside_one_another_writer_added_is_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1002"}, response=OPERATOR)
    expect_group(fake, members=[BACKUP, OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup", "svc-ops"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_gid_and_a_member_another_writer_set_since_the_read_are_not_reported_as_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', status=412, response={"error_class": "http_precondition_failed_error"})
    fake.expect("GET", "/v1/groups/1000", response=group(), etag='"L9a1Tx"')
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}


def test_a_failed_read_back_after_another_writer_set_the_gid_and_member_reports_no_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', status=412, response={"error_class": "http_precondition_failed_error"})
    fake.expect("GET", "/v1/groups/1000", response=group(), etag='"L9a1Tx"')
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    fake.expect("GET", GROUPS, status=403, response={"error_class": "permission_denied_error", "description": "denied"})

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert (result["failed"], result["changed"]) == (True, False)
    assert "maybe_applied" not in result
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")


def test_a_gid_written_beside_a_member_another_writer_added_is_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "edge-admins", "gid": "5000"}, if_match='"K8z0Sw"', response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=409, response=ALREADY)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_failed_read_back_after_a_member_add_beside_a_gid_another_writer_set_reports_changed(fake_api, run_module):
    """The 412's re-read already holds the gid, so the PUT sends nothing, but the member POST is accepted."""
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', status=412, response={"error_class": "http_precondition_failed_error"})
    fake.expect("GET", "/v1/groups/1000", response=group(), etag='"L9a1Tx"')
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    fake.expect("GET", GROUPS, status=403, response={"error_class": "permission_denied_error", "description": "denied"})

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "maybe_applied" not in result


def test_a_member_another_writer_removed_since_the_read_is_not_an_error_or_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP, OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("DELETE", "/v1/groups/1000/members/1002", status=404, response=NOT_IN_GROUP)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}


def test_a_member_removed_beside_one_another_writer_removed_is_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP, OPERATOR, OTHER])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR, OTHER])
    fake.expect("DELETE", "/v1/groups/1000/members/1002", status=404, response=NOT_IN_GROUP)
    fake.expect("DELETE", "/v1/groups/1000/members/1004")
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_member_whose_user_another_writer_deleted_since_the_read_is_not_an_error_or_a_change(fake_api, run_module):
    """The group's first read lists svc-ops; by the list of users, another writer has deleted that user."""
    fake = fake_api()
    expect_group(fake, members=[BACKUP, OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP])
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


def test_the_read_back_still_holds_the_group_to_a_member_removal_the_cluster_answered_not_in_group(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP, OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("DELETE", "/v1/groups/1000/members/1002", status=404, response=NOT_IN_GROUP)
    expect_group(fake, members=[BACKUP, OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert result["failed"] is True
    assert result["msg"].endswith("did not converge on members")


def test_member_post_refused_for_another_reason_fails(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[BACKUP])
    refused = {"error_class": "auth_user_not_found_error", "description": "no such user"}
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=404, response=refused)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert result["failed"] is True
    assert not result.get("changed")
    assert "auth_user_not_found_error" in result["msg"]


DENIED = {"error_class": "permission_denied_error", "description": "denied"}


def test_a_member_add_refused_after_the_create_fails_as_a_change_naming_the_create(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[ADMIN, BACKUP])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=403, response=DENIED)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "maybe_applied" not in result
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert result["msg"].endswith("; this task had already created local group 'edge-admins'")


def test_a_group_post_refused_before_any_write_reports_no_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[ADMIN, BACKUP])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, status=403, response=DENIED)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert result["failed"] is True
    assert not result.get("changed")
    assert "this task had already" not in result["msg"]


def test_a_member_add_refused_after_the_gid_put_fails_as_a_change_naming_the_gid(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "edge-admins", "gid": "5000"}, if_match='"K8z0Sw"', response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, status=403, response=DENIED)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert (result["failed"], result["changed"]) == (True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert result["msg"].endswith("; this task had already set the gid to 5000")


def test_a_member_removal_refused_after_other_member_writes_fails_as_a_change_naming_them(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR, OTHER])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR, OTHER])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    fake.expect("DELETE", "/v1/groups/1000/members/1002")
    fake.expect("DELETE", "/v1/groups/1000/members/1004", status=403, response=DENIED)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert (result["failed"], result["changed"]) == (True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert result["msg"].endswith("; this task had already added svc-backup, removed svc-ops")


def test_a_gid_put_whose_read_finds_the_group_deleted_still_fails_as_deleted_without_a_change(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("GET", "/v1/groups/1000", status=404, response={"error_class": "auth_group_not_found_error", "description": "no such group"})

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert result["failed"] is True
    assert not result.get("changed")
    assert result["msg"].startswith("local group 'edge-admins' was deleted by another client after this task read it")
    assert writes(fake) == []


def test_missing_member_fails_and_names_it(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[ADMIN])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert result["failed"] is True
    assert "local user 'svc-backup' does not exist" in result["msg"]
    assert writes(fake) == []


def test_check_mode_reports_a_missing_member_as_a_change_with_a_note(fake_api, run_module):
    """In a fresh baseline run in check mode, the users the group lists are created by a later task."""
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[ADMIN])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]}, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "local user 'svc-backup' does not exist yet" in " ".join(result["notes"])
    assert writes(fake) == []


def test_check_mode_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000}, check_mode=True)

    assert result["changed"] is True
    assert writes(fake) == []


def test_diff_returns_before_and_after(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True}, check_mode=True, diff=True)

    assert result["diff"] == {
        "before": {"name": "edge-admins", "gid": 5000, "members": ["svc-ops"]},
        "after": {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]},
    }


def test_state_absent_deletes(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("DELETE", "/v1/groups/1000")

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "state": "absent"})

    assert result["changed"] is True
    assert result["local_group"] == {}


def test_state_absent_on_missing_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "state": "absent"})

    assert result["changed"] is False
    assert writes(fake) == []


@pytest.mark.parametrize("name", ["Users", "Guests"])
def test_deleting_a_built_in_group_fails_before_any_request(fake_api, run_module, name):
    fake = fake_api()

    result = run_module(local_group, {**CONNECTION, "name": name, "state": "absent"})

    assert result["failed"] is True
    assert f"'{name}' is a built-in group, which the cluster never deletes" in result["msg"]
    assert fake.log == []


def test_the_read_back_ignores_a_member_another_writer_added_when_the_task_sets_only_the_gid(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "edge-admins", "gid": "5000"}, if_match='"K8z0Sw"', response=group())
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}


def test_the_read_back_ignores_a_gid_another_writer_set_when_the_task_sets_only_members(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[OPERATOR, BACKUP], gid="6000")

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"] == {"name": "edge-admins", "gid": 6000, "members": ["svc-backup", "svc-ops"]}


def test_a_412_retry_puts_the_gid_alone_and_the_read_back_ignores_a_member_another_writer_added(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', status=412, response={"error_class": "http_precondition_failed_error"})
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"L9a1Tx"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "edge-admins", "gid": "5000"}, if_match='"L9a1Tx"', response=group())
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["members"] == ["svc-backup"]
    assert writes(fake) == ["PUT /v1/groups/1000", "PUT /v1/groups/1000"]


def test_a_lost_put_is_reconciled_when_another_writer_added_a_member(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', raises=ConnectionResetError())
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["local_group"]["members"] == ["svc-backup"]


def test_a_lost_put_that_did_not_apply_fails_as_maybe_applied_on_the_gid_alone(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', raises=ConnectionResetError())
    expect_group(fake, gid="4000", members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert result["failed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"].endswith("did not converge on gid")
    assert (result["expected"], result["observed"]) == ({"gid": 5000}, {"gid": 4000})


def test_a_lost_member_post_that_did_not_apply_fails_as_maybe_applied_on_members(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    expect_group(fake, members=[OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert result["failed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"].endswith("did not converge on members")
    assert (result["expected"], result["observed"]) == ({"members": ["svc-backup"]}, {"members": ["svc-ops"]})


# A name in another letter case: the cluster keeps local names unique under Unicode case folding (#412)


def test_a_lost_last_member_delete_names_no_write_never_sent(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP, OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("DELETE", "/v1/groups/1000/members/1002", raises=ConnectionResetError())
    expect_group(fake, members=[BACKUP, OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on members")


def test_a_lost_member_post_on_a_create_names_the_member_adds_never_sent(fake_api, run_module):
    """A lost write the read does not show stops the writes after it, and the message says a rerun sends them."""
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000/members/", response=[])  # whether the lost write took (#589)
    expect_group(fake)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup", "svc-ops"]})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on members; not sent after the lost write: add svc-ops; run the task again")
    assert writes(fake) == ["POST /v1/groups/", "POST /v1/groups/1000/members/"]


def test_a_lost_group_post_names_every_member_add(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, raises=ConnectionResetError())
    fake.expect("GET", GROUPS, response=BUILT_IN)  # whether the lost write took (#589)
    expect_group(fake, found=False)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup", "svc-ops"]})

    assert (result["failed"], result["maybe_applied"]) == (True, True)
    assert result["msg"].endswith("; not sent after the lost write: add svc-backup, add svc-ops; run the task again")


def test_a_lost_gid_put_names_the_member_writes_never_sent(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000", members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000", response=group("4000"))  # whether the lost write took (#589)
    expect_group(fake, gid="4000", members=[OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"], "purge": True})

    assert (result["failed"], result["maybe_applied"]) == (True, True)
    assert result["msg"].endswith("; not sent after the lost write: add svc-backup, remove svc-ops; run the task again")


def test_a_lost_member_post_on_an_update_names_the_removals_never_sent(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000/members/", response=[OPERATOR])  # whether the lost write took (#589)
    expect_group(fake, members=[OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert (result["failed"], result["maybe_applied"]) == (True, True)
    assert result["msg"].endswith("; not sent after the lost write: remove svc-ops; run the task again")


# A lost write that the read shows took is settled, so the writes not yet sent after it are sent (#589).
RECONCILED = ["write reconciled after a lost connection"]


def test_a_lost_group_post_the_read_shows_carries_on_with_the_member_adds(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, raises=ConnectionResetError())
    fake.expect("GET", GROUPS, response=[*BUILT_IN, group()])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1002"}, response=OPERATOR)
    expect_group(fake, members=[BACKUP, OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup", "svc-ops"]})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, RECONCILED)
    assert "maybe_applied" not in result


def test_a_lost_group_post_whose_read_shows_another_gid_names_every_member_add(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[BACKUP])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, raises=ConnectionResetError())
    fake.expect("GET", GROUPS, response=[*BUILT_IN, group("4000")])
    expect_group(fake, gid="4000")

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on gid, members; not sent after the lost write: add svc-backup; run the task again")


def test_a_lost_gid_put_the_read_shows_carries_on_with_the_member_writes(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000", members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000", response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    fake.expect("DELETE", "/v1/groups/1000/members/1002")
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, RECONCILED)
    assert result["local_group"] == {"name": "edge-admins", "gid": 5000, "members": ["svc-backup"]}


def test_a_lost_member_post_the_read_shows_carries_on_with_the_removals(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000/members/", response=[BACKUP, OPERATOR])
    fake.expect("DELETE", "/v1/groups/1000/members/1002")
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, RECONCILED)


def test_a_lost_member_post_whose_read_is_lost_too_names_the_writes_never_sent(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000/members/", raises=ConnectionResetError())

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True, "retry_timeout": 0})

    assert (result["failed"], result["changed"], result["maybe_applied"], result["cluster_unanswered"]) == (True, True, True, True)
    assert "; reading back failed: " in result["msg"]
    assert result["msg"].endswith("; not sent after the lost write: remove svc-ops; run the task again")
    assert "this task had already" not in result["msg"]


def test_a_second_and_a_last_lost_write_the_reads_show_carry_on_and_settle(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000", members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000", response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000/members/", response=[BACKUP, OPERATOR])
    fake.expect("DELETE", "/v1/groups/1000/members/1002", raises=ConnectionResetError())
    expect_group(fake, members=[BACKUP])  # the last write is settled by the read-back, as before

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, RECONCILED)


def test_a_second_lost_write_the_read_does_not_show_names_the_writes_still_unsent(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000", members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000", response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    fake.expect("GET", "/v1/groups/1000/members/", response=[OPERATOR])
    expect_group(fake, members=[OPERATOR])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"], "purge": True})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on members; not sent after the lost write: remove svc-ops; run the task again")


def test_absent_finds_the_group_under_another_letter_case_and_deletes_it(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("DELETE", "/v1/groups/1000")

    result = run_module(local_group, {**CONNECTION, "name": "EDGE-Admins", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert writes(fake) == ["DELETE /v1/groups/1000"]


def test_a_gid_change_under_another_letter_case_puts_the_name_the_cluster_keeps(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, gid="4000")
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "edge-admins", "gid": "5000"}, if_match='"K8z0Sw"', response=group())
    expect_group(fake)

    result = run_module(local_group, {**CONNECTION, "name": "EDGE-Admins", "gid": 5000})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["name"] == "edge-admins"


def test_a_member_in_another_letter_case_is_the_member_the_group_holds(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["SVC-Backup"], "purge": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["local_group"]["members"] == ["svc-backup"]
    assert writes(fake) == []


def test_a_new_member_in_another_letter_case_is_added_and_the_read_back_converges(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[ADMIN, BACKUP])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["SVC-Backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["members"] == ["svc-backup"]


def test_the_gid_put_keeps_a_letter_case_another_writer_gave_the_name_since_the_first_read(fake_api, run_module):
    """The read-back then shows the other writer's spelling, which is the same name as the task's."""
    fake = fake_api()
    expect_group(fake, gid="4000")
    renamed = group("4000", name="EDGE-Admins")
    fake.expect("GET", "/v1/groups/1000", response=renamed, etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", body={"id": "1000", "name": "EDGE-Admins", "gid": "5000"}, if_match='"K8z0Sw"', response=group(name="EDGE-Admins"))
    fake.expect("GET", GROUPS, response=[*BUILT_IN, group(name="EDGE-Admins")])
    fake.expect("GET", "/v1/groups/1000/members/", response=[])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["name"] == "EDGE-Admins"


def test_check_mode_notes_a_missing_member_named_in_two_letter_cases_once(fake_api, run_module):
    fake = fake_api()
    expect_group(fake)
    fake.expect("GET", USERS, response=[ADMIN])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["SVC-New", "svc-new"]}, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert len(result["notes"]) == 1
    assert len(result["local_group"]["members"]) == 1


@pytest.mark.parametrize("name", ["users", "GUESTS"])
def test_deleting_a_built_in_group_in_another_letter_case_fails_before_any_request(fake_api, run_module, name):
    fake = fake_api()

    result = run_module(local_group, {**CONNECTION, "name": name, "state": "absent"})

    assert result["failed"] is True
    assert f"'{name}' is a built-in group, which the cluster never deletes" in result["msg"]
    assert fake.log == []


# Members with purge: false: the read-back holds the group to the members the task names (#404)

OTHER = user("svc-other", "1004")


def test_without_purge_the_read_back_ignores_a_member_another_writer_removed(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["members"] == ["svc-backup"]


def test_without_purge_the_read_back_ignores_a_member_another_writer_added(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR, OTHER])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[OPERATOR, BACKUP, OTHER])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["members"] == ["svc-backup", "svc-ops", "svc-other"]


def test_without_purge_a_lost_member_post_is_reconciled_when_another_writer_removed_a_member(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, raises=ConnectionResetError())
    expect_group(fake, members=[BACKUP])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["local_group"]["members"] == ["svc-backup"]


def test_without_purge_the_read_back_of_a_new_group_ignores_a_member_another_writer_added(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, found=False)
    fake.expect("GET", USERS, response=[ADMIN, BACKUP, OTHER])
    fake.expect("POST", GROUPS, body={"name": "edge-admins", "gid": "5000"}, response=group())
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[BACKUP, OTHER])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_group"]["members"] == ["svc-backup", "svc-other"]


def test_without_purge_the_read_back_takes_a_member_in_another_letter_case(fake_api, run_module):
    """Another writer may change a member's letter case between the task's read and its read-back."""
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    expect_group(fake, members=[OPERATOR, user("SVC-Backup", "1001")])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["local_group"]["members"] == ["SVC-Backup", "svc-ops"]


def test_with_purge_the_read_back_holds_the_group_to_the_whole_member_list(fake_api, run_module):
    fake = fake_api()
    expect_group(fake, members=[OPERATOR])
    fake.expect("GET", USERS, response=[BACKUP, OPERATOR, OTHER])
    fake.expect("POST", "/v1/groups/1000/members/", body={"member_id": "1001"}, response=BACKUP)
    fake.expect("DELETE", "/v1/groups/1000/members/1002")
    expect_group(fake, members=[BACKUP, OTHER])

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "members": ["svc-backup"], "purge": True})

    assert result["failed"] is True
    assert result["msg"].endswith("did not converge on members")


def test_a_failed_read_of_the_users_after_the_gid_put_names_the_gid(fake_api, run_module):
    """With purge and no members to add, the users are first read after the gid PUT, which has changed the group."""
    fake = fake_api()
    expect_group(fake, gid="4000", members=[OPERATOR])
    fake.expect("GET", "/v1/groups/1000", response=group("4000"), etag='"K8z0Sw"')
    fake.expect("PUT", "/v1/groups/1000", if_match='"K8z0Sw"', response=group())
    fake.expect("GET", USERS, status=403, response=DENIED)

    result = run_module(local_group, {**CONNECTION, "name": "edge-admins", "gid": 5000, "members": [], "purge": True})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"].endswith("; this task had already set the gid to 5000")
