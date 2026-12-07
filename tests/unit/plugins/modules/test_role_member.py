# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.role_member, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import role_member
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
MEMBERS = "/v1/auth/roles/Observers/members?limit=1000"
ADMIN_MEMBERS = "/v1/auth/roles/Administrators/members?limit=1000"
SID = "S-1-5-21-1534280521-3995163514-3722741250-"
NO_SUCH_ROUTE = {"error_class": "http_not_found_error", "description": "it-missing"}


def local(name, auth_id):
    return {"domain": "LOCAL", "auth_id": auth_id, "uid": None, "gid": None, "sid": SID + auth_id, "name": name}


ADMIN = local("admin", "500")
BACKUP = local("svc-backup", "1001")
MONITOR = local("svc-monitor", "1002")
WHO_AM_I = "/v1/session/who-am-i"
AD_ADMINS = {"domain": "ACTIVE_DIRECTORY", "auth_id": "12884902889", "uid": None, "gid": None, "sid": "S-1-5-21-9-9-9-1110", "name": "CORP\\Qumulo-Admins"}


def expect_who_am_i(fake, principal=None):
    """The session's principal, which the module asks for before it removes a member."""
    principal = principal or ADMIN
    fake.expect("GET", WHO_AM_I, response={"id": principal["auth_id"], "name": principal["name"], "privileges": []})


def page(*identities, next_page=None):
    return {"members": {i["auth_id"]: i for i in identities}, "paging": {"next": next_page}}


def setup(fake_api, *known):
    fake = fake_api()
    fake.identities = list(known)
    return fake


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method in ("POST", "DELETE") and not e.background]


