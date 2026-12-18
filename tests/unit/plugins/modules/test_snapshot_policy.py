# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.snapshot_policy, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import snapshot_policy
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import ANY, CLUSTER_ID, NO_HEADER
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_local_data import attributes, attributes_path, error

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
STATUSES = "/v3/snapshots/policies/status/"
POLICIES = "/v3/snapshots/policies/"
WEEK = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]
HOURLY = {
    "timezone": "UTC",
    "frequency": "SCHEDULE_HOURLY_OR_LESS",
    "on_days": WEEK,
    "window_start_hour": 0,
    "window_start_minute": 0,
    "window_end_hour": 23,
    "window_end_minute": 59,
    "fire_every_interval": "FIRE_IN_HOURS",
    "fire_every": 1,
}
DAILY = {"timezone": "UTC", "frequency": "SCHEDULE_DAILY_OR_WEEKLY", "hour": 2, "minute": 30, "on_days": ["MON", "FRI"]}
DIR_ID = "126542065494555443589290131459"
KEYS = "/v1/file-system/security/keys/"
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))


def policy(policy_id=1, name="projects-hourly", schedule=None, ttl="7days", enabled=True, path="/data/projects/", file_id=DIR_ID):
    """GET /v3/snapshots/policies/{id} and, with source_file_path, an entry of the status list; the schedule defaults to HOURLY."""
    schedule = schedule or HOURLY
    return {
        "id": policy_id,
        "policy_name": name,
        "snapshot_name_template": "{ID}_{Policy}_{Directory}",
        "source_file_id": file_id,
        "source_file_path": path,
        "schedule": {"id": 1, "creation_schedule": dict(schedule), "expiration_time_to_live": ttl},
        "enabled": enabled,
        "lock_key_ref": None,
    }


def key(key_id, name, disabled=False):
    """A key as GET /v1/file-system/security/keys/{ref} answers it; the public key is not read here."""
    return {"id": key_id, "name": name, "comment": "", "disabled": disabled, "public_key": "MFkwEwexample"}


def sent(fake, method, path):
    return next(e.body for e in fake.log if e.method == method and e.path == path)


def by_id(stored):
    return {k: v for k, v in stored.items() if k != "source_file_path"}


def status_entry(stored):
    """stored as an entry of the status list: the list names the policy's key lock_key, and has no lock_key_ref."""
    return {**{k: v for k, v in stored.items() if k != "lock_key_ref"}, "lock_key": stored.get("lock_key_ref")}


def expect_found(fake, stored, etag='"p1"'):
    fake.expect("GET", STATUSES, response={"entries": [status_entry(stored)]})
    fake.expect("GET", f"{POLICIES}{stored['id']}", response=by_id(stored), etag=etag)


OPTIONS = {
    "policy_name": "projects-hourly",
    "path": "/data/projects",
    "enabled": True,
    "expiration_time_to_live": "7days",
    "snapshot_name_template": "{ID}_{Policy}_{Directory}",
    "schedule": HOURLY,
    "lock_key": None,
}
WANTED_HOURLY = {**HOURLY, "on_days": ["EVERY_DAY"]}
DESIRED = {"policy_name": "projects-hourly", "path": "/data/projects", "expiration_time_to_live": "7days", "schedule": WANTED_HOURLY}


def writes(fake):
    return [e for e in fake.log if e.method in ("POST", "PATCH", "DELETE") and not e.background]


def run(run_module, check_mode=False, diff=False, **args):
    return run_module(snapshot_policy, {**CONNECTION, **args}, check_mode=check_mode, diff=diff)


def test_absent_policy_is_created_with_the_directory_id(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})
    fake.expect("GET", attributes_path("/data/projects"), response=attributes("/data/projects", file_id=DIR_ID))
    fake.expect(
        "POST",
        POLICIES,
        body={
            "policy_name": "projects-hourly",
            "enabled": True,
            "source_file_id": DIR_ID,
            "schedule": {"creation_schedule": HOURLY, "expiration_time_to_live": "7days"},
        },
        response=by_id(policy()),
    )
    expect_found(fake, policy())

    result = run(run_module, **DESIRED)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["snapshot_policy"] == OPTIONS


def test_matching_policy_is_unchanged_and_sends_no_write(fake_api, run_module):
    """EVERY_DAY is the seven days the server lists, and never is the empty TTL it stores."""
    fake = fake_api()
    expect_found(fake, policy(ttl=""))

    result = run(run_module, **{**DESIRED, "expiration_time_to_live": "never", "path": "/data/projects/"}, enabled=True)

    assert result["changed"] is False
    assert result["snapshot_policy"] == {**OPTIONS, "expiration_time_to_live": ""}
    assert writes(fake) == []


