# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.filesystem_settings, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

from urllib.error import URLError

from ansible_collections.qumulo.cluster.plugins.modules import filesystem_settings
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID, NO_HEADER

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
PERMISSIONS = "/v1/file-system/settings/permissions"
ATIME = "/v1/file-system/settings/atime"
NOTIFY = "/v1/file-system/settings/notify"
PRECONDITION_FAILED = {"error_class": "http_precondition_failed_error", "description": "etag"}
DENIED = {"error_class": "permission_denied_error", "description": "denied"}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))
STORED = {"permissions_mode": "CROSS_PROTOCOL", "atime_enabled": True, "atime_granularity": "DAY", "notify_recursive_mode": "ENABLED"}


def stored(fake, permissions="CROSS_PROTOCOL", atime=None, notify="ENABLED", etags=('"a1"', '"n1"')):
    """The three GETs, in the order the module reads them; the permissions document has no ETag."""
    fake.expect("GET", PERMISSIONS, response={"mode": permissions})
    fake.expect("GET", ATIME, response=atime or {"enabled": True, "granularity": "DAY"}, etag=etags[0])
    fake.expect("GET", NOTIFY, response={"recursive_mode": notify}, etag=etags[1])


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method in ("PUT", "PATCH")]


def run(run_module, check_mode=False, diff=False, **args):
    return run_module(filesystem_settings, {**CONNECTION, **args}, check_mode=check_mode, diff=diff)


def test_matching_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    stored(fake)

    result = run(run_module, permissions_mode="CROSS_PROTOCOL", atime_enabled=True, atime_granularity="DAY", notify_recursive_mode="ENABLED")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["filesystem_settings"] == STORED
    assert writes(fake) == []


def test_unset_options_keep_the_clusters_values(fake_api, run_module):
    fake = fake_api()
    stored(fake)

    result = run(run_module)

    assert result["changed"] is False
    assert result["filesystem_settings"] == STORED


def test_atime_change_patches_only_the_changed_key_with_if_match_from_get(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a1"', response={"enabled": True, "granularity": "HOUR"})
    stored(fake, atime={"enabled": True, "granularity": "HOUR"}, etags=('"a2"', '"n1"'))

    result = run(run_module, atime_enabled=True, atime_granularity="HOUR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["filesystem_settings"]["atime_granularity"] == "HOUR"
    assert writes(fake) == [f"PATCH {ATIME}"]


def test_notify_change_puts_the_whole_document_with_if_match_from_get(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", NOTIFY, body={"recursive_mode": "DISABLED_ERROR"}, if_match='"n1"', response={"recursive_mode": "DISABLED_ERROR"})
    stored(fake, notify="DISABLED_ERROR")

    result = run(run_module, notify_recursive_mode="DISABLED_ERROR")

    assert result["changed"] is True
    assert writes(fake) == [f"PUT {NOTIFY}"]


def test_permissions_change_puts_the_mode_without_if_match(fake_api, run_module):
    """The permissions document has no ETag, so nothing can make its PUT conditional."""
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, if_match=NO_HEADER, response={"mode": "NATIVE"})
    stored(fake, permissions="NATIVE")

    result = run(run_module, permissions_mode="NATIVE")

    assert result["changed"] is True
    assert result["filesystem_settings"]["permissions_mode"] == "NATIVE"


def test_changes_to_two_documents_write_each_once(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, response={"mode": "NATIVE"})
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a1"', response={"enabled": False, "granularity": "DAY"})
    stored(fake, permissions="NATIVE", atime={"enabled": False, "granularity": "DAY"})

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False, notify_recursive_mode="ENABLED")

    assert result["changed"] is True
    assert writes(fake) == [f"PUT {PERMISSIONS}", f"PATCH {ATIME}"]


def test_a_write_refused_after_another_document_was_written_fails_as_a_change_naming_it(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, response={"mode": "NATIVE"})
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a1"', status=403, response=DENIED)

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False)

    assert (result["failed"], result["changed"]) == (True, True)
    assert "maybe_applied" not in result
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert result["msg"].endswith("; this task had already written the permissions settings")


def test_a_write_refused_with_nothing_written_before_it_reports_no_change(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, status=403, response=DENIED)

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False)

    assert result["failed"] is True
    assert not result.get("changed")
    assert "this task had already" not in result["msg"]