def test_absent_member_is_assigned_by_auth_id(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("GET", MEMBERS, response=page(BACKUP))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["role_member"] == {"role": "Observers", "members": ["local:svc-backup"]}


def test_assigned_member_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert result["changed"] is False, result.get("msg")
    assert result["role_member"]["members"] == ["local:svc-backup", "local:svc-monitor"]
    assert writes(fake) == []


def test_same_ad_trustee_written_another_way_is_the_same_member(fake_api, run_module):
    fake = setup(fake_api)
    fake.identities = [{**AD_ADMINS, "name": "Qumulo-Admins@corp.example.com"}]
    fake.expect("GET", ADMIN_MEMBERS, response=page(ADMIN, AD_ADMINS))

    result = run_module(role_member, {**CONNECTION, "role": "Administrators", "members": ["ad:Qumulo-Admins@corp.example.com"]})

    assert result["changed"] is False, result.get("msg")


def test_members_are_followed_across_pages(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, next_page="/v1/auth/roles/Observers/members?after=1001&limit=1000"))
    fake.expect("GET", "/v1/auth/roles/Observers/members?after=1001&limit=1000", response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-monitor"]})

    assert result["changed"] is False, result.get("msg")
    assert result["role_member"]["members"] == ["local:svc-backup", "local:svc-monitor"]


def test_purge_removes_unlisted_members(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1001")
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v1/auth/roles/Observers/members/1001"]


def test_purge_keeps_admin_in_administrators(fake_api, run_module):
    fake = setup(fake_api, AD_ADMINS)
    fake.expect("GET", ADMIN_MEMBERS, response=page(ADMIN, AD_ADMINS))

    result = run_module(
        role_member, {**CONNECTION, "api_username": "svc-ansible", "role": "Administrators", "members": ["ad:CORP\\Qumulo-Admins"], "purge": True}
    )

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_purge_keeps_the_system_user_in_administrators(fake_api, run_module):
    fake = setup(fake_api, AD_ADMINS)
    fake.expect("GET", ADMIN_MEMBERS, response=page(ADMIN, local("system", "501"), AD_ADMINS))

    result = run_module(
        role_member, {**CONNECTION, "api_username": "svc-ansible", "role": "Administrators", "members": ["ad:CORP\\Qumulo-Admins"], "purge": True}
    )

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_purge_removes_an_ad_user_named_admin(fake_api, run_module):
    ad_admin = {**AD_ADMINS, "auth_id": "12884902890", "sid": "S-1-5-21-9-9-9-500", "name": "admin"}
    fake = setup(fake_api, AD_ADMINS)
    fake.expect("GET", ADMIN_MEMBERS, response=page(ADMIN, ad_admin, AD_ADMINS))
    expect_who_am_i(fake, local("svc-ansible", "1005"))
    fake.expect("DELETE", "/v1/auth/roles/Administrators/members/12884902890")
    fake.expect("GET", ADMIN_MEMBERS, response=page(ADMIN, AD_ADMINS))

    result = run_module(
        role_member, {**CONNECTION, "api_username": "svc-ansible", "role": "Administrators", "members": ["ad:CORP\\Qumulo-Admins"], "purge": True}
    )

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v1/auth/roles/Administrators/members/12884902890"]


def test_member_still_missing_after_the_post_fails_reporting_the_change(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("GET", MEMBERS, response=page())

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert result["failed"] is True
    assert result["changed"] is True
    assert "role 'Observers' did not converge: 1 not assigned, 0 not removed" in result["msg"]


DENIED = {"error_class": "permission_denied_error", "description": "denied"}


def test_a_refused_read_after_an_assignment_fails_as_a_change_naming_it(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("GET", MEMBERS, status=403, response=DENIED)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "maybe_applied" not in result
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert result["msg"].endswith("; this task had already assigned local:svc-backup")


def test_an_unanswered_read_after_a_removal_fails_as_a_change_naming_it(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1001")
    fake.expect("GET", MEMBERS, raises=URLError(ConnectionResetError(104, "Connection reset by peer")))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-monitor"], "purge": True, "retry_timeout": 0})

    assert (result["failed"], result["changed"], result["cluster_unanswered"]) == (True, True, True)
    assert "maybe_applied" not in result
    assert result["msg"].endswith("; this task had already removed local:svc-backup")


def test_a_refused_removal_after_an_assignment_fails_as_a_change_naming_it(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page(MONITOR))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1002", status=403, response=DENIED)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"], "purge": True})

    assert (result["failed"], result["changed"]) == (True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert result["msg"].endswith("; this task had already assigned local:svc-backup")


def test_a_refused_first_assignment_reports_no_change(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, status=403, response=DENIED)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert result["failed"] is True
    assert not result.get("changed")
    assert "this task had already" not in result["msg"]


LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))


def test_a_lost_assignment_after_an_answered_one_is_read_back_and_fails_as_maybe_applied_without_the_ending(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(BACKUP))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"]})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("; reading back did not confirm it: role 'Observers' did not converge: 1 not assigned, 0 not removed")
    assert "this task had already" not in result["msg"]


def test_a_lost_assignment_the_read_back_shows_is_reconciled(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(BACKUP))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["role_member"] == {"role": "Observers", "members": ["local:svc-backup"]}


OLD = local("svc-old", "1003")
PURGE_TO_BACKUP_AND_MONITOR = {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"], "purge": True}


def test_a_lost_assignment_the_read_does_not_show_names_the_writes_never_sent_after_it(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(
        "did not converge: 2 not assigned, 1 not removed; not sent after the lost write: assign local:svc-monitor, remove local:svc-old; run the task again"
    )
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members"]


# A lost write that the read shows took is settled, so the writes not yet sent after it are sent (#589).


def test_a_lost_assignment_the_read_shows_carries_on_with_the_writes_not_yet_sent(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, BACKUP))
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, response=MONITOR)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1003")
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "maybe_applied" not in result
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["role_member"]["members"] == ["local:svc-backup", "local:svc-monitor"]


def test_a_lost_assignment_whose_read_is_lost_too_names_the_writes_never_sent(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, raises=LOST)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"], "retry_timeout": 0})

    assert (result["failed"], result["changed"], result["maybe_applied"], result["cluster_unanswered"]) == (True, True, True, True)
    assert "; reading back failed: " in result["msg"]
    assert result["msg"].endswith("; not sent after the lost write: assign local:svc-monitor; run the task again")
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members"]


def test_a_second_lost_write_the_read_shows_carries_on_again(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, BACKUP))
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, BACKUP, MONITOR))
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1003")
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, ["write reconciled after a lost connection"])