# QUIRK-006: any creation_schedule the server receives resets the schedule's anchor, so an unchanged one is never sent.
def test_unchanged_schedule_not_sent(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', response=by_id(policy(enabled=False)))
    expect_found(fake, policy(enabled=False))

    result = run(run_module, **DESIRED, enabled=False)

    assert result["changed"] is True
    assert result["snapshot_policy"]["enabled"] is False


def test_changed_expiration_is_sent_without_the_schedule(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"schedule": {"expiration_time_to_live": "14days"}}, response=by_id(policy(ttl="14days")))
    expect_found(fake, policy(ttl="14days"))

    result = run(run_module, **{**DESIRED, "expiration_time_to_live": "14days"})

    assert result["changed"] is True


def test_changed_schedule_is_sent_whole(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"schedule": {"creation_schedule": DAILY}}, if_match='"p1"', response=by_id(policy(schedule=DAILY)))
    expect_found(fake, policy(schedule=DAILY))

    result = run(run_module, **{**DESIRED, "schedule": {**DAILY, "on_days": ["FRI", "MON", "MON"]}})

    assert result["changed"] is True
    assert result["snapshot_policy"]["schedule"] == DAILY


def test_schedule_fields_the_server_fills_in_are_not_drift(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy())

    result = run(run_module, policy_name="projects-hourly", schedule={"frequency": "SCHEDULE_HOURLY_OR_LESS", "fire_every": 1})

    assert result["changed"] is False
    assert result["snapshot_policy"]["schedule"] == HOURLY


def test_two_policies_with_the_name_fail_naming_both(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": [policy(), policy(policy_id=2, path="/data/other/", file_id="200")]})

    result = run(run_module, **DESIRED, state="absent")

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' names more than one policy (1 on /data/projects/, 2 on /data/other/); rename all but one of them"
    )
    assert writes(fake) == []


def test_path_change_needs_recreate(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy())

    result = run(run_module, **{**DESIRED, "path": "/data/other"})

    assert result["failed"] is True
    assert result["msg"] == "snapshot policy 'projects-hourly': path cannot change in place; set recreate=true to delete and recreate it"
    assert writes(fake) == []


def test_path_change_with_recreate_deletes_and_creates(fake_api, run_module):
    moved = policy(policy_id=2, path="/data/other/", file_id="200")
    fake = fake_api()
    expect_found(fake, policy())
    fake.expect("DELETE", f"{POLICIES}1", if_match=NO_HEADER)
    fake.expect("GET", attributes_path("/data/other"), response=attributes("/data/other", file_id="200"))
    fake.expect(
        "POST",
        POLICIES,
        body={
            "policy_name": "projects-hourly",
            "enabled": True,
            "source_file_id": "200",
            "snapshot_name_template": "{ID}_{Policy}_{Directory}",
            "schedule": {"creation_schedule": HOURLY, "expiration_time_to_live": "7days"},
        },
        response=by_id(moved),
    )
    expect_found(fake, moved)

    result = run(run_module, **{**DESIRED, "path": "/data/other"}, recreate=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["snapshot_policy"]["path"] == "/data/other"


def test_a_recreate_carries_the_lock_key_to_the_new_policy(fake_api, run_module):
    """The recreated policy is created with the key the old one held (spec 026, Decision 2)."""
    moved = {**policy(policy_id=2, path="/data/other/", file_id="200"), "lock_key_ref": "7"}
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("DELETE", f"{POLICIES}1", if_match=NO_HEADER)
    fake.expect("GET", attributes_path("/data/other"), response=attributes("/data/other", file_id="200"))
    fake.expect("POST", POLICIES, body=ANY, response=by_id(moved))
    expect_found(fake, moved)
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))

    result = run(run_module, **{**DESIRED, "path": "/data/other"}, recreate=True)

    assert not result.get("failed"), result.get("msg")
    assert sent(fake, "POST", POLICIES)["lock_key_ref"] == "7"
    assert result["snapshot_policy"]["lock_key"] == "legal-hold"


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_a_recreate_that_would_carry_a_disabled_key_is_refused_before_the_delete(fake_api, run_module, check_mode):
    """The cluster refuses a disabled key on the create, which would come after the delete."""
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold", disabled=True))

    result = run(run_module, check_mode=check_mode, **{**DESIRED, "path": "/data/other"}, recreate=True)

    assert result["failed"] is True
    assert "legal-hold" in result["msg"] and "disabled" in result["msg"]
    assert writes(fake) == []