def test_a_412_rereads_the_document_and_writes_again(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, if_match='"a1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ATIME, response={"enabled": True, "granularity": "WEEK"}, etag='"a2"')
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a2"', response={"enabled": True, "granularity": "HOUR"})
    stored(fake, atime={"enabled": True, "granularity": "HOUR"})

    result = run(run_module, atime_granularity="HOUR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_412_whose_reread_already_holds_the_change_writes_nothing_more(fake_api, run_module):
    """Another writer set the granularity between the read and the write, so the module changed nothing."""
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, if_match='"a1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ATIME, response={"enabled": True, "granularity": "HOUR"}, etag='"a2"')
    stored(fake, atime={"enabled": True, "granularity": "HOUR"}, etags=('"a2"', '"n1"'))
    stored(fake, atime={"enabled": True, "granularity": "HOUR"}, etags=('"a2"', '"n1"'))

    result = run(run_module, atime_granularity="HOUR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == [f"PATCH {ATIME}"]


def test_check_mode_reports_the_change_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    stored(fake)

    result = run(run_module, check_mode=True, diff=True, notify_recursive_mode="DISABLED_IGNORE")

    assert result["changed"] is True
    assert result["diff"] == {"before": STORED, "after": {**STORED, "notify_recursive_mode": "DISABLED_IGNORE"}}
    assert writes(fake) == []


def test_a_write_that_does_not_read_back_fails_and_reports_the_change(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, response={"mode": "NATIVE"})
    stored(fake)

    result = run(run_module, permissions_mode="NATIVE")

    assert result["failed"] is True
    assert result["changed"] is True
    assert "did not converge on permissions_mode" in result["msg"]


def test_a_412_keeps_another_writers_change_to_an_option_the_task_leaves_unset(fake_api, run_module):
    """The 412 came from another writer turning access times off; the retry sends the granularity alone, as before,
    and the read-back no longer fails on atime_enabled.
    """
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ATIME, response={"enabled": False, "granularity": "DAY"}, etag='"a2"')
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a2"', response={"enabled": False, "granularity": "HOUR"})
    stored(fake, atime={"enabled": False, "granularity": "HOUR"}, etags=('"a3"', '"n1"'))

    result = run(run_module, atime_granularity="HOUR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["filesystem_settings"] == {**STORED, "atime_enabled": False, "atime_granularity": "HOUR"}


def test_the_diff_after_a_412_retry_that_writes_shows_another_writers_change_as_before(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ATIME, response={"enabled": False, "granularity": "DAY"}, etag='"a2"')
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a2"', response={"enabled": False, "granularity": "HOUR"})
    stored(fake, atime={"enabled": False, "granularity": "HOUR"}, etags=('"a3"', '"n1"'))

    result = run(run_module, diff=True, atime_granularity="HOUR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["diff"] == {
        "before": {**STORED, "atime_enabled": False},
        "after": {**STORED, "atime_enabled": False, "atime_granularity": "HOUR"},
    }


def test_a_412_rewrites_an_option_the_task_sets_that_another_writer_changed(fake_api, run_module):
    """atime_enabled matched at the first read, so the first PATCH left it out; the re-read shows it changed, so the retry sends it."""
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, body={"granularity": "HOUR"}, if_match='"a1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ATIME, response={"enabled": False, "granularity": "DAY"}, etag='"a2"')
    fake.expect("PATCH", ATIME, body={"enabled": True, "granularity": "HOUR"}, if_match='"a2"', response={"enabled": True, "granularity": "HOUR"})
    stored(fake, atime={"enabled": True, "granularity": "HOUR"}, etags=('"a3"', '"n1"'))

    result = run(run_module, atime_enabled=True, atime_granularity="HOUR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["filesystem_settings"] == {**STORED, "atime_granularity": "HOUR"}


def test_the_read_back_ignores_another_writers_change_to_an_option_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, response={"mode": "NATIVE"})
    stored(fake, permissions="NATIVE", notify="DISABLED_ERROR", etags=('"a1"', '"n2"'))

    result = run(run_module, permissions_mode="NATIVE")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["filesystem_settings"] == {**STORED, "permissions_mode": "NATIVE", "notify_recursive_mode": "DISABLED_ERROR"}


def test_a_lost_write_is_reconciled_when_another_writer_changed_an_option_the_task_leaves_unset(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", NOTIFY, body={"recursive_mode": "DISABLED_ERROR"}, if_match='"n1"', raises=LOST)
    stored(fake, atime={"enabled": False, "granularity": "DAY"}, notify="DISABLED_ERROR", etags=('"a2"', '"n2"'))

    result = run(run_module, notify_recursive_mode="DISABLED_ERROR")

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["filesystem_settings"] == {**STORED, "atime_enabled": False, "notify_recursive_mode": "DISABLED_ERROR"}


def test_a_lost_write_that_did_not_apply_still_fails_as_maybe_applied(fake_api, run_module):
    """The option the task sets reads back at its old value; the option another writer changed is not named."""
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", NOTIFY, body={"recursive_mode": "DISABLED_ERROR"}, if_match='"n1"', raises=LOST)
    stored(fake, atime={"enabled": False, "granularity": "DAY"}, etags=('"a2"', '"n1"'))

    result = run(run_module, notify_recursive_mode="DISABLED_ERROR")

    assert result["failed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"].endswith("did not converge on notify_recursive_mode")


def test_a_lost_write_before_another_document_that_did_not_take_names_the_write_never_sent(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, raises=LOST)
    fake.expect("GET", PERMISSIONS, response={"mode": "CROSS_PROTOCOL"})  # the lost write's own document (#637)
    stored(fake)

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(
        "did not converge on atime_enabled, permissions_mode; not sent after the lost write: write the atime settings; run the task again"
    )
    assert writes(fake) == [f"PUT {PERMISSIONS}"]


# A lost write the read of its own document shows took is settled, so the documents not yet written are written (#637).


def test_a_lost_write_its_document_shows_carries_on_with_the_documents_not_yet_written(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, raises=LOST)
    fake.expect("GET", PERMISSIONS, response={"mode": "NATIVE"})
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a1"', response={"enabled": False, "granularity": "DAY"})
    stored(fake, permissions="NATIVE", atime={"enabled": False, "granularity": "DAY"}, etags=('"a2"', '"n1"'))

    result = run(run_module, diff=True, permissions_mode="NATIVE", atime_enabled=False)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "maybe_applied" not in result
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["filesystem_settings"] == {**STORED, "permissions_mode": "NATIVE", "atime_enabled": False}
    assert result["diff"]["before"] == STORED  # the read the lost write was built on, not the read after it
    assert writes(fake) == [f"PUT {PERMISSIONS}", f"PATCH {ATIME}"]


def test_a_lost_retry_after_a_412_its_document_shows_reports_the_reread_it_was_built_on_as_before(fake_api, run_module):
    """Another writer set the granularity to HOUR before the first PATCH, so the diff's before shows HOUR, with
    atime_enabled as that re-read held it."""
    fake = fake_api()
    stored(fake)
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", ATIME, response={"enabled": True, "granularity": "HOUR"}, etag='"a2"')
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a2"', raises=LOST)
    fake.expect("GET", ATIME, response={"enabled": False, "granularity": "HOUR"}, etag='"a3"')
    fake.expect("PUT", NOTIFY, body={"recursive_mode": "DISABLED_ERROR"}, if_match='"n1"', response={"recursive_mode": "DISABLED_ERROR"})
    stored(fake, atime={"enabled": False, "granularity": "HOUR"}, notify="DISABLED_ERROR", etags=('"a3"', '"n2"'))

    result = run(run_module, diff=True, atime_enabled=False, notify_recursive_mode="DISABLED_ERROR")

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, ["write reconciled after a lost connection"])
    assert result["diff"]["before"] == {**STORED, "atime_granularity": "HOUR"}
    assert writes(fake) == [f"PATCH {ATIME}", f"PATCH {ATIME}", f"PUT {NOTIFY}"]


def test_a_second_lost_write_its_document_shows_carries_on_again(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, raises=LOST)
    fake.expect("GET", PERMISSIONS, response={"mode": "NATIVE"})
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a1"', raises=LOST)
    fake.expect("GET", ATIME, response={"enabled": False, "granularity": "DAY"}, etag='"a2"')
    fake.expect("PUT", NOTIFY, body={"recursive_mode": "DISABLED_ERROR"}, if_match='"n1"', response={"recursive_mode": "DISABLED_ERROR"})
    stored(fake, permissions="NATIVE", atime={"enabled": False, "granularity": "DAY"}, notify="DISABLED_ERROR", etags=('"a2"', '"n2"'))

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False, notify_recursive_mode="DISABLED_ERROR")

    assert not result.get("failed"), result.get("msg")
    assert (result["changed"], result["notes"]) == (True, ["write reconciled after a lost connection"])


def test_a_lost_write_whose_read_fails_names_the_write_never_sent(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, raises=LOST)
    fake.expect("GET", PERMISSIONS, status=403, response=DENIED)

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert "; reading back failed: " in result["msg"]
    assert result["msg"].endswith("; not sent after the lost write: write the atime settings; run the task again")
    assert writes(fake) == [f"PUT {PERMISSIONS}"]


def test_a_lost_last_write_names_no_write_never_sent(fake_api, run_module):
    fake = fake_api()
    stored(fake)
    fake.expect("PUT", PERMISSIONS, body={"mode": "NATIVE"}, response={"mode": "NATIVE"})
    fake.expect("PATCH", ATIME, body={"enabled": False}, if_match='"a1"', raises=LOST)
    stored(fake, permissions="NATIVE")

    result = run(run_module, permissions_mode="NATIVE", atime_enabled=False)

    assert (result["failed"], result["maybe_applied"]) == (True, True)
    assert result["msg"].endswith("did not converge on atime_enabled")