def test_a_second_lost_write_the_read_does_not_show_fails_naming_the_writes_still_unsent(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, BACKUP))
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, BACKUP))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge: 1 not assigned, 1 not removed; not sent after the lost write: remove local:svc-old; run the task again")
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members", "POST /v1/auth/roles/Observers/members"]


def test_a_lost_removal_whose_read_back_fails_fails_as_maybe_applied(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1001", raises=LOST)
    fake.expect("GET", MEMBERS, status=403, response=DENIED)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert "; reading back failed: " in result["msg"]


def test_removing_an_ad_member_named_like_the_connecting_user_needs_no_disruption(fake_api, run_module):
    ad_backup = {**AD_ADMINS, "auth_id": "12884902891", "sid": "S-1-5-21-9-9-9-1001", "name": "svc-backup"}
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(ad_backup, MONITOR))
    expect_who_am_i(fake, BACKUP)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/12884902891")
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "api_username": "svc-backup", "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["changed"] is True, result.get("msg")


def test_purge_of_qumulo_support_is_refused_before_any_request(fake_api, run_module):
    fake = setup(fake_api)

    result = run_module(role_member, {**CONNECTION, "role": "Qumulo-Support", "members": [], "purge": True})

    assert result["failed"] is True
    assert "purge is refused for Qumulo-Support" in result["msg"]
    assert fake.log == []