def test_a_held_key_the_user_may_not_read_is_named_by_its_id_with_a_warning(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", status=403, response=error("access_denied_error"))

    result = run(run_module, **DESIRED)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["snapshot_policy"]["lock_key"] == "7"
    assert any("by id 7" in warning for warning in result["warnings"])


def test_a_recreate_carries_a_held_key_with_an_empty_name_by_its_id(fake_api, run_module):
    """QUIRK-120: a key stored with an empty name is named by its id, so the recreate still carries it."""
    moved = {**policy(policy_id=2, path="/data/other/", file_id="200"), "lock_key_ref": "6"}
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "6"})
    fake.expect("GET", f"{KEYS}6", response=key("6", ""))
    fake.expect("DELETE", f"{POLICIES}1", if_match=NO_HEADER)
    fake.expect("GET", attributes_path("/data/other"), response=attributes("/data/other", file_id="200"))
    fake.expect("POST", POLICIES, body=ANY, response=by_id(moved))
    expect_found(fake, moved)
    fake.expect("GET", f"{KEYS}6", response=key("6", ""))

    result = run(run_module, **{**DESIRED, "path": "/data/other"}, recreate=True)

    assert not result.get("failed"), result.get("msg")
    assert sent(fake, "POST", POLICIES)["lock_key_ref"] == "6"
    assert result["snapshot_policy"]["lock_key"] == "6"


def test_a_key_with_an_empty_name_named_by_its_id_is_set_not_taken_off(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("GET", f"{KEYS}6", response=key("6", ""))
    fake.expect("PATCH", f"{POLICIES}1", body={"lock_key_ref": "6"}, if_match='"p1"', response=by_id({**policy(), "lock_key_ref": "6"}))
    expect_found(fake, {**policy(), "lock_key_ref": "6"})
    fake.expect("GET", f"{KEYS}6", response=key("6", ""))

    result = run(run_module, **DESIRED, lock_key="6")

    assert not result.get("failed"), result.get("msg")
    assert result["snapshot_policy"]["lock_key"] == "6"


def test_a_rerun_naming_a_held_key_with_an_empty_name_by_its_id_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "6"})
    fake.expect("GET", f"{KEYS}6", response=key("6", ""))
    fake.expect("GET", f"{KEYS}6", response=key("6", ""))

    result = run(run_module, **DESIRED, lock_key="6")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_a_recreate_that_would_carry_a_key_the_user_may_not_read_is_refused_before_the_delete(fake_api, run_module, check_mode):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", status=403, response=error("access_denied_error"))

    result = run(run_module, check_mode=check_mode, **{**DESIRED, "path": "/data/other"}, recreate=True)

    assert result["failed"] is True
    assert "PRIVILEGE_FS_KEY_MANAGEMENT_READ" in result["msg"]
    assert writes(fake) == []


def test_a_new_policy_is_created_with_the_key_named(fake_api, run_module):
    created = {**policy(), "lock_key_ref": "7"}
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})
    fake.expect("GET", f"{KEYS}legal-hold", response=key("7", "legal-hold"))
    fake.expect("GET", attributes_path("/data/projects"), response=attributes("/data/projects", file_id=DIR_ID))
    fake.expect("POST", POLICIES, body=ANY, response=by_id(created))
    expect_found(fake, created)
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))

    result = run(run_module, **DESIRED, lock_key="legal-hold")

    assert not result.get("failed"), result.get("msg")
    assert sent(fake, "POST", POLICIES)["lock_key_ref"] == "7"
    assert result["snapshot_policy"]["lock_key"] == "legal-hold"


@pytest.mark.parametrize("ref", ["legal-hold", "7"], ids=["name", "id"])
def test_a_policy_holding_the_key_named_by_name_or_id_is_unchanged(fake_api, run_module, ref):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("GET", f"{KEYS}{ref}", response=key("7", "legal-hold"))

    result = run(run_module, **DESIRED, lock_key=ref)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


