# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.object_portal_refresh, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.11.1 returns;
a refresh answers 200 with no body."""

from __future__ import annotations

from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import object_portal_refresh
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))

BRIDGES = "/v1/object-portal/bridges/"
REFRESH = "/v1/object-portal/refresh"
UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e01"
PATH = "/data/instruments"
STORED_URI = "https://ansible-demo.s3.us-east-1.amazonaws.com/"
AZURE_URI = "https://acct.blob.core.windows.net/bridge"
QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo"
NOT_FOUND = {
    "error_class": "object_bridges_api_not_found_error",
    "description": f"No bridge serves {STORED_URI}; give the bucket URI exactly as the bridge's configuration shows it",
}
UNAVAILABLE = {"error_class": "http_service_unavailable_error", "description": "The bucket failed the request"}

# The task of user story 4: a pipeline step has just rewritten one result in the bucket.
TASK = {**CONNECTION, "mount_path": PATH, "key": "results/run-17.csv"}


def entry(**fields):
    """A bridge as GET /v1/object-portal/bridges/ lists it; Qumulo Core leaves out an unset field."""
    found = {
        "filesystem_uuid": UUID,
        "mount_path": PATH,
        "bucket_uri": STORED_URI,
        "key_prefix": "results/",
        "delimiter": "/",
        "protocol_access": "READ_ONLY",
        "metadata_import": "OFF",
        **fields,
    }
    return {key: value for key, value in found.items() if value is not None}


def listed(fake, *bridges):
    fake.expect("GET", BRIDGES, response={"entries": list(bridges)})


def refresh_body(**fields):
    return {"bucket_uri": STORED_URI, "key": "results/run-17.csv", "mode": "MERGE", **fields}


def refreshed(fake, body=None, **answer):
    """The refresh, answered 200 with no body unless answer says otherwise."""
    fake.expect("POST", REFRESH, body=body or refresh_body(), **({"response": b""} | answer))


def sent(fake):
    """The requests the module made, apart from the version, node state and login reads every module makes."""
    return [f"{e.method} {e.path}" for e in fake.log if not e.background]


def writes(fake):
    return [e for e in fake.log if e.method != "GET" and not e.background]


def failed_with(result, message):
    assert result.get("failed") is True, result
    assert result["msg"] == message
    return result


PLAN = {"mount_path": PATH, "bucket_uri": STORED_URI, "key": "results/run-17.csv", "mode": "MERGE"}


# The support floor (FR-001)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_below_7_11_0_the_refresh_is_refused_before_any_request_but_the_version_read(fake_api, run_module, check_mode):
    fake = fake_api(version="7.10.3")

    result = run_module(object_portal_refresh, TASK, check_mode=check_mode)

    failed_with(result, "managing bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert sent(fake) == []


def test_on_7_11_0_the_refresh_is_sent(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    listed(fake, entry())
    refreshed(fake)

    result = run_module(object_portal_refresh, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert sent(fake) == [f"GET {BRIDGES}", f"POST {REFRESH}"]


# The plan's refusals, in check mode too (FR-061)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_no_bridge_at_the_path_is_refused_after_the_list_alone(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(mount_path="/data/other", filesystem_uuid="2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e02"))

    result = run_module(object_portal_refresh, TASK, check_mode=check_mode)

    failed_with(result, "no bridge is at /data/instruments")
    assert sent(fake) == [f"GET {BRIDGES}"]


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_path_inside_a_bridge_is_not_a_bridge(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_refresh, {**TASK, "mount_path": f"{PATH}/results"}, check_mode=check_mode)

    failed_with(result, "no bridge is at /data/instruments/results")
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("mount_path", "message"),
    [
        ("data/instruments", "mount_path 'data/instruments' must be an absolute path, such as /data/projects"),
        ("/data/../instruments", "mount_path '/data/../instruments' has an empty, '.' or '..' component"),
        ("/data//instruments", "mount_path '/data//instruments' has an empty, '.' or '..' component"),
    ],
    ids=["relative", "dot dot", "empty component"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_mount_path_that_is_not_canonical_is_refused_before_any_request(fake_api, run_module, mount_path, message, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(object_portal_refresh, {**TASK, "mount_path": mount_path}, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_an_empty_key_is_refused_before_any_request_but_the_version_read(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(object_portal_refresh, {**TASK, "key": ""}, check_mode=check_mode)

    failed_with(result, "key must not be empty; give the object's full name in the bucket, its key prefix included")
    assert sent(fake) == []


@pytest.mark.parametrize("key", ["other/x.csv", "result/run-17.csv", "Results/run-17.csv"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_key_outside_the_bridge_s_prefix_is_refused(fake_api, run_module, key, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_refresh, {**TASK, "key": key}, check_mode=check_mode)

    failed_with(result, f"key '{key}' lies outside the bridge's key prefix 'results/'")
    assert sent(fake) == [f"GET {BRIDGES}"]


@pytest.mark.parametrize("key", ["results/2024/", "results/2024/run-1.csv"])
def test_a_key_under_the_prefix_a_directory_s_marker_key_included_is_sent(fake_api, run_module, key):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, refresh_body(key=key))

    result = run_module(object_portal_refresh, {**TASK, "key": key})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


ROOT = "key '{key}' is the bridge's key prefix, which names the bridge's own directory; a refresh of it changes nothing"
EMPTY_NAME = "key '{key}' has an empty name where the bridge's key prefix ends, so it names no file or directory on the bridge; a refresh of it changes nothing"
# A bridge over the whole bucket has no key prefix, so its message speaks of the delimiter alone.
LEADING_DELIMITER = (
    "key '{key}' begins with the delimiter '{delimiter}', so its first name is empty and it names no file or directory on the bridge; "
    "a refresh of it changes nothing"
)


# Qumulo Core strips the bridge's key prefix from the key and drops, with a 200, a key whose rest is empty, which names
# the bridge's own directory, or begins with the delimiter, which gives an empty name.
@pytest.mark.parametrize(
    ("prefix", "delimiter", "key", "message"),
    [
        ("results/", "/", "results/", ROOT),
        ("results/", "/", "results//run-17.csv", EMPTY_NAME),
        ("results|", "|", "results|", ROOT),
        ("results|", "|", "results||x", EMPTY_NAME),
        (None, "/", "/run-17.csv", LEADING_DELIMITER),
        (None, "/", "/", LEADING_DELIMITER),
        (None, "|", "|x", LEADING_DELIMITER),
    ],
    ids=[
        "the prefix",
        "an empty name after the prefix",
        "another delimiter's prefix",
        "another delimiter's empty name",
        "whole bucket, a leading delimiter",
        "whole bucket, the delimiter alone",
        "whole bucket, another delimiter",
    ],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_key_qumulo_core_would_drop_as_the_bridge_s_own_directory_or_an_empty_name_is_refused(
    fake_api, run_module, prefix, delimiter, key, message, check_mode
):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(key_prefix=prefix, delimiter=delimiter))

    result = run_module(object_portal_refresh, {**TASK, "key": key}, check_mode=check_mode)

    failed_with(result, message.format(key=key, delimiter=delimiter))
    assert sent(fake) == [f"GET {BRIDGES}"]


def test_a_key_that_only_starts_like_the_prefix_s_name_is_outside_it(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_refresh, {**TASK, "key": "results"})

    failed_with(result, "key 'results' lies outside the bridge's key prefix 'results/'")


def test_any_key_of_a_bridge_over_the_whole_bucket_is_sent(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(key_prefix=None))
    refreshed(fake, refresh_body(key="anywhere/x.csv"))

    result = run_module(object_portal_refresh, {**TASK, "key": "anywhere/x.csv"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


# The key prefix a Frozen bridge lists, and a key that begins with the delimiter, are refused on any other bridge.
@pytest.mark.parametrize("key", ["projects/2024/a.dat", "zzz/", "/x"], ids=["outside its key prefix", "its key prefix", "a leading delimiter"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_frozen_bridge_at_the_path_is_passed_to_qumulo_core_whatever_key_prefix_it_lists(fake_api, run_module, key, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(protocol_access="FROZEN", key_prefix="zzz/", notification_queue_url=QUEUE))
    if not check_mode:
        refreshed(fake, refresh_body(key=key))

    result = run_module(object_portal_refresh, {**TASK, "key": key}, check_mode=check_mode)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["plan"]["key"] == key
    assert len(writes(fake)) == (0 if check_mode else 1)


# What is sent, and what is reported (FR-062, FR-065)


def test_the_refresh_sends_the_bucket_uri_as_the_bridge_stores_it_and_reports_the_plan(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake)

    result = run_module(object_portal_refresh, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["plan"] == PLAN
    assert result["diff"] == {"before": {}, "after": PLAN}
    assert "notes" not in result
    assert sent(fake) == [f"GET {BRIDGES}", f"POST {REFRESH}"]


def test_an_azure_bridge_s_stored_spelling_is_sent(fake_api, run_module):
    stored = "https://Acct.blob.core.windows.net/bridge"
    fake = fake_api(version="7.11.1")
    listed(fake, entry(bucket_uri=stored, key_prefix=None, key_vault_hostname="bridge-vault.vault.azure.net"))
    refreshed(fake, refresh_body(bucket_uri=stored, key="it-refresh/a.txt"))

    result = run_module(object_portal_refresh, {**TASK, "key": "it-refresh/a.txt"})

    assert not result.get("failed"), result.get("msg")
    assert result["plan"]["bucket_uri"] == stored


def test_a_mount_path_with_a_trailing_slash_finds_the_bridge(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake)

    result = run_module(object_portal_refresh, {**TASK, "mount_path": f"{PATH}/"})

    assert not result.get("failed"), result.get("msg")
    assert result["plan"]["mount_path"] == PATH


def test_overwrite_is_sent_as_its_mode(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, refresh_body(mode="OVERWRITE"))

    result = run_module(object_portal_refresh, {**TASK, "mode": "OVERWRITE"})

    assert not result.get("failed"), result.get("msg")
    assert result["plan"]["mode"] == "OVERWRITE"


def test_every_run_reports_a_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    for _run in range(2):
        listed(fake, entry())
        refreshed(fake)

    first = run_module(object_portal_refresh, TASK)
    second = run_module(object_portal_refresh, TASK)

    assert first["changed"] is True
    assert second["changed"] is True
    assert len(writes(fake)) == 2


def test_check_mode_reports_the_refresh_and_sends_nothing(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_refresh, TASK, check_mode=True, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["plan"] == PLAN
    assert result["diff"] == {"before": {}, "after": PLAN}
    assert writes(fake) == []


def test_a_response_body_never_reaches_the_result(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(secret_access_key="hidden"))
    refreshed(fake, response={"bucket_uri": STORED_URI, "secret_access_key": "hidden"})

    result = run_module(object_portal_refresh, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert "hidden" not in repr(result)


@pytest.mark.parametrize("request_timeout", [60, 600])
def test_the_refresh_alone_carries_the_long_request_timeout(fake_api, run_module, request_timeout):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake)

    result = run_module(object_portal_refresh, {**TASK, "request_timeout": request_timeout})

    assert not result.get("failed"), result.get("msg")
    assert [(e.method, e.timeout) for e in writes(fake)] == [("POST", max(request_timeout, 300))]
    assert {e.timeout for e in fake.log if e.method == "GET"} == {None}


# Qumulo Core's refusals and a lost answer (FR-063)


def test_a_503_fails_at_once_with_qumulo_core_s_message_and_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, status=503, response=UNAVAILABLE)

    result = run_module(object_portal_refresh, TASK)

    assert result["failed"] is True
    assert "HTTP 503 http_service_unavailable_error: The bucket failed the request" in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_a_404_fails_with_qumulo_core_s_message_and_is_not_sent_again(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, status=404, response=NOT_FOUND)

    result = run_module(object_portal_refresh, TASK)

    assert result["failed"] is True
    assert NOT_FOUND["description"] in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_a_lost_merge_is_sent_once_more_and_noted(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, raises=LOST)
    refreshed(fake)

    result = run_module(object_portal_refresh, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["the refresh's answer was lost, so the MERGE refresh was sent once more"]
    assert [e.body for e in writes(fake)] == [refresh_body(), refresh_body()]


def test_a_merge_from_a_gateway_that_may_have_forwarded_it_is_sent_once_more(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, status=502, response=b"Bad Gateway")
    refreshed(fake)

    result = run_module(object_portal_refresh, TASK)

    assert not result.get("failed"), result.get("msg")
    assert len(writes(fake)) == 2


def test_a_merge_lost_twice_fails_as_maybe_applied_and_is_not_sent_a_third_time(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, raises=LOST)
    refreshed(fake, raises=LOST)

    result = run_module(object_portal_refresh, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert result["msg"] == (
        "POST /v1/object-portal/refresh: the connection was lost after the request was sent; the change may or may not have been "
        "applied; this was the MERGE refresh's second send, after the first answer was lost too; running the task again is safe"
    )
    assert len(writes(fake)) == 2


def test_a_resent_merge_that_qumulo_core_refuses_fails_as_maybe_applied(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, raises=LOST)
    refreshed(fake, status=503, response=UNAVAILABLE)

    result = run_module(object_portal_refresh, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "HTTP 503 http_service_unavailable_error: The bucket failed the request" in result["msg"]
    assert result["msg"].endswith(
        "; this was the MERGE refresh's second send, after the first answer was lost, so it may have been applied; running the task again is safe"
    )
    assert result["msg"].count("applied") == 1
    assert len(writes(fake)) == 2


def test_a_resent_merge_that_gets_no_answer_fails_as_maybe_applied_and_unanswered(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, raises=LOST)
    refreshed(fake, raises=URLError(ConnectionRefusedError(111, "Connection refused")))

    result = run_module(object_portal_refresh, {**TASK, "retry_timeout": 0})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert result["cluster_unanswered"] is True
    assert result["msg"].endswith(
        "; this was the MERGE refresh's second send, after the first answer was lost, so it may have been applied; running the task again is safe"
    )
    assert len(writes(fake)) == 2


@pytest.mark.parametrize("answer", [{"raises": LOST}, {"status": 504, "response": b"Gateway Timeout"}], ids=["lost", "gateway"])
def test_a_lost_overwrite_fails_as_maybe_applied_and_is_never_sent_again(fake_api, run_module, answer):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    refreshed(fake, refresh_body(mode="OVERWRITE"), **answer)

    result = run_module(object_portal_refresh, {**TASK, "mode": "OVERWRITE"})

    failed_with(result, "the OVERWRITE refresh may have been applied; running it again discards any attribute edit made since")
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert len(writes(fake)) == 1