def test_removing_the_connecting_user_needs_allow_management_disruption(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake, BACKUP)

    result = run_module(role_member, {**CONNECTION, "api_username": "svc-backup", "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["failed"] is True
    assert "would remove svc-backup, the user this task connects as, from Observers" in result["msg"]
    assert "allow_management_disruption" in result["msg"]
    assert writes(fake) == []


TOKEN_CONNECTION = {**CONNECTION, "api_password": None, "api_token": "access-v1:abc"}


@pytest.mark.parametrize("connection", [TOKEN_CONNECTION, {**CONNECTION, "api_username": "CLUSTER\\SVC-Backup"}], ids=["token", "password"])
def test_removing_the_connecting_user_is_found_by_who_am_i_s_id(fake_api, run_module, connection):
    """#389: a local user's auth_id is its user id, which who-am-i gives whatever login name the task used."""
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake, BACKUP)

    result = run_module(role_member, {**connection, "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["failed"] is True
    assert "would remove svc-backup, the user this task connects as, from Observers" in result["msg"]
    assert writes(fake) == []


def test_removing_the_ad_user_of_the_connecting_token_needs_allow_management_disruption(fake_api, run_module):
    """#389: who-am-i's id is the token's principal's auth_id in any domain, and the members are keyed by auth_id."""
    ad_user = {**AD_ADMINS, "auth_id": "12884902892", "sid": "S-1-5-21-9-9-9-1105", "name": "CORP\\svc-ansible"}
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(ad_user, MONITOR))
    expect_who_am_i(fake, ad_user)

    result = run_module(role_member, {**TOKEN_CONNECTION, "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["failed"] is True
    assert "would remove CORP\\svc-ansible, the user this task connects as, from Observers" in result["msg"]
    assert writes(fake) == []


def test_removing_a_member_the_token_does_not_belong_to_needs_no_disruption(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake, local("svc-ansible", "1005"))
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1001")
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**TOKEN_CONNECTION, "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["changed"] is True, result.get("msg")


@pytest.mark.parametrize("connection", [TOKEN_CONNECTION, CONNECTION], ids=["token", "password"])
def test_a_who_am_i_answer_without_an_id_refuses_a_removal(fake_api, run_module, connection):
    """Without an id nothing rules a member out, and the refusal guards the task's own privileges."""
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    fake.expect("GET", WHO_AM_I, response={"name": "svc-other", "privileges": []})

    result = run_module(role_member, {**connection, "role": "Observers", "members": ["local:svc-monitor"], "purge": True})

    assert result["failed"] is True
    assert "would remove svc-backup, the user this task connects as, from Observers" in result["msg"]
    assert writes(fake) == []


def test_state_absent_removes_only_listed_members(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1001")
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"], "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert result["role_member"]["members"] == ["local:svc-monitor"]


def test_state_absent_on_a_non_member_is_unchanged(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"], "state": "absent"})

    assert result["changed"] is False, result.get("msg")


def test_check_mode_sends_no_write(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]}, check_mode=True)

    assert result["changed"] is True
    assert writes(fake) == []


def test_check_mode_reports_an_unresolved_trustee_as_a_change_with_a_note(fake_api, run_module):
    fake = setup(fake_api)
    fake.expect("GET", MEMBERS, response=page())

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["ad:CORP\\Qumulo-Admins"]}, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "ad:CORP\\Qumulo-Admins (resolves after an earlier task creates or joins it)" in result["role_member"]["members"]


def test_unresolved_trustee_fails_outside_check_mode(fake_api, run_module):
    fake = setup(fake_api)
    fake.expect("GET", MEMBERS, response=page())

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:it-missing"]})

    assert result["failed"] is True
    assert "trustee 'local:it-missing'" in result["msg"]


def test_bare_name_fails_before_any_request(fake_api, run_module):
    fake = setup(fake_api)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["svc-backup"]})

    assert result["failed"] is True
    assert "a bare name is ambiguous" in result["msg"]
    assert fake.log == []


# The cluster answers the members of a missing role with the error class of a missing route (QUIRK-030), so the module
# reads the list of roles to tell the two apart.
def test_missing_role_fails_naming_it_and_the_module_that_creates_it(fake_api, run_module):
    fake = setup(fake_api)
    fake.expect("GET", "/v1/auth/roles/it-missing/members?limit=1000", status=404, response=NO_SUCH_ROUTE)
    fake.expect("GET", "/v1/auth/roles/", response={"Observers": {}, "Administrators": {}})

    result = run_module(role_member, {**CONNECTION, "role": "it-missing", "members": []})

    assert result["failed"] is True
    assert "role 'it-missing' does not exist" in result["msg"] and "qumulo.cluster.role" in result["msg"]


def test_in_check_mode_a_role_that_does_not_exist_yet_has_no_members_and_a_note(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", "/v1/auth/roles/it-missing/members?limit=1000", status=404, response=NO_SUCH_ROUTE)
    fake.expect("GET", "/v1/auth/roles/", response={"Observers": {}})

    result = run_module(role_member, {**CONNECTION, "role": "it-missing", "members": ["local:svc-backup"]}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert result["role_member"] == {"role": "it-missing", "members": ["local:svc-backup"]}
    assert any("earlier task" in note for note in result["notes"]), result.get("notes")


@pytest.mark.parametrize(
    "args",
    [{"members": ["local:svc-backup"], "state": "absent"}, {"members": [], "purge": True}],
    ids=["absent", "purged to none"],
)
def test_a_role_that_does_not_exist_already_lacks_the_members_a_removal_asks_away(fake_api, run_module, args):
    """An inventory that empties a role and then deletes it runs both again: the second time the role is gone."""
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", "/v1/auth/roles/it-missing/members?limit=1000", status=404, response=NO_SUCH_ROUTE)
    fake.expect("GET", "/v1/auth/roles/", response={"Observers": {}})

    result = run_module(role_member, {**CONNECTION, "role": "it-missing", **args})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["role_member"] == {"role": "it-missing", "members": []}
    assert any("does not exist, so it holds none" in note for note in result["notes"]), result.get("notes")
    # The members need not exist either, so none is looked up.
    assert [e for e in fake.log if e.path == "/v1/identity/find"] == []


RETIREE = "local:it-retiree"


@pytest.mark.parametrize("check_mode", [False, True], ids=["real run", "check mode"])
def test_retiring_a_user_and_its_role_first_removes_a_member_that_is_gone(fake_api, run_module, check_mode):
    """The first run deletes the user, which drops its assignment, then removes it from the role: nothing is left to do."""
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page(BACKUP))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": [RETIREE], "state": "absent"}, check_mode=check_mode)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["role_member"]["members"] == ["local:svc-backup"]
    assert any(f"trustee '{RETIREE}' does not exist" in note for note in result["notes"]), result.get("notes")
    assert writes(fake) == []


def test_retiring_a_user_and_its_role_later_finds_the_role_gone(fake_api, run_module):
    fake = setup(fake_api)
    fake.expect("GET", "/v1/auth/roles/it-old/members?limit=1000", status=404, response=NO_SUCH_ROUTE)
    fake.expect("GET", "/v1/auth/roles/", response={"Observers": {}})

    result = run_module(role_member, {**CONNECTION, "role": "it-old", "members": [RETIREE], "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


def test_absent_removes_the_members_that_exist_and_notes_the_one_that_does_not(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))
    expect_who_am_i(fake)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1001")
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", RETIREE], "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v1/auth/roles/Observers/members/1001"]
    assert any(RETIREE in note for note in result["notes"]), result.get("notes")


def test_a_404_for_a_role_that_exists_is_reported_as_the_cluster_gave_it(fake_api, run_module):
    fake = setup(fake_api)
    fake.expect("GET", MEMBERS, status=404, response=NO_SUCH_ROUTE)
    fake.expect("GET", "/v1/auth/roles/", response={"Observers": {}})

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": []})

    assert result["failed"] is True
    assert "http_not_found_error" in result["msg"]


def test_diff_returns_before_and_after(fake_api, run_module):
    fake = setup(fake_api, MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP))
    expect_who_am_i(fake)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-monitor"], "purge": True}, check_mode=True, diff=True)

    assert result["diff"] == {
        "before": {"role": "Observers", "members": ["local:svc-backup"]},
        "after": {"role": "Observers", "members": ["local:svc-monitor"]},
    }


def test_a_lost_last_assignment_the_read_shows_still_fails_as_maybe_applied_when_an_earlier_one_is_gone(fake_api, run_module):
    """Another client removed the answered assignment before the read: the lost last write's read decides, as before (#589)."""
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"]})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("; reading back did not confirm it: role 'Observers' did not converge: 1 not assigned, 0 not removed")


# The cluster answers an assignment of a member with 400 duplicate_member_error, and the removal of an identity that is no
# member with 400 no_such_member_error (spec 004's research, R4): another client made that write after the task's read (#637).
DUPLICATE = {"error_class": "duplicate_member_error", "description": "User 1001 is already assigned to this role"}
NO_SUCH_MEMBER = {"error_class": "no_such_member_error", "description": "Cannot remove assignment, 1003 is not assigned to this role"}
REFUSED = {"error_class": "bad_request_error", "description": "refused"}


def test_an_assignment_another_client_made_is_no_failure_and_the_task_carries_on(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, status=400, response=DUPLICATE)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, response=MONITOR)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["role_member"]["members"] == ["local:svc-backup", "local:svc-monitor"]


def test_a_removal_another_client_made_after_an_assignment_is_no_failure(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD, MONITOR))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1003", status=400, response=NO_SUCH_MEMBER)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_writes_another_client_made_every_one_of_report_no_change(fake_api, run_module):
    """As local_group's: the task made none of the writes, so the read-back is the state before it too."""
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD, MONITOR))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, status=400, response=DUPLICATE)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1003", status=400, response=NO_SUCH_MEMBER)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == {"role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"]}