def test_another_key_is_patched_by_its_id_and_the_diff_shows_the_names(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("GET", f"{KEYS}archive", response=key("8", "archive"))
    fake.expect("PATCH", f"{POLICIES}1", body={"lock_key_ref": "8"}, if_match='"p1"', response=by_id({**policy(), "lock_key_ref": "8"}))
    expect_found(fake, {**policy(), "lock_key_ref": "8"})
    fake.expect("GET", f"{KEYS}8", response=key("8", "archive"))

    result = run(run_module, diff=True, **DESIRED, lock_key="archive")

    assert not result.get("failed"), result.get("msg")
    assert (result["diff"]["before"]["lock_key"], result["diff"]["after"]["lock_key"]) == ("legal-hold", "archive")


def test_an_empty_lock_key_takes_the_key_off(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("PATCH", f"{POLICIES}1", body={"lock_key_ref": None}, if_match='"p1"', response=by_id(policy()))
    expect_found(fake, policy())

    result = run(run_module, **DESIRED, lock_key="")

    assert not result.get("failed"), result.get("msg")
    assert result["snapshot_policy"]["lock_key"] is None


def test_an_unset_lock_key_keeps_the_policy_s_key(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))

    result = run(run_module, **DESIRED)

    assert result["changed"] is False
    assert result["snapshot_policy"]["lock_key"] == "legal-hold"


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_a_key_that_is_not_in_the_key_store_is_refused(fake_api, run_module, check_mode):
    fake = fake_api()
    expect_found(fake, policy())
    fake.expect("GET", f"{KEYS}legal-hold", status=404, response=error("fs_change_lock_key_store_no_such_key_error"))

    result = run(run_module, check_mode=check_mode, **DESIRED, lock_key="legal-hold")

    assert result["failed"] is True
    assert "holds no key legal-hold" in result["msg"] and "qumulo.cluster.security_key" in result["msg"]
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_a_disabled_key_is_refused(fake_api, run_module, check_mode):
    fake = fake_api()
    expect_found(fake, policy())
    fake.expect("GET", f"{KEYS}legal-hold", response=key("7", "legal-hold", disabled=True))

    result = run(run_module, check_mode=check_mode, **DESIRED, lock_key="legal-hold")

    assert result["failed"] is True
    assert "legal-hold is disabled" in result["msg"]
    assert writes(fake) == []


def test_a_policy_already_holding_a_key_disabled_since_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold", disabled=True))
    fake.expect("GET", f"{KEYS}legal-hold", response=key("7", "legal-hold", disabled=True))

    result = run(run_module, **DESIRED, lock_key="legal-hold")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False


def test_check_mode_sends_no_write(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})

    result = run(run_module, check_mode=True, **DESIRED)

    assert result["changed"] is True
    assert writes(fake) == []


def test_diff_returns_before_and_after(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy())

    result = run(run_module, check_mode=True, diff=True, policy_name="projects-hourly", expiration_time_to_live="never")

    assert result["diff"] == {"before": OPTIONS, "after": {**OPTIONS, "expiration_time_to_live": ""}}


@pytest.mark.parametrize("missing", ["path", "schedule"])
def test_create_without_path_or_schedule_fails(fake_api, run_module, missing):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})

    result = run(run_module, **{k: v for k, v in DESIRED.items() if k != missing})

    assert result["failed"] is True
    assert result["msg"] == "snapshot policy 'projects-hourly' does not exist; set path and schedule to create it"


def test_missing_directory_fails_on_create(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})
    fake.expect("GET", attributes_path("/data/projects"), status=404, response=error("fs_no_such_entry_error"))

    result = run(run_module, **DESIRED)

    assert result["failed"] is True
    assert result["msg"] == "/data/projects does not exist; create it first, for example with qumulo.cluster.directory"
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"policy_name": "a/b"}, "policy_name 'a/b' must be 1 to 50 characters without '/'"),
        ({"policy_name": "x" * 51}, f"policy_name '{'x' * 51}' must be 1 to 50 characters without '/'"),
        ({"policy_name": "p", "path": "data"}, "path 'data' must be an absolute path"),
    ],
    ids=["slash", "too_long", "relative_path"],
)
def test_bad_options_fail_before_any_request(fake_api, run_module, args, message):
    fake = fake_api()

    result = run(run_module, **args)

    assert result["failed"] is True
    assert result["msg"].startswith(message), result["msg"]
    assert fake.log == []


def test_policy_name_of_50_characters_is_looked_up(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})

    result = run(run_module, policy_name="x" * 50, state="absent")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False


