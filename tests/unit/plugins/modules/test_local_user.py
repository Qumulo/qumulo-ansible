# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.local_user, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

import json
from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import local_user
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID, NO_HEADER

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
USERS, GROUPS, WHO_AM_I = "/v1/users/", "/v1/groups/", "/v1/session/who-am-i"
SID = "S-1-5-21-1534280521-3995163514-3722741250-"
GROUP_LIST = [
    {"id": "513", "name": "Users", "sid": SID + "513", "gid": ""},
    {"id": "514", "name": "Guests", "sid": SID + "514", "gid": "65534"},
    {"id": "1000", "name": "edge-admins", "sid": SID + "1000", "gid": "5000"},
]


def user(name="svc-backup", user_id="1001", primary="513", uid="", home=None):
    return {"id": user_id, "name": name, "primary_group": primary, "sid": SID + user_id, "uid": uid, "home_directory": home, "can_change_password": True}


ADMIN = user("admin", "500", uid="0")


def expect_user(fake, found=None):
    fake.expect("GET", USERS, response=[ADMIN, *([found] if found else [])])
    fake.expect("GET", GROUPS, response=GROUP_LIST)


def expect_who_am_i(fake, principal=None, token_id=None):
    """The session's user, which the module asks for before it deletes an existing user or changes its password."""
    principal = principal or ADMIN
    fake.expect("GET", WHO_AM_I, response={**principal, "privileges": [], "access_token_id": token_id})


def expect_put(fake, body, before=None, after=None):
    fake.expect("GET", "/v1/users/1001", response=before or user(), etag='"6hzAuA"')
    fake.expect("PUT", "/v1/users/1001", body=body, if_match='"6hzAuA"', response=after)
    fake.expect("GET", USERS, response=[ADMIN, after])


def put_body(**changes):
    return {"id": "1001", "name": "svc-backup", "primary_group": "513", "uid": "", "home_directory": None, "password": None, **changes}


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method not in ("GET",) and not e.background]


def test_absent_user_is_created_with_its_password(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)
    body = {"name": "svc-backup", "primary_group": "1000", "uid": "5001", "home_directory": None, "password": "pw-1"}
    fake.expect("POST", USERS, body=body, if_match=NO_HEADER, response=user(primary="1000", uid="5001"))
    fake.expect("GET", USERS, response=[ADMIN, user(primary="1000", uid="5001")])

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "primary_group": "edge-admins", "uid": 5001, "password": "pw-1"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_user"] == {"name": "svc-backup", "primary_group": "edge-admins", "uid": 5001, "home_directory": None}


def test_new_user_without_a_primary_group_joins_users(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)
    fake.expect("POST", USERS, body={"name": "svc-backup", "primary_group": "513", "uid": "", "home_directory": None, "password": "pw-1"}, response=user())
    fake.expect("GET", USERS, response=[ADMIN, user()])

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "password": "pw-1"})

    assert result["local_user"]["primary_group"] == "Users", result.get("msg")


def test_creating_without_a_password_fails_before_writing(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup"})

    assert result["failed"] is True
    assert "password is needed to create local user 'svc-backup'" in result["msg"]
    assert writes(fake) == []


def test_matching_user_with_update_password_on_create_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user(uid="5001"))

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "uid": 5001, "password": "pw-1"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


def test_empty_home_directory_and_none_are_the_same(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user(home=""))

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "home_directory": ""})

    assert result["changed"] is False
    assert result["local_user"]["home_directory"] is None


def test_uid_change_puts_the_whole_user_without_a_password(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_put(fake, put_body(uid="5001"), after=user(uid="5001"))

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "uid": 5001, "password": "pw-1"})

    assert result["changed"] is True, result.get("msg")
    assert result["local_user"]["uid"] == 5001


def test_update_password_always_sends_it_and_hides_it_from_the_diff(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake)
    expect_put(fake, put_body(password="pw-2"), after=user())

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "password": "pw-2", "update_password": "always"}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert "password" not in result["local_user"]
    assert "password" not in result["diff"]["after"]
    assert result["diff"]["after_header"] == "changed, not shown: password"
    assert "connection_password_changed" not in result
    assert "pw-2" not in json.dumps(result)