def test_a_refusal_after_a_write_another_client_made_reports_no_change(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, status=400, response=DUPLICATE)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, status=403, response=DENIED)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor"]})

    assert result["failed"] is True
    assert not result.get("changed")
    assert result["error_class"] == "permission_denied_error"


def test_another_class_of_400_to_an_assignment_still_fails(fake_api, run_module):
    fake = setup(fake_api, BACKUP)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, status=400, response=REFUSED)

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup"]})

    assert result["failed"] is True
    assert result["error_class"] == "bad_request_error"


# After a lost write that the read shows took, the writes that read shows another client already made are not sent (#637).


def test_after_a_lost_write_the_read_shows_took_the_writes_it_shows_made_are_not_sent(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, BACKUP, MONITOR))
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1003")
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, ["write reconciled after a lost connection"])
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members", "DELETE /v1/auth/roles/Observers/members/1003"]


def test_a_lost_write_whose_read_shows_every_write_after_it_made_ends_on_that_read(fake_api, run_module):
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(BACKUP, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, ["write reconciled after a lost connection"])
    assert result["role_member"]["members"] == ["local:svc-backup", "local:svc-monitor"]
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members"]


def test_a_lost_write_left_last_by_the_read_is_held_to_the_whole_change(fake_api, run_module):
    """The read shows the lost write took and the write after it made, but an answered assignment gone: as a lost last write."""
    fake = setup(fake_api, BACKUP, MONITOR, OLD)
    fake.expect("GET", MEMBERS, response=page())
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, response=BACKUP)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1002"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(MONITOR, OLD))

    result = run_module(role_member, {**CONNECTION, "role": "Observers", "members": ["local:svc-backup", "local:svc-monitor", "local:svc-old"]})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("; reading back did not confirm it: role 'Observers' did not converge: 1 not assigned, 0 not removed")
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members", "POST /v1/auth/roles/Observers/members"]