# QUIRK-008: before 7.11.2 the server accepts If-Match on a policy DELETE and ignores it, so none is sent.
def test_policy_delete_never_sends_if_match(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("DELETE", f"{POLICIES}1", if_match=NO_HEADER)

    result = run(run_module, policy_name="projects-hourly", state="absent")

    assert result["changed"] is True
    assert result["snapshot_policy"] == {}


def test_state_absent_on_missing_is_unchanged(fake_api, run_module):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": [policy(name="other")]})

    result = run(run_module, policy_name="projects-hourly", state="absent")

    assert result["changed"] is False
    assert writes(fake) == []


def test_the_read_back_ignores_another_writers_change_to_an_expiration_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', response=by_id(policy(enabled=False)))
    expect_found(fake, policy(enabled=False, ttl="14days"))

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["snapshot_policy"]["expiration_time_to_live"] == "14days"


def test_the_read_back_ignores_another_writers_change_to_a_schedule_field_the_task_leaves_unset(fake_api, run_module):
    """The task's schedule matches the read, so it is not sent; the read-back is held only to the fields the task gives."""
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', response=by_id(policy(enabled=False)))
    expect_found(fake, policy(enabled=False, schedule={**HOURLY, "timezone": "America/Denver"}))

    result = run(run_module, policy_name="projects-hourly", enabled=False, schedule={"frequency": "SCHEDULE_HOURLY_OR_LESS", "fire_every": 1})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["snapshot_policy"]["schedule"]["timezone"] == "America/Denver"


def test_a_lost_write_is_reconciled_when_another_writer_changed_an_expiration_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', raises=LOST)
    expect_found(fake, policy(enabled=False, ttl="14days"))

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["snapshot_policy"]["expiration_time_to_live"] == "14days"


def test_a_lost_write_that_did_not_apply_fails_as_maybe_applied_on_enabled_alone(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', raises=LOST)
    expect_found(fake, policy(ttl="14days"))

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert result["failed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"].endswith("did not converge on enabled")


def test_the_read_back_ignores_another_writers_lock_key_when_the_task_leaves_it_unset(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', response=by_id(policy(enabled=False)))
    expect_found(fake, {**policy(enabled=False), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["snapshot_policy"]["lock_key"] == "legal-hold"


def test_the_read_back_holds_an_expiration_the_task_sets_though_this_run_did_not_write_it(fake_api, run_module):
    """The task's expiration matches the read, so only enabled is sent; another writer's change to the expiration still fails the task."""
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', response=by_id(policy(enabled=False)))
    expect_found(fake, policy(enabled=False, ttl="14days"))

    result = run(run_module, policy_name="projects-hourly", enabled=False, expiration_time_to_live="7days")

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("did not converge on expiration_time_to_live")


def test_the_read_back_holds_a_schedule_field_the_task_sets_though_this_run_did_not_write_it(fake_api, run_module):
    """The task's schedule matches the read, so only enabled is sent; another writer's change to fire_every still fails the task."""
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', response=by_id(policy(enabled=False)))
    expect_found(fake, policy(enabled=False, schedule={**HOURLY, "fire_every": 2}))

    result = run(run_module, policy_name="projects-hourly", enabled=False, schedule={"frequency": "SCHEDULE_HOURLY_OR_LESS", "fire_every": 1})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("did not converge on schedule")


# A 412 on the PATCH reads the policy again and builds the write on that read (#489).
PRECONDITION_FAILED = error("http_precondition_failed_error")
POLICY_GONE = error("snapshot_policy_not_found_error", "no such policy")


def test_a_412_reads_again_and_keeps_another_writers_change_to_an_option_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy(ttl="14days")), etag='"p2"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p2"', response=by_id(policy(enabled=False, ttl="14days")))
    expect_found(fake, policy(enabled=False, ttl="14days"))

    result = run(run_module, diff=True, policy_name="projects-hourly", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["snapshot_policy"]["expiration_time_to_live"] == "14days"
    assert result["diff"]["before"]["expiration_time_to_live"] == "14days"
    assert result["diff"]["before"]["path"] == "/data/projects"  # the policy's GET has no path; the status entry's stands


# QUIRK-006: a schedule the cluster receives restarts its timing, so a retry never resends one another client already set.
def test_a_412_whose_reread_holds_the_schedule_sends_only_what_still_differs(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    body = {"enabled": False, "schedule": {"creation_schedule": DAILY}}
    fake.expect("PATCH", f"{POLICIES}1", body=body, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy(schedule=DAILY)), etag='"p2"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p2"', response=by_id(policy(schedule=DAILY, enabled=False)))
    expect_found(fake, policy(schedule=DAILY, enabled=False))

    result = run(run_module, **{**DESIRED, "schedule": DAILY}, enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_412_whose_reread_already_holds_the_change_writes_nothing_more(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy(enabled=False)), etag='"p2"')
    expect_found(fake, policy(enabled=False))

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert len(writes(fake)) == 1


def test_a_412_on_every_attempt_fails_with_the_412_and_no_change(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    for etag in ('"p2"', '"p3"'):
        fake.expect("GET", f"{POLICIES}1", response=by_id(policy()), etag=etag)
        fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match=etag, status=412, response=PRECONDITION_FAILED)

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert result["failed"] is True
    assert (result["status"], result["error_class"]) == (412, "http_precondition_failed_error")
    assert not result.get("changed")
    assert len(writes(fake)) == 3


def test_a_412_whose_reread_finds_the_policy_deleted_fails_as_deleted(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", status=404, response=POLICY_GONE)

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' was deleted by another client after this task read it, so the task's write to it was "
        "not applied; re-run the task (HTTP 404 snapshot_policy_not_found_error: no such policy)"
    )
    assert not result.get("changed")


def test_a_412_whose_reread_shows_the_policy_renamed_writes_nothing(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy(name="projects-daily")), etag='"p2"')

    result = run(run_module, policy_name="projects-hourly", enabled=False)

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' was renamed to 'projects-daily' by another client after this task read it, so the task's "
        "write to it was not applied; re-run the task"
    )
    assert len(writes(fake)) == 1


def test_a_412_whose_reread_no_longer_holds_a_disabled_key_refuses_to_set_it(fake_api, run_module):
    """A disabled key may stay on a policy that holds it, and the cluster sets no disabled key on one that does not."""
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"}, etag='"p1"')
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold", disabled=True))
    fake.expect("GET", f"{KEYS}legal-hold", response=key("7", "legal-hold", disabled=True))
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy()), etag='"p2"')

    result = run(run_module, **DESIRED, lock_key="legal-hold", enabled=False)

    assert result["failed"] is True
    assert "the key legal-hold is disabled, and the cluster sets no disabled key on a policy" in result["msg"]
    assert len(writes(fake)) == 1