def test_check_mode_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "password": "pw-1"}, check_mode=True)

    assert result["changed"] is True
    assert writes(fake) == []


def test_diff_returns_before_and_after(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "primary_group": "edge-admins"}, check_mode=True, diff=True)

    assert result["diff"]["before"] == {"name": "svc-backup", "primary_group": "Users", "uid": None, "home_directory": None}
    assert result["diff"]["after"] == {"name": "svc-backup", "primary_group": "edge-admins", "uid": None, "home_directory": None}


def test_missing_primary_group_fails_naming_it(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "primary_group": "it-missing", "password": "pw-1"})

    assert result["failed"] is True
    assert "local group 'it-missing' does not exist" in result["msg"]
    assert writes(fake) == []


def test_check_mode_reports_a_missing_primary_group_as_a_change_with_a_note(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "primary_group": "it-missing"}, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "local group 'it-missing' does not exist yet" in " ".join(result["notes"])


def test_admin_password_change_needs_allow_admin_password_change(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)

    result = run_module(local_user, {**CONNECTION, "api_username": "svc-ansible", "name": "admin", "password": "pw-2", "update_password": "always"})

    assert result["failed"] is True
    assert "allow_admin_password_change" in result["msg"]
    assert "console and SSH password" in result["msg"]
    assert writes(fake) == []


def test_password_change_of_the_connecting_user_needs_allow_management_disruption(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, user())

    result = run_module(local_user, {**CONNECTION, "api_username": "svc-backup", "name": "svc-backup", "password": "pw-2", "update_password": "always"})

    assert result["failed"] is True
    assert "the user this task connects as" in result["msg"]
    assert "allow_management_disruption" in result["msg"]
    assert writes(fake) == []


def test_connecting_user_found_through_who_am_i_with_an_access_token(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", WHO_AM_I, response={**user(), "privileges": [], "access_token_id": "7"})
    connection = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}

    result = run_module(local_user, {**connection, "name": "svc-backup", "password": "pw-2", "update_password": "always"})

    assert result["failed"] is True
    assert "the user this task connects as" in result["msg"]


def test_allowed_password_change_of_the_connecting_user_says_so(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, user())
    expect_put(fake, put_body(password="pw-2"), after=user())
    args = {"api_username": "svc-backup", "name": "svc-backup", "password": "pw-2", "update_password": "always", "allow_management_disruption": True}

    result = run_module(local_user, {**CONNECTION, **args})

    assert result["changed"] is True, result.get("msg")
    assert result["connection_password_changed"] is True
    assert fake.params["api_password"] == "pw-2"


def test_check_mode_password_change_of_the_connecting_user_does_not_say_so(fake_api, run_module):
    """F2: the role switches its connection password on this flag, and in check mode the cluster keeps the old one."""
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, user())
    args = {"api_username": "svc-backup", "name": "svc-backup", "password": "pw-2", "update_password": "always", "allow_management_disruption": True}

    result = run_module(local_user, {**CONNECTION, **args}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert "connection_password_changed" not in result
    assert writes(fake) == []
    assert fake.params["api_password"] == "secret"


def test_password_change_of_the_token_s_user_keeps_the_token(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", WHO_AM_I, response={**user(), "privileges": [], "access_token_id": "7"})
    expect_put(fake, put_body(password="pw-2"), after=user())
    connection = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}
    args = {"name": "svc-backup", "password": "pw-2", "update_password": "always", "allow_management_disruption": True}

    result = run_module(local_user, {**connection, **args})

    assert result["changed"] is True, result.get("msg")
    assert result["connection_password_changed"] is True
    assert fake.params["api_password"] != "pw-2"


def test_state_absent_deletes(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/users/1001")

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "state": "absent"})

    assert result["changed"] is True
    assert result["local_user"] == {}