def test_a_lost_write_the_read_does_not_show_names_only_the_writes_that_read_does_not_show_made(fake_api, run_module):
    """Another client assigned svc-monitor before the read, so the failure does not name its assignment as not sent."""
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, raises=LOST)
    fake.expect("GET", MEMBERS, response=page(OLD, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge: 1 not assigned, 1 not removed; not sent after the lost write: remove local:svc-old; run the task again")
    assert writes(fake) == ["POST /v1/auth/roles/Observers/members"]


def test_a_write_taken_as_another_clients_that_the_read_contradicts_fails_with_the_clusters_answer(fake_api, run_module):
    """The read after the writes still lacks svc-backup and still holds svc-old, so the failure shows what the cluster
    answered each write, as the task did before it took those answers as another client's writes."""
    fake = setup(fake_api, BACKUP, MONITOR)
    fake.expect("GET", MEMBERS, response=page(OLD, MONITOR))
    expect_who_am_i(fake)
    fake.expect("POST", "/v1/auth/roles/Observers/members", body={"auth_id": "1001"}, status=400, response=DUPLICATE)
    fake.expect("DELETE", "/v1/auth/roles/Observers/members/1003", status=400, response=NO_SUCH_MEMBER)
    fake.expect("GET", MEMBERS, response=page(OLD, MONITOR))

    result = run_module(role_member, PURGE_TO_BACKUP_AND_MONITOR)

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == (
        "role 'Observers' did not converge: 1 not assigned, 1 not removed (the cluster answered "
        "HTTP 400 duplicate_member_error: User 1001 is already assigned to this role; "
        "HTTP 400 no_such_member_error: Cannot remove assignment, 1003 is not assigned to this role)"
    )