def test_a_412_whose_reread_holds_another_key_reads_that_key_s_name(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"}, etag='"p1"')
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id({**policy(), "lock_key_ref": "8"}), etag='"p2"')
    fake.expect("GET", f"{KEYS}8", response=key("8", "archive"))
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p2"', response=by_id({**policy(enabled=False), "lock_key_ref": "8"}))
    expect_found(fake, {**policy(enabled=False), "lock_key_ref": "8"})
    fake.expect("GET", f"{KEYS}8", response=key("8", "archive"))

    result = run(run_module, diff=True, **DESIRED, enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["snapshot_policy"]["lock_key"] == "archive"
    assert result["diff"]["before"]["lock_key"] == "archive"


def test_a_412_whose_reread_lost_the_declared_key_puts_it_back(fake_api, run_module):
    """Another client took the key off in the window: the retry sends the task's key, by its id."""
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"}, etag='"p1"')
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("GET", f"{KEYS}legal-hold", response=key("7", "legal-hold"))
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy()), etag='"p2"')
    fake.expect(
        "PATCH", f"{POLICIES}1", body={"enabled": False, "lock_key_ref": "7"}, if_match='"p2"', response=by_id({**policy(enabled=False), "lock_key_ref": "7"})
    )
    expect_found(fake, {**policy(enabled=False), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))

    result = run(run_module, diff=True, **DESIRED, lock_key="legal-hold", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert (result["diff"]["before"]["lock_key"], result["diff"]["after"]["lock_key"]) == (None, "legal-hold")


def test_a_key_taken_off_between_the_list_and_the_read_reads_as_none(fake_api, run_module):
    """The policy's GET is the later read: its null lock_key_ref wins over the status list's lock_key."""
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": [status_entry({**policy(), "lock_key_ref": "7"})]})
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy()), etag='"p1"')

    result = run(run_module, **DESIRED)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["snapshot_policy"]["lock_key"] is None