def test_state_absent_on_missing_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "state": "absent"})

    assert result["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_deleting_the_connecting_user_needs_allow_management_disruption(fake_api, run_module, check_mode):
    """The cluster deletes the user's access tokens with it, and later tasks could no longer log in as it."""
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, user())

    result = run_module(local_user, {**CONNECTION, "api_username": "svc-backup", "name": "svc-backup", "state": "absent"}, check_mode=check_mode)

    assert result["failed"] is True
    assert result["msg"] == (
        "local user 'svc-backup' is the user this task connects as, and the task would delete it, which would cut this play off from the cluster; "
        "set allow_management_disruption: true, and connect later tasks as another user"
    )
    assert result.get("changed") is not True
    assert writes(fake) == []


def test_deleting_the_user_of_the_connecting_access_token_needs_allow_management_disruption(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", WHO_AM_I, response={**user(), "privileges": [], "access_token_id": "7"})
    connection = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}

    result = run_module(local_user, {**connection, "name": "svc-backup", "state": "absent"})

    assert result["failed"] is True
    assert "local user 'svc-backup' is the user this task connects as" in result["msg"]
    assert result.get("changed") is not True
    assert writes(fake) == []


def test_a_token_connected_delete_of_another_user_needs_no_consent(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", WHO_AM_I, response={**user("svc-other", "1002"), "privileges": [], "access_token_id": "7"})
    fake.expect("DELETE", "/v1/users/1001")
    connection = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}

    result = run_module(local_user, {**connection, "name": "svc-backup", "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v1/users/1001"]


def test_deleting_a_missing_user_with_an_access_token_reads_no_who_am_i(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)
    connection = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}

    result = run_module(local_user, {**connection, "name": "svc-backup", "state": "absent"})

    assert result["changed"] is False, result.get("msg")
    assert WHO_AM_I not in [e.path for e in fake.log]


def test_allowed_delete_of_the_connecting_user_deletes_it(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, user())
    fake.expect("DELETE", "/v1/users/1001")
    args = {"api_username": "svc-backup", "name": "svc-backup", "state": "absent", "allow_management_disruption": True}

    result = run_module(local_user, {**CONNECTION, **args})

    assert result["changed"] is True, result.get("msg")
    assert result["local_user"] == {}


TOKEN_CONNECTION = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}
# Each connection logs in as local svc-backup: the cluster's login folds the letter case, and takes a name qualified
# with the cluster's own domain, or with any domain while the cluster is joined to none, as the local user's.
AS_SVC_BACKUP = {
    "token": TOKEN_CONNECTION,
    "password, another case": {**CONNECTION, "api_username": "SVC-Backup"},
    "password, CLUSTER-qualified": {**CONNECTION, "api_username": "CLUSTER\\svc-backup"},
    "password, @-qualified": {**CONNECTION, "api_username": "svc-backup@cluster.example.com"},
}


@pytest.mark.parametrize("connection", AS_SVC_BACKUP.values(), ids=AS_SVC_BACKUP.keys())
@pytest.mark.parametrize("change", [{"state": "absent"}, {"password": "pw-2", "update_password": "always"}], ids=["delete", "password"])
def test_the_connecting_user_is_found_by_who_am_i_s_id(fake_api, run_module, connection, change):
    """#389: the login name need not spell the user's name, so only who-am-i's id says which user the task connects as."""
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, user())

    result = run_module(local_user, {**connection, "name": "svc-backup", **change})

    assert result["failed"] is True
    assert "local user 'svc-backup' is the user this task connects as" in result["msg"]
    assert writes(fake) == []


@pytest.mark.parametrize("connection", [TOKEN_CONNECTION, {**CONNECTION, "api_username": "CORP\\svc-backup"}], ids=["token", "password"])
def test_a_principal_of_another_id_is_not_the_connecting_user_whatever_its_name(fake_api, run_module, connection):
    """An AD user named like the local one logs in as itself, and who-am-i gives its own auth_id."""
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake, {"id": "12884902891", "name": "CORP\\svc-backup"})
    fake.expect("DELETE", "/v1/users/1001")

    result = run_module(local_user, {**connection, "name": "svc-backup", "state": "absent"})

    assert result["changed"] is True, result.get("msg")