def test_a_412_retry_that_sends_the_schedule_sends_the_tasks_own_fields(fake_api, run_module):
    """The first read held a timezone the task leaves out; another client changed it, and the retry must not put it back.
    The retry fills the timezone from the re-read, since the cluster refuses a schedule without one (#614)."""
    task_schedule = {key: value for key, value in DAILY.items() if key != "timezone"}
    fake = fake_api()
    expect_found(fake, policy(schedule={**DAILY, "timezone": "America/Los_Angeles"}), etag='"p1"')
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy(schedule={**DAILY, "hour": 5})), etag='"p2"')
    body = {"enabled": False, "schedule": {"creation_schedule": {**task_schedule, "timezone": "UTC"}}}
    fake.expect("PATCH", f"{POLICIES}1", body=body, if_match='"p2"', response=by_id(policy(schedule=DAILY, enabled=False)))
    expect_found(fake, policy(schedule=DAILY, enabled=False))

    result = run(run_module, **{**DESIRED, "schedule": task_schedule}, enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_412_whose_reread_has_no_lock_key_ref_reads_no_key_from_the_first_read(fake_api, run_module):
    """A re-read without the field holds no key: the first read's status entry, whose lock_key names one, is not laid over it."""
    fake = fake_api()
    expect_found(fake, {**policy(), "lock_key_ref": "7"}, etag='"p1"')
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))
    fake.expect("GET", f"{KEYS}legal-hold", response=key("7", "legal-hold"))
    fake.expect("PATCH", f"{POLICIES}1", body={"enabled": False}, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response={k: v for k, v in by_id(policy()).items() if k != "lock_key_ref"}, etag='"p2"')
    fake.expect(
        "PATCH", f"{POLICIES}1", body={"enabled": False, "lock_key_ref": "7"}, if_match='"p2"', response=by_id({**policy(enabled=False), "lock_key_ref": "7"})
    )
    expect_found(fake, {**policy(enabled=False), "lock_key_ref": "7"})
    fake.expect("GET", f"{KEYS}7", response=key("7", "legal-hold"))

    result = run(run_module, **DESIRED, lock_key="legal-hold", enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


# The cluster requires every field of a schedule's frequency, on a create and on a PATCH, and fills in none: measured on
# Qumulo Core 7.10.0.3 and 7.10.3 (spec 006, R15). An update fills the fields the task leaves out from the read (#614).
LOS_ANGELES = {**DAILY, "timezone": "America/Los_Angeles"}
NO_TIMEZONE = {key: value for key, value in DAILY.items() if key != "timezone"}


def test_an_update_fills_the_timezone_the_task_leaves_out_from_the_read(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(schedule=LOS_ANGELES), etag='"p1"')
    body = {"schedule": {"creation_schedule": {**LOS_ANGELES, "hour": 3}}}
    fake.expect("PATCH", f"{POLICIES}1", body=body, if_match='"p1"', response=by_id(policy(schedule={**LOS_ANGELES, "hour": 3})))
    expect_found(fake, policy(schedule={**LOS_ANGELES, "hour": 3}))

    result = run(run_module, diff=True, policy_name="projects-hourly", schedule={**NO_TIMEZONE, "hour": 3})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["diff"]["before"]["schedule"] == LOS_ANGELES
    assert result["diff"]["after"]["schedule"] == {**LOS_ANGELES, "hour": 3}  # the filled timezone is no change


def test_a_check_run_diff_shows_only_the_tasks_change_to_the_schedule(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(schedule=LOS_ANGELES))

    result = run(run_module, check_mode=True, diff=True, policy_name="projects-hourly", schedule={"frequency": "SCHEDULE_DAILY_OR_WEEKLY", "minute": 45})

    assert result["changed"] is True
    assert result["diff"]["after"]["schedule"] == {**LOS_ANGELES, "minute": 45}
    assert writes(fake) == []


def test_an_update_that_gives_one_field_sends_every_field_the_frequency_needs(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(), etag='"p1"')
    fake.expect(
        "PATCH",
        f"{POLICIES}1",
        body={"schedule": {"creation_schedule": {**HOURLY, "fire_every": 2}}},
        response=by_id(policy(schedule={**HOURLY, "fire_every": 2})),
    )
    expect_found(fake, policy(schedule={**HOURLY, "fire_every": 2}))

    result = run(run_module, policy_name="projects-hourly", schedule={"frequency": "SCHEDULE_HOURLY_OR_LESS", "fire_every": 2})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_change_of_frequency_keeps_the_timezone_and_sends_the_new_frequencys_fields(fake_api, run_module):
    monthly = {"frequency": "SCHEDULE_MONTHLY", "day_of_month": 1, "hour": 2, "minute": 0}
    fake = fake_api()
    expect_found(fake, policy(schedule=LOS_ANGELES), etag='"p1"')
    body = {"schedule": {"creation_schedule": {**monthly, "timezone": "America/Los_Angeles"}}}
    fake.expect("PATCH", f"{POLICIES}1", body=body, response=by_id(policy(schedule={**monthly, "timezone": "America/Los_Angeles"})))
    expect_found(fake, policy(schedule={**monthly, "timezone": "America/Los_Angeles"}))

    result = run(run_module, policy_name="projects-hourly", schedule=monthly)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


@pytest.mark.parametrize("check_mode", [False, True])
def test_a_change_of_frequency_without_a_field_the_policy_cannot_supply_is_refused_before_any_write(fake_api, run_module, check_mode):
    fake = fake_api()
    expect_found(fake, policy())

    result = run(run_module, check_mode=check_mode, policy_name="projects-hourly", schedule={"frequency": "SCHEDULE_MONTHLY", "hour": 2})

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' holds a SCHEDULE_HOURLY_OR_LESS schedule, and the cluster takes a SCHEDULE_MONTHLY "
        "schedule only with day_of_month, minute; set them in schedule"
    )
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True])
def test_a_create_whose_schedule_leaves_out_the_timezone_is_refused_before_any_write(fake_api, run_module, check_mode):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": []})

    result = run(run_module, check_mode=check_mode, **{**DESIRED, "schedule": NO_TIMEZONE})

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' does not exist, and the cluster takes a SCHEDULE_DAILY_OR_WEEKLY schedule only with timezone; set it in schedule"
    )
    assert writes(fake) == []