@pytest.mark.parametrize("connection", [TOKEN_CONNECTION, CONNECTION], ids=["token", "password"])
@pytest.mark.parametrize("answer", [{"name": "svc-other"}, {}], ids=["name only", "empty"])
def test_a_who_am_i_answer_without_an_id_is_refused(fake_api, run_module, connection, answer):
    """Without an id nothing rules the user out, and the refusal guards the task's own session."""
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", WHO_AM_I, response={**answer, "privileges": []})

    result = run_module(local_user, {**connection, "name": "svc-backup", "state": "absent"})

    assert result["failed"] is True
    assert "local user 'svc-backup' is the user this task connects as" in result["msg"]
    assert writes(fake) == []


@pytest.mark.parametrize("name", ["admin", "guest"])
def test_deleting_a_built_in_user_fails_before_any_request(fake_api, run_module, name):
    fake = fake_api()

    result = run_module(local_user, {**CONNECTION, "name": name, "state": "absent"})

    assert result["failed"] is True
    assert f"'{name}' is a built-in user, which the cluster never deletes" in result["msg"]
    assert fake.log == []


# A 412 retry or a lost write against a user another writer changed (#383)

ITEM = "/v1/users/1001"
PRECONDITION_FAILED = {"error_class": "http_precondition_failed_error", "description": "etag"}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))
TASK = {**CONNECTION, "name": "svc-backup", "uid": 5001, "password": "pw-1"}