def test_a_recreate_fills_the_schedule_fields_the_task_leaves_out_from_the_old_policy(fake_api, run_module):
    moved = policy(policy_id=2, path="/data/other/", file_id="200", schedule={**LOS_ANGELES, "hour": 3})
    fake = fake_api()
    expect_found(fake, policy(schedule=LOS_ANGELES))
    fake.expect("DELETE", f"{POLICIES}1", if_match=NO_HEADER)
    fake.expect("GET", attributes_path("/data/other"), response=attributes("/data/other", file_id="200"))
    fake.expect("POST", POLICIES, body=ANY, response=by_id(moved))
    expect_found(fake, moved)

    result = run(run_module, **{**DESIRED, "path": "/data/other", "schedule": {**NO_TIMEZONE, "hour": 3}}, recreate=True)

    assert not result.get("failed"), result.get("msg")
    assert sent(fake, "POST", POLICIES)["schedule"]["creation_schedule"] == {**LOS_ANGELES, "hour": 3}


# The review of PR 635: a renamed policy is refused from its first read, and a schedule the cluster refuses whatever the
# policy holds is refused before any request (spec 006, R15).
@pytest.mark.parametrize("check_mode", [False, True])
def test_a_policy_renamed_between_the_list_and_its_read_is_refused_with_nothing_to_write(fake_api, run_module, check_mode):
    fake = fake_api()
    fake.expect("GET", STATUSES, response={"entries": [status_entry(policy())]})
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy(name="projects-old")), etag='"p1"')

    result = run(run_module, check_mode=check_mode, policy_name="projects-hourly", enabled=False)

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' was renamed to 'projects-old' by another client after this task read it, so the task's "
        "write to it was not applied; re-run the task"
    )
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("schedule", "message"),
    [
        (
            {**DAILY, "on_days": []},
            (
                "snapshot policy 'projects-hourly': schedule's on_days is empty, which the cluster refuses; list at least one day, or "
                "leave on_days out to keep the policy's"
            ),
        ),
        (
            {**DAILY, "day_of_month": 3, "fire_every": 1},
            (
                "snapshot policy 'projects-hourly': schedule gives day_of_month, fire_every, which a SCHEDULE_DAILY_OR_WEEKLY schedule "
                "does not use and the cluster refuses; leave them out"
            ),
        ),
        (
            {"frequency": "SCHEDULE_MONTHLY", "on_days": ["MON"]},
            "snapshot policy 'projects-hourly': schedule gives on_days, which a SCHEDULE_MONTHLY schedule does not use and the cluster refuses; leave it out",
        ),
    ],
    ids=["empty on_days", "two fields of other frequencies", "on_days for monthly"],
)
def test_a_schedule_the_cluster_refuses_whatever_the_policy_holds_is_refused_before_any_request(fake_api, run_module, schedule, message):
    fake_api()

    result = run(run_module, policy_name="projects-hourly", schedule=schedule)

    assert result["failed"] is True
    assert result["msg"] == message


def test_a_schedule_that_matches_the_policy_on_the_tasks_fields_is_no_change_whatever_the_policy_lacks(fake_api, run_module):
    """The task's fields are compared with the policy before any field is taken from it, so a stored schedule without one
    of its frequency's fields is not refused when nothing is to be written."""
    stored = {key: value for key, value in DAILY.items() if key != "timezone"}
    fake = fake_api()
    expect_found(fake, policy(schedule=stored))

    result = run(run_module, policy_name="projects-hourly", schedule={"frequency": "SCHEDULE_DAILY_OR_WEEKLY", "hour": 2})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True])
def test_a_recreate_to_a_frequency_whose_fields_the_old_policy_lacks_is_refused_before_the_delete(fake_api, run_module, check_mode):
    fake = fake_api()
    expect_found(fake, policy())

    monthly = {"frequency": "SCHEDULE_MONTHLY", "hour": 2}
    result = run(run_module, check_mode=check_mode, **{**DESIRED, "path": "/data/other", "schedule": monthly}, recreate=True)

    assert result["failed"] is True
    assert "only with day_of_month, minute; set them in schedule" in result["msg"]
    assert writes(fake) == []


def test_a_412_whose_reread_shows_another_frequency_without_a_field_says_another_client_set_it(fake_api, run_module):
    fake = fake_api()
    expect_found(fake, policy(schedule=LOS_ANGELES), etag='"p1"')
    body = {"schedule": {"creation_schedule": {**LOS_ANGELES, "hour": 3}}}
    fake.expect("PATCH", f"{POLICIES}1", body=body, if_match='"p1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", f"{POLICIES}1", response=by_id(policy()), etag='"p2"')

    result = run(run_module, policy_name="projects-hourly", schedule={"frequency": "SCHEDULE_DAILY_OR_WEEKLY", "hour": 3})

    assert result["failed"] is True
    assert result["msg"] == (
        "snapshot policy 'projects-hourly' holds a SCHEDULE_HOURLY_OR_LESS schedule, which another client set after this task read "
        "it, and the cluster takes a SCHEDULE_DAILY_OR_WEEKLY schedule only with minute; set it in schedule"
    )
    assert len(writes(fake)) == 1