def test_the_put_carries_another_writers_change_the_item_read_shows(fake_api, run_module):
    """The PUT replaces the whole user, so the home directory the task leaves unset goes back as the item read shows it."""
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(home="/home/svc"), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001", home_directory="/home/svc"), if_match='"1"', response=user(uid="5001", home="/home/svc"))
    fake.expect("GET", USERS, response=[ADMIN, user(uid="5001", home="/home/svc")])

    result = run_module(local_user, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["local_user"]["home_directory"] == "/home/svc"


def test_a_412_rebuilds_the_put_from_the_reread(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001"), if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ITEM, response=user(primary="1000"), etag='"2"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001", primary_group="1000"), if_match='"2"', response=user(uid="5001", primary="1000"))
    fake.expect("GET", USERS, response=[ADMIN, user(uid="5001", primary="1000")])

    result = run_module(local_user, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_user"]["primary_group"] == "edge-admins"


def test_a_412_whose_reread_already_holds_the_uid_writes_nothing_more(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001"), if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ITEM, response=user(uid="5001"), etag='"2"')
    fake.expect("GET", USERS, response=[ADMIN, user(uid="5001")])

    result = run_module(local_user, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == [f"PUT {ITEM}"]


def test_the_read_back_ignores_another_writers_change_to_an_option_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_put(fake, put_body(uid="5001"), after=user(uid="5001", home="/home/svc"))

    result = run_module(local_user, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_lost_put_is_reconciled_when_another_writer_changed_an_option_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001"), if_match='"1"', raises=LOST)
    fake.expect("GET", USERS, response=[ADMIN, user(uid="5001", home="/home/svc")])

    result = run_module(local_user, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]


def test_a_lost_put_that_did_not_apply_fails_as_maybe_applied_on_the_uid_alone(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001"), if_match='"1"', raises=LOST)
    fake.expect("GET", USERS, response=[ADMIN, user(home="/home/svc")])

    result = run_module(local_user, TASK)

    assert result["failed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"].endswith("did not converge on uid")


def test_a_primary_group_the_task_sets_goes_by_its_id_over_the_item_read(fake_api, run_module):
    """The task names the group; the PUT carries its id, with the home directory the item read shows."""
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(home="/home/svc"), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(primary_group="1000", home_directory="/home/svc"), if_match='"1"', response=user(primary="1000", home="/home/svc"))
    fake.expect("GET", USERS, response=[ADMIN, user(primary="1000", home="/home/svc")])

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "primary_group": "edge-admins", "password": "pw-1"})

    assert not result.get("failed"), result.get("msg")
    assert result["local_user"]["primary_group"] == "edge-admins"


def test_a_412_with_update_password_always_writes_the_password_again(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake)
    fake.expect("GET", ITEM, response=user(), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(password="pw-2"), if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ITEM, response=user(), etag='"2"')
    fake.expect("PUT", ITEM, body=put_body(password="pw-2"), if_match='"2"', response=user())
    fake.expect("GET", USERS, response=[ADMIN, user()])

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "password": "pw-2", "update_password": "always"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert writes(fake) == [f"PUT {ITEM}", f"PUT {ITEM}"]


def test_an_empty_primary_group_is_unset_so_a_412_keeps_another_writers_group(fake_api, run_module):
    """primary_group: "" leaves the group to the cluster, as desired() reads it, so the retry sends the re-read's group."""
    fake = fake_api()
    expect_user(fake, user())
    fake.expect("GET", ITEM, response=user(), etag='"1"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001"), if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ITEM, response=user(primary="1000"), etag='"2"')
    fake.expect("PUT", ITEM, body=put_body(uid="5001", primary_group="1000"), if_match='"2"', response=user(uid="5001", primary="1000"))
    fake.expect("GET", USERS, response=[ADMIN, user(uid="5001", primary="1000")])

    result = run_module(local_user, {**TASK, "primary_group": ""})

    assert not result.get("failed"), result.get("msg")
    assert result["local_user"]["primary_group"] == "edge-admins"


# A name in another letter case: the cluster keeps local names unique under Unicode case folding (#412)


def test_absent_finds_the_user_under_another_letter_case_and_deletes_it(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/users/1001")

    result = run_module(local_user, {**CONNECTION, "name": "SVC-Backup", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert writes(fake) == ["DELETE /v1/users/1001"]


def test_present_finds_the_user_under_another_letter_case_and_reports_the_name_the_cluster_keeps(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user(uid="5001"))

    result = run_module(local_user, {**CONNECTION, "name": "SVC-Backup", "uid": 5001, "password": "pw-1"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["local_user"]["name"] == "svc-backup"
    assert writes(fake) == []


def test_a_change_under_another_letter_case_puts_the_name_the_cluster_keeps(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user())
    expect_put(fake, put_body(uid="5001"), after=user(uid="5001"))

    result = run_module(local_user, {**CONNECTION, "name": "SVC-Backup", "uid": 5001, "password": "pw-1"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_user"]["name"] == "svc-backup"


def test_the_put_keeps_a_letter_case_another_writer_gave_the_name_since_the_first_read(fake_api, run_module):
    """The read-back then shows the other writer's spelling, which is the same name as the task's."""
    fake = fake_api()
    expect_user(fake, user())
    renamed = user(name="SVC-Backup")
    expect_put(fake, put_body(name="SVC-Backup", uid="5001"), before=renamed, after=user(name="SVC-Backup", uid="5001"))

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "uid": 5001, "password": "pw-1"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["local_user"]["name"] == "SVC-Backup"


def test_a_primary_group_in_another_letter_case_is_the_group_the_cluster_keeps(fake_api, run_module):
    fake = fake_api()
    expect_user(fake, user(primary="1000"))

    result = run_module(local_user, {**CONNECTION, "name": "svc-backup", "primary_group": "EDGE-Admins"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["local_user"]["primary_group"] == "edge-admins"
    assert writes(fake) == []


@pytest.mark.parametrize("name", ["Admin", "GUEST"])
def test_deleting_a_built_in_user_in_another_letter_case_fails_before_any_request(fake_api, run_module, name):
    fake = fake_api()

    result = run_module(local_user, {**CONNECTION, "name": name, "state": "absent"})

    assert result["failed"] is True
    assert f"'{name}' is a built-in user, which the cluster never deletes" in result["msg"]
    assert fake.log == []


def test_the_admin_password_in_another_letter_case_needs_allow_admin_password_change(fake_api, run_module):
    fake = fake_api()
    expect_user(fake)

    result = run_module(local_user, {**CONNECTION, "api_username": "svc-ansible", "name": "Admin", "password": "pw-2", "update_password": "always"})

    assert result["failed"] is True
    assert "allow_admin_password_change" in result["msg"]
    assert writes(fake) == []
