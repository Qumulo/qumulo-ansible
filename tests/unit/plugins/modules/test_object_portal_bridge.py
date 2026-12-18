# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.object_portal_bridge, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.11.1 returns."""

from __future__ import annotations

import json
from urllib.error import URLError
from urllib.parse import urlsplit

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils import client
from ansible_collections.qumulo.cluster.plugins.modules import object_portal_bridge
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_local_data import attributes, attributes_path

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))

BRIDGES = "/v1/object-portal/bridges/"
AVAILABILITY = "/v1/object-portal/bridge-availability"
PROTECTION = "/v1/cluster/protection/status"
UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e01"
OTHER_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e02"
PATH = "/data/instruments"
STORED_URI = "https://ansible-demo.s3.us-east-1.amazonaws.com/"
QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo"
AZURE_URI = "https://acct.blob.core.windows.net/bridge"
VAULT = "bridge-vault.vault.azure.net"
NO_SUCH_ENTRY = {"error_class": "fs_no_such_entry_error", "description": "No such entry"}
NOT_FOUND = {"error_class": "object_bridges_api_not_found_error", "description": f"No bridge has filesystem UUID {UUID}"}
PROVISIONING = {
    "error_class": "object_bridges_api_provisioning_in_progress_error",
    "description": "The cluster is still preparing storage for bridges; retry the request shortly",
}
FIXED = (
    "a bridge's configuration is fixed when it is created, and this module never deletes and recreates one: delete it "
    "with state=absent (allow_data_loss=true for a READ_WRITE_EXPORT bridge) and create it again"
)

# The task of user story 1: the instruments bucket's results, read-only, without their metadata.
TASK = {
    **CONNECTION,
    "mount_path": PATH,
    "bucket_uri": "https://ansible-demo.s3.us-east-1.amazonaws.com",
    "key_prefix": "results/",
    "protocol_access": "READ_ONLY",
    "metadata_import": "OFF",
}
AZURE_TASK = {
    **CONNECTION,
    "mount_path": "/data/azure",
    "bucket_uri": AZURE_URI,
    "key_vault_hostname": VAULT,
    "protocol_access": "READ_ONLY",
    "metadata_import": "AUTO",
}


def entry(**fields):
    """A bridge as GET /v1/object-portal/bridges/ lists it and POST answers it; Qumulo Core leaves out an unset field."""
    found = {
        "filesystem_uuid": UUID,
        "mount_path": PATH,
        "bucket_uri": STORED_URI,
        "key_prefix": "results/",
        "delimiter": "/",
        "protocol_access": "READ_ONLY",
        "metadata_import": "OFF",
        "allow_archived_metadata_changes": False,
        **fields,
    }
    return {key: value for key, value in found.items() if value is not None}


def azure_entry(**fields):
    return entry(mount_path="/data/azure", bucket_uri=AZURE_URI, key_prefix=None, key_vault_hostname=VAULT, metadata_import="AUTO", **fields)


def option_shape(found):
    return {
        "mount_path": found["mount_path"],
        "bucket_uri": found["bucket_uri"],
        "key_prefix": found.get("key_prefix"),
        "delimiter": found["delimiter"],
        "protocol_access": found["protocol_access"],
        "metadata_import": found["metadata_import"],
        "key_vault_hostname": found.get("key_vault_hostname"),
        "notification_queue_url": found.get("notification_queue_url"),
        "filesystem_uuid": found["filesystem_uuid"],
    }


def listed(fake, *bridges):
    fake.expect("GET", BRIDGES, response={"entries": list(bridges)})


def protection(fake, kind="PROTECTION_SYSTEM_TYPE_OBJECT_BACKED"):
    fake.expect("GET", PROTECTION, response={"protection_system_type": kind})


def availability(fake, level="READ_WRITE"):
    fake.expect("GET", AVAILABILITY, response={"level": level})


def nothing_at(fake, path):
    fake.expect("GET", attributes_path(path), status=404, response=NO_SUCH_ENTRY)


def directory_at(fake, path):
    fake.expect("GET", attributes_path(path), response=attributes(path))


def before_create(fake, path=PATH, aws=True, version="7.11.1"):
    """The reads on the way to a create: the protection, the availability for an AWS bucket from 7.11.1, nothing at the
    path, and its parent."""
    protection(fake)
    if aws and version != "7.11.0":
        availability(fake)
    nothing_at(fake, path)
    directory_at(fake, path.rsplit("/", 1)[0] or "/")


def settled(fake, created, path=PATH, *others):
    listed(fake, *others, created)
    directory_at(fake, path)


def create_body(**fields):
    body = {
        "bucket_uri": STORED_URI,
        "mount_path": PATH,
        "key_prefix": "results/",
        "delimiter": "/",
        "protocol_access": "READ_ONLY",
        "metadata_import": "OFF",
        **fields,
    }
    return {key: value for key, value in body.items() if value is not None}


def sent(fake):
    """The requests the module made, apart from the version, node state and login reads every module makes."""
    return [f"{e.method} {e.path}" for e in fake.log if not e.background]


def writes(fake):
    return [e for e in fake.log if e.method != "GET" and not e.background]


def request_times(monkeypatch, fake, clock):
    """(method, path, virtual time) of each request the module sends, in order."""
    times = []

    def transport(params):
        sender = fake.transport(params)

        def send(method, url, data, headers, timeout=None):
            times.append((method, urlsplit(url).path, clock.now))
            return sender(method, url, data, headers, timeout=timeout)

        return send

    monkeypatch.setattr(client, "UrlsTransport", transport)
    return times


def failed_with(result, message):
    assert result.get("failed") is True, result
    assert result["msg"] == message
    return result


# The support floor, and the store 7.11.0 would keep but could not start with (FR-001, FR-013, FR-014)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
@pytest.mark.parametrize("state", ["present", "absent"])
def test_below_7_11_0_every_task_is_refused_before_any_request_but_the_version_read(fake_api, run_module, check_mode, state):
    fake = fake_api(version="7.10.3")

    result = run_module(object_portal_bridge, {**TASK, "state": state}, check_mode=check_mode)

    failed_with(result, "managing bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert sent(fake) == []


@pytest.mark.parametrize("uri", ["https://minio.example.com/bucket", "memory://bucket", "file:///srv/objects"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_on_7_11_0_a_store_of_neither_cloud_is_refused_before_any_request(fake_api, run_module, uri, check_mode):
    fake = fake_api(version="7.11.0")

    result = run_module(object_portal_bridge, {**TASK, "bucket_uri": uri}, check_mode=check_mode)

    failed_with(result, "bucket_uri names neither an AWS S3 bucket nor an Azure Blob container; before 7.11.1 this collection sends only those")
    assert sent(fake) == []


@pytest.mark.parametrize("uri", ["https://minio.example.com/bucket", "memory://bucket", "file:///srv/objects"])
def test_from_7_11_1_a_store_of_neither_cloud_is_sent_and_qumulo_core_s_refusal_reaches_the_task(fake_api, run_module, uri):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, aws=False)
    refusal = {"error_class": "object_bridges_api_bad_request_error", "description": "A bridge serves only AWS S3 and Azure Blob"}
    fake.expect("POST", BRIDGES, body=create_body(bucket_uri=uri), status=400, response=refusal)

    result = run_module(object_portal_bridge, {**TASK, "bucket_uri": uri})

    assert result["failed"] is True
    assert "HTTP 400 object_bridges_api_bad_request_error: A bridge serves only AWS S3 and Azure Blob" in result["msg"]
    assert result.get("changed", False) is False


@pytest.mark.parametrize(
    ("version", "declared", "sent_uri"),
    [
        ("7.11.0", "https://ansible-demo.s3.us-east-1.amazonaws.com", STORED_URI),
        ("7.11.1", "https://ansible-demo.s3.us-east-1.amazonaws.com", STORED_URI),
        ("7.11.1", "HTTPS://ANSIBLE-DEMO.S3.US-EAST-1.AMAZONAWS.COM", "HTTPS://ANSIBLE-DEMO.S3.US-EAST-1.AMAZONAWS.COM/"),
    ],
    ids=["7.11.0", "7.11.1", "upper case"],
)
def test_a_virtual_hosted_aws_uri_without_its_slash_is_sent_with_it(fake_api, run_module, version, declared, sent_uri):
    fake = fake_api(version=version)
    listed(fake)
    before_create(fake, version=version)
    fake.expect("POST", BRIDGES, body=create_body(bucket_uri=sent_uri), status=201, response=entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, {**TASK, "bucket_uri": declared})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["bridge"]["bucket_uri"] == STORED_URI


def test_a_bridge_stored_with_the_slash_matches_a_task_without_it_and_nothing_is_written(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    listed(fake, entry())

    result = run_module(object_portal_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["bridge"] == option_shape(entry())
    assert writes(fake) == []


# The checks before a create (FR-002, FR-003)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_cluster_that_is_not_object_backed_cannot_hold_a_bridge(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake, "PROTECTION_SYSTEM_TYPE_EC")

    result = run_module(object_portal_bridge, TASK, check_mode=check_mode)

    failed_with(
        result,
        "qumulo.example.com cannot hold bridges: Qumulo Core holds them only on an object-backed cluster, such as Cloud Native "
        "Qumulo, and its protection system is PROTECTION_SYSTEM_TYPE_EC",
    )
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("level", "task", "message"),
    [
        ("OFF", {}, "the license of qumulo.example.com does not include bridges (bridge availability reads OFF); Qumulo adds them on request"),
        (
            "OFF",
            {"protocol_access": "READ_WRITE_EXPORT", "notification_queue_url": QUEUE},
            "the license of qumulo.example.com does not include bridges (bridge availability reads OFF); Qumulo adds them on request",
        ),
        (
            "READ_ONLY",
            {"protocol_access": "READ_WRITE_EXPORT", "notification_queue_url": QUEUE},
            "the license of qumulo.example.com permits only READ_ONLY bridges",
        ),
    ],
    ids=["READ_ONLY under OFF", "READ_WRITE_EXPORT under OFF", "READ_WRITE_EXPORT under READ_ONLY"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_from_7_11_1_an_aws_create_the_license_does_not_permit_is_refused(fake_api, run_module, level, task, message, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake, level)

    result = run_module(object_portal_bridge, {**TASK, **task}, check_mode=check_mode)

    failed_with(result, message)
    assert writes(fake) == []


def test_a_read_only_create_passes_a_license_that_permits_only_read_only(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake, "READ_ONLY")
    nothing_at(fake, PATH)
    directory_at(fake, "/data")

    result = run_module(object_portal_bridge, TASK, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_an_azure_container_under_off_is_passed_to_qumulo_core_without_the_availability_read(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, path="/data/azure", aws=False)
    refusal = {"error_class": "object_bridges_api_not_available_error", "description": "This cluster's license doesn't include object portals"}
    fake.expect("POST", BRIDGES, status=404, response=refusal)

    result = run_module(object_portal_bridge, AZURE_TASK)

    assert result["failed"] is True
    assert "HTTP 404 object_bridges_api_not_available_error" in result["msg"]
    assert AVAILABILITY not in " ".join(sent(fake))


def test_on_7_11_0_an_aws_create_reads_no_availability(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    listed(fake)
    before_create(fake, version="7.11.0")

    result = run_module(object_portal_bridge, TASK, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert AVAILABILITY not in " ".join(sent(fake))


def test_an_existing_matching_bridge_is_no_change_whatever_the_license_reads(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_bridge, TASK)

    assert result["changed"] is False
    assert sent(fake) == [f"GET {BRIDGES}"]


# The refusals that mirror Qumulo Core's 400s, before any request (FR-005, FR-024)

AWS_PATH_STYLE = "https://s3.us-east-1.amazonaws.com/ansible-demo"


@pytest.mark.parametrize(
    ("task", "message"),
    [
        (
            {"bucket_uri": "https://ansible-demo.s3.us-east-1.amazonaws.com/?X-Amz-Signature=abc"},
            "bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it",
        ),
        (
            {"bucket_uri": "https://user:pass@ansible-demo.s3.us-east-1.amazonaws.com/"},
            "bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it",
        ),
        ({"key_prefix": ""}, "key_prefix must not be empty; leave it unset to cover the whole bucket"),
        ({"key_prefix": "results"}, "key_prefix 'results' must end with the delimiter '/'"),
        ({"key_prefix": "r" * 4096 + "/"}, "key_prefix is 4097 bytes; a bridge takes at most 4096"),
        ({"delimiter": "//"}, "delimiter '//' must be exactly one character"),
        ({"delimiter": " "}, "delimiter must not begin with a space or a control character"),
        ({"delimiter": "\t"}, "delimiter must not begin with a space or a control character"),
        (
            {"key_vault_hostname": VAULT, "notification_queue_url": QUEUE},
            "key_vault_hostname is for an Azure container and notification_queue_url for an AWS bucket; give at most one",
        ),
        ({"key_vault_hostname": VAULT}, "key_vault_hostname applies only to an Azure container"),
        (
            {"bucket_uri": AZURE_URI, "key_prefix": None, "notification_queue_url": QUEUE},
            "notification_queue_url applies only to an AWS S3 bucket",
        ),
        ({"bucket_uri": AZURE_URI, "key_prefix": None}, "an Azure container needs key_vault_hostname"),
        (
            {"protocol_access": "READ_WRITE_EXPORT"},
            "a READ_WRITE_EXPORT bridge over an AWS S3 bucket needs notification_queue_url",
        ),
        (
            {"bucket_uri": "https://Acct.Blob.Core.Windows.Net/bridge/", "key_vault_hostname": VAULT},
            "bucket_uri 'https://acct.blob.core.windows.net/bridge/' must name only the bucket; remove the trailing '/'",
        ),
        (
            {"bucket_uri": "https://S3.us-east-1.amazonaws.com/ansible-demo/"},
            "bucket_uri 'https://s3.us-east-1.amazonaws.com/ansible-demo/' must name only the bucket; remove the trailing '/'",
        ),
        (
            {"bucket_uri": AZURE_URI + "/results/", "key_vault_hostname": VAULT},
            "bucket_uri 'https://acct.blob.core.windows.net/bridge/results/' must name only the bucket; put '/results/' in key_prefix",
        ),
        (
            {"bucket_uri": STORED_URI + "results/"},
            "bucket_uri 'https://ansible-demo.s3.us-east-1.amazonaws.com/results/' must name only the bucket; put '/results/' in key_prefix",
        ),
        (
            {"notification_queue_url": "https://sqs.us-west-2.amazonaws.com/123456789012/ansible-demo"},
            (
                "notification_queue_url is in region us-west-2, but bucket_uri is in region us-east-1; SQS delivers a bucket's events only "
                "to a queue in the bucket's region"
            ),
        ),
    ],
    ids=[
        "query",
        "user name",
        "empty prefix",
        "prefix without the delimiter",
        "prefix too long",
        "delimiter of two characters",
        "space delimiter",
        "control delimiter",
        "vault and queue",
        "vault on AWS",
        "queue on Azure",
        "Azure without a vault",
        "writable on AWS without a queue",
        "slash after an Azure container",
        "slash after a path-style bucket",
        "path after an Azure container",
        "path after a virtual-hosted host",
        "queue in another region",
    ],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_request_qumulo_core_would_refuse_is_refused_before_any_request(fake_api, run_module, task, message, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(object_portal_bridge, {**TASK, **task}, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []
    if "user" in str(task):
        assert "pass@" not in json.dumps(result)


def test_metadata_import_off_unquoted_fails_with_ansible_s_choices_message_before_any_request(fake_api, run_module):
    fake = fake_api(version="7.11.1")

    result = run_module(object_portal_bridge, {**TASK, "metadata_import": False})

    assert result["failed"] is True
    assert "value of metadata_import must be one of: AUTO, OFF, got: False" in result["msg"]
    assert fake.log == []


@pytest.mark.parametrize("missing", ["bucket_uri", "protocol_access", "metadata_import"])
def test_present_needs_the_bucket_the_access_and_the_metadata_import(fake_api, run_module, missing):
    fake = fake_api(version="7.11.1")

    result = run_module(object_portal_bridge, {key: value for key, value in TASK.items() if key != missing})

    assert result["failed"] is True
    assert missing in result["msg"]
    assert fake.log == []


# The create (FR-025, FR-026, FR-030, FR-031)


def test_a_create_sends_the_bridge_settles_and_returns_it_as_stored(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, body=create_body(), status=201, response=entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["bridge"] == option_shape(entry())
    assert result["diff"]["before"] == {}
    assert result["diff"]["after"] == option_shape(entry())
    assert "notes" not in result


def test_check_mode_predicts_the_create_with_no_filesystem_uuid_and_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)

    result = run_module(object_portal_bridge, TASK, check_mode=True, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    declared = {**option_shape(entry()), "filesystem_uuid": None}
    assert result["diff"] == {"before": {}, "after": declared}
    assert result["bridge"] == declared
    assert writes(fake) == []


def test_a_second_run_of_the_create_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_bridge, TASK, diff=True)

    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == option_shape(entry())
    assert writes(fake) == []


def test_the_azure_body_carries_the_vault_and_no_queue(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, path="/data/azure", aws=False)
    body = {"bucket_uri": AZURE_URI, "mount_path": "/data/azure", "delimiter": "/", "key_vault_hostname": VAULT, "protocol_access": "READ_ONLY"}
    fake.expect("POST", BRIDGES, body={**body, "metadata_import": "AUTO"}, status=201, response=azure_entry())
    settled(fake, azure_entry(), "/data/azure")

    result = run_module(object_portal_bridge, AZURE_TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["bridge"]["key_vault_hostname"] == VAULT
    assert result["bridge"]["notification_queue_url"] is None


def test_the_vault_is_compared_without_regard_to_case(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, azure_entry())

    result = run_module(object_portal_bridge, {**AZURE_TASK, "key_vault_hostname": "Bridge-Vault.Vault.Azure.Net"})

    assert result["changed"] is False
    assert writes(fake) == []


def test_a_writable_create_over_an_aws_bucket_sends_its_queue(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    writable = entry(protocol_access="READ_WRITE_EXPORT", notification_queue_url=QUEUE)
    fake.expect("POST", BRIDGES, body=create_body(protocol_access="READ_WRITE_EXPORT", notification_queue_url=QUEUE), status=201, response=writable)
    settled(fake, writable)

    result = run_module(object_portal_bridge, {**TASK, "protocol_access": "READ_WRITE_EXPORT", "notification_queue_url": QUEUE})

    assert not result.get("failed"), result.get("msg")
    assert result["bridge"]["notification_queue_url"] == QUEUE


def test_a_settle_that_finds_another_field_fails_with_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=201, response=entry())
    listed(fake, entry(metadata_import="AUTO"))

    result = run_module(object_portal_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert "the bridge at /data/instruments did not converge on metadata_import" in result["msg"]


def test_a_settle_that_finds_no_directory_at_the_path_fails_with_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=201, response=entry())
    listed(fake, entry())
    nothing_at(fake, PATH)

    result = run_module(object_portal_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert "the bridge at /data/instruments" in result["msg"]
    assert "directory" in result["msg"]


def test_a_response_field_outside_the_fixed_keys_never_reaches_the_result_or_the_diff(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    leaky = entry(secret_access_key="wJalrXUtnFEMI-example", access_key_id="AKIA-example")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=201, response=leaky)
    settled(fake, leaky)

    result = run_module(object_portal_bridge, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert set(result["bridge"]) == set(option_shape(entry()))
    assert "example" not in json.dumps(result)


@pytest.mark.parametrize("request_timeout", [60, 600])
def test_the_create_and_the_delete_alone_carry_the_long_request_timeout(fake_api, run_module, request_timeout):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=201, response=entry())
    settled(fake, entry())
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}")

    created = run_module(object_portal_bridge, {**TASK, "request_timeout": request_timeout})
    deleted = run_module(object_portal_bridge, {**CONNECTION, "mount_path": PATH, "state": "absent", "request_timeout": request_timeout})

    assert not created.get("failed") and not deleted.get("failed"), (created.get("msg"), deleted.get("msg"))
    long_wait = max(request_timeout, 300)
    assert [(e.method, e.timeout) for e in fake.log if e.method != "GET" and not e.background] == [("POST", long_wait), ("DELETE", long_wait)]
    assert {e.timeout for e in fake.log if e.method == "GET"} == {None}


def test_two_creates_in_sequence_ride_out_the_pause_the_first_one_starts(fake_api, run_module):
    """As the inventory recipe's loop sends them: the second task's list read meets the pause and is read again."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=201, response=entry())
    settled(fake, entry())
    second = entry(filesystem_uuid=OTHER_UUID, mount_path="/data/other", key_prefix="other/")
    fake.expect("GET", BRIDGES, status=503, response={"error_class": "service_unavailable_error", "description": "restarting"})
    listed(fake, entry())
    before_create(fake, path="/data/other")
    fake.expect("POST", BRIDGES, body=create_body(mount_path="/data/other", key_prefix="other/"), status=201, response=second)
    settled(fake, second, "/data/other", entry())

    first = run_module(object_portal_bridge, TASK)
    then = run_module(object_portal_bridge, {**TASK, "mount_path": "/data/other", "key_prefix": "other/"})

    assert first["changed"] is True and then["changed"] is True, (first.get("msg"), then.get("msg"))
    assert then["bridge"]["filesystem_uuid"] == OTHER_UUID


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_something_already_at_the_path_is_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake)
    directory_at(fake, PATH)

    result = run_module(object_portal_bridge, TASK, check_mode=check_mode)

    failed_with(result, "/data/instruments already exists and is not a bridge; a bridge's create makes its directory, so give a path where nothing exists")
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_path_inside_another_bridge_is_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(mount_path="/data", bucket_uri="https://other.s3.us-east-1.amazonaws.com/", key_prefix=None))

    result = run_module(object_portal_bridge, TASK, check_mode=check_mode)

    failed_with(result, "/data/instruments lies inside the bridge at /data; a bridge cannot be mounted inside another")
    assert writes(fake) == []


OVERLAP = (
    "bucket_uri {uri} with key_prefix {prefix} overlaps the bridge at {other} (key_prefix {theirs}); a bridge moves when a "
    "directory above it is renamed, so give mount_path={other}, or a key prefix that does not overlap"
)


@pytest.mark.parametrize(
    ("task", "existing", "prefix", "theirs"),
    [
        ({"key_prefix": None}, entry(), "(none)", "results/"),
        ({"key_prefix": "results/2026/"}, entry(), "results/2026/", "results/"),
        ({"key_prefix": "res/"}, entry(key_prefix=None), "res/", "(none)"),
        (
            {"bucket_uri": "https://s3.eu-west-1.amazonaws.com/ansible-demo", "key_prefix": "results/2026/"},
            entry(),
            "results/2026/",
            "results/",
        ),
        ({"key_prefix": "res/"}, entry(protocol_access="FROZEN", key_prefix="zzz/", notification_queue_url=QUEUE), "res/", "(none)"),
    ],
    ids=["whole bucket over a prefix", "nested prefix", "a prefix under the whole bucket", "another region's endpoint", "a Frozen bridge"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_another_bridge_on_the_same_bucket_whose_prefix_overlaps_is_refused(fake_api, run_module, task, existing, prefix, theirs, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, existing)
    wanted = {**TASK, "mount_path": "/data/everything", **task}

    result = run_module(object_portal_bridge, {k: v for k, v in wanted.items() if v is not None}, check_mode=check_mode)

    failed_with(result, OVERLAP.format(uri=wanted["bucket_uri"], prefix=prefix, other=PATH, theirs=theirs))
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("task", "existing"),
    [
        ({"key_prefix": "archive/"}, entry()),
        ({"bucket_uri": "https://other-bucket.s3.us-east-1.amazonaws.com/"}, entry()),
        ({"bucket_uri": "https://acct.blob.core.windows.net/other", "key_prefix": None, "key_vault_hostname": VAULT}, azure_entry()),
        ({"bucket_uri": "https://other.blob.core.windows.net/bridge", "key_prefix": None, "key_vault_hostname": VAULT}, azure_entry()),
    ],
    ids=["sibling prefix", "another AWS bucket", "another Azure container", "another Azure account"],
)
def test_a_bridge_that_does_not_overlap_another_is_created(fake_api, run_module, task, existing):
    fake = fake_api(version="7.11.1")
    listed(fake, existing)
    wanted = {k: v for k, v in {**TASK, "mount_path": "/data/everything", **task}.items() if v is not None}
    protection(fake)
    if "amazonaws" in wanted["bucket_uri"]:
        availability(fake)
    nothing_at(fake, "/data/everything")
    directory_at(fake, "/data")

    result = run_module(object_portal_bridge, wanted, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_missing_parent_is_refused_in_a_real_run(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake)
    nothing_at(fake, PATH)
    nothing_at(fake, "/data")

    result = run_module(object_portal_bridge, TASK)

    failed_with(result, "the parent /data of mount_path does not exist; create it first, for example with qumulo.cluster.directory")
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_parent_that_is_a_file_is_refused_and_a_path_through_it_reads_as_nothing_there(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake)
    through_a_file = {"error_class": "fs_no_such_path_error", "description": "A component of the path is not a directory"}
    fake.expect("GET", attributes_path("/data/f/instruments"), status=404, response=through_a_file)
    fake.expect("GET", attributes_path("/data/f"), response=attributes("/data/f", kind="FS_FILE_TYPE_FILE"))

    result = run_module(object_portal_bridge, {**TASK, "mount_path": "/data/f/instruments"}, check_mode=check_mode)

    failed_with(result, "/data/f exists and is not a directory (FS_FILE_TYPE_FILE)")
    assert writes(fake) == []


def test_a_missing_parent_is_a_note_in_check_mode(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake)
    nothing_at(fake, PATH)
    nothing_at(fake, "/data")

    result = run_module(object_portal_bridge, TASK, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["the parent /data of mount_path does not exist yet; an earlier task must create it before this one runs"]


# A bridge as declared (FR-021, FR-022, FR-023)


def changed_field(field, stored, declared):
    shown = [f"'{value}'" if value is not None else "(none)" for value in (stored, declared)]
    return f"{field} {shown[0]}, and the task gives {shown[1]}"


@pytest.mark.parametrize(
    ("task", "existing", "field", "stored", "declared"),
    [
        (
            {"bucket_uri": "https://other-bucket.s3.us-east-1.amazonaws.com/"},
            entry(),
            "bucket_uri",
            STORED_URI,
            "https://other-bucket.s3.us-east-1.amazonaws.com/",
        ),
        ({"key_prefix": "archive/"}, entry(), "key_prefix", "results/", "archive/"),
        ({"key_prefix": None}, entry(), "key_prefix", "results/", None),
        ({"delimiter": "|", "key_prefix": "results|"}, entry(key_prefix="results|"), "delimiter", "/", "|"),
        (
            {"protocol_access": "READ_WRITE_EXPORT", "notification_queue_url": QUEUE},
            entry(notification_queue_url=QUEUE),
            "protocol_access",
            "READ_ONLY",
            "READ_WRITE_EXPORT",
        ),
        ({"metadata_import": "AUTO"}, entry(), "metadata_import", "OFF", "AUTO"),
        ({"notification_queue_url": None}, entry(notification_queue_url=QUEUE), "notification_queue_url", QUEUE, None),
        ({"key_vault_hostname": "other-vault.vault.azure.net"}, None, "key_vault_hostname", VAULT, "other-vault.vault.azure.net"),
    ],
    ids=["bucket", "prefix", "prefix left out", "delimiter", "access", "metadata import", "queue left out", "vault"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_each_field_that_differs_is_refused_naming_both_values(fake_api, run_module, task, existing, field, stored, declared, check_mode):
    fake = fake_api(version="7.11.1")
    azure = existing is None
    listed(fake, azure_entry() if azure else existing)
    base = AZURE_TASK if azure else TASK

    result = run_module(object_portal_bridge, {k: v for k, v in {**base, **task}.items() if v is not None}, check_mode=check_mode)

    path = "/data/azure" if azure else PATH
    failed_with(result, f"the bridge at {path} was created with {changed_field(field, stored, declared)}; {FIXED}")
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_several_fields_that_differ_are_named_in_option_order(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_bridge, {**TASK, "metadata_import": "AUTO", "key_prefix": "archive/"}, check_mode=check_mode)

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('key_prefix', 'results/', 'archive/')}; "
        f"{changed_field('metadata_import', 'OFF', 'AUTO')}; {FIXED}",
    )
    assert writes(fake) == []


def test_the_same_bucket_spelled_another_way_is_refused_naming_the_cluster_s_spelling(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_bridge, {**TASK, "bucket_uri": AWS_PATH_STYLE})

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('bucket_uri', STORED_URI, AWS_PATH_STYLE)}; "
        f"give bucket_uri as the cluster spells it, '{STORED_URI}'; {FIXED}",
    )
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("stored", "declared"),
    [
        (STORED_URI, "HTTPS://Ansible-Demo.S3.US-EAST-1.amazonaws.com"),
        ("https://Ansible-Demo.S3.us-east-1.amazonaws.com/", "https://ansible-demo.s3.us-east-1.amazonaws.com/"),
    ],
    ids=["a task in capitals", "a URI an older release stored unfolded"],
)
def test_a_uri_that_differs_only_in_its_folded_case_and_slash_is_the_same_bridge(fake_api, run_module, stored, declared):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(bucket_uri=stored))

    result = run_module(object_portal_bridge, {**TASK, "bucket_uri": declared})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["bridge"]["bucket_uri"] == stored
    assert writes(fake) == []


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_frozen_bridge_at_the_path_is_refused(fake_api, run_module, state, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(protocol_access="FROZEN", key_prefix=None, notification_queue_url=QUEUE))

    result = run_module(object_portal_bridge, {**TASK, "state": state, "allow_data_loss": True}, check_mode=check_mode)

    failed_with(result, f"the bridge at {PATH} is a Frozen bridge; manage it with qumulo.cluster.frozen_bridge")
    assert sent(fake) == [f"GET {BRIDGES}"]


# A lost create, and the provisioning answer (FR-007, FR-027)


def test_a_lost_create_that_a_poll_finds_matching_is_changed_and_reconciled(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, body=create_body(), raises=LOST)
    listed(fake)
    listed(fake, entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert len(writes(fake)) == 1


def test_a_lost_create_whose_poll_finds_a_differing_bridge_fails_as_maybe_applied(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, raises=LOST)
    listed(fake, entry(metadata_import="AUTO"))
    listed(fake, entry(metadata_import="AUTO"))

    result = run_module(object_portal_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "metadata_import" in result["msg"]
    assert len(writes(fake)) == 1


def test_a_lost_create_whose_read_back_fails_is_changed_and_maybe_applied(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, raises=LOST)
    fake.expect("GET", BRIDGES, status=500, response={"error_class": "internal_error", "description": "boom"})

    result = run_module(object_portal_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "reading back failed" in result["msg"]
    assert len(writes(fake)) == 1


def test_a_resend_whose_answer_is_lost_is_read_back_and_never_sent_a_third_time(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", BRIDGES, raises=LOST)
    listed(fake, entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "write reconciled after a lost connection" in result["notes"]
    assert len(writes(fake)) == 2


def test_a_lost_create_with_no_bridge_by_the_end_of_retry_timeout_fails_as_maybe_applied_and_is_never_resent(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, raises=LOST)
    for _read in range(5):  # at 0, 5, 10, 15 and 20 seconds after the loss
        listed(fake)

    result = run_module(object_portal_bridge, {**TASK, "retry_timeout": 20})

    failed_with(
        result,
        "the create's answer was lost and no bridge has appeared at /data/instruments within retry_timeout; Qumulo Core may still be "
        "creating it. Run the task again: it reads first and never creates a second bridge",
    )
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert len(writes(fake)) == 1


def test_a_provisioning_answer_is_read_back_and_the_create_sent_again(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, body=create_body(), status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", BRIDGES, body=create_body(), status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", BRIDGES, body=create_body(), status=201, response=entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert len(writes(fake)) == 3
    assert [s for s in fake_clock.sleeps if s >= 5] == [5, 10]
    assert any("still preparing storage for bridges" in note and "2" in note for note in result["notes"])


def test_the_wait_between_resends_doubles_up_to_thirty_seconds(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    for _send in range(5):
        fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
        listed(fake)
    fake.expect("POST", BRIDGES, status=201, response=entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, {**TASK, "retry_timeout": 180})

    assert not result.get("failed"), result.get("msg")
    assert [s for s in fake_clock.sleeps if s >= 5] == [5, 10, 20, 30, 30]
    assert len(writes(fake)) == 6


def test_the_list_is_read_after_the_wait_just_before_the_resend(fake_api, run_module, fake_clock, monkeypatch):
    fake = fake_api(version="7.11.1")
    times = request_times(monkeypatch, fake, fake_clock)
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", BRIDGES, status=201, response=entry())
    settled(fake, entry())

    result = run_module(object_portal_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    first_post = times.index(("POST", BRIDGES, 0.0))
    assert times[first_post + 1 : first_post + 3] == [("GET", BRIDGES, 5.0), ("POST", BRIDGES, 5.0)]


ANOTHER_CLIENT = (
    "another client made the bridge at /data/instruments while the create waited for the cluster to prepare storage for "
    "bridges; this task did not send the create again"
)


def test_a_matching_bridge_another_client_made_during_the_wait_is_no_change(fake_api, run_module):
    """Qumulo Core's provisioning answer commits nothing, so a bridge at the path after it is another client's."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    # Taken as a bridge found at the first read is: nothing is listed again and no directory is read.
    listed(fake, entry())

    result = run_module(object_portal_bridge, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["bridge"] == option_shape(entry())
    assert result["diff"]["before"] == result["diff"]["after"] == option_shape(entry())
    assert ANOTHER_CLIENT in result["notes"]
    assert len(writes(fake)) == 1


def test_a_bridge_another_client_made_during_the_wait_and_deleted_since_is_still_no_change(fake_api, run_module):
    """This task wrote nothing, so a later list without the bridge is not its failure."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake, entry())
    fake.serve(BRIDGES, {"entries": []}, optional=True)

    result = run_module(object_portal_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert ANOTHER_CLIENT in result["notes"]


def test_a_frozen_bridge_another_client_made_during_the_wait_is_refused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake, entry(protocol_access="FROZEN", key_prefix=None, notification_queue_url=QUEUE))

    result = run_module(object_portal_bridge, TASK)

    failed_with(result, f"the bridge at {PATH} is a Frozen bridge; manage it with qumulo.cluster.frozen_bridge")
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_a_differing_bridge_another_client_made_during_the_wait_is_refused_as_a_changed_field(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake, entry(metadata_import="AUTO"))

    result = run_module(object_portal_bridge, TASK)

    failed_with(result, f"the bridge at {PATH} was created with {changed_field('metadata_import', 'AUTO', 'OFF')}; {FIXED}")
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_an_overlapping_bridge_found_between_sends_holds_the_create_back(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake, entry(filesystem_uuid=OTHER_UUID, mount_path="/data/elsewhere", key_prefix=None))

    result = run_module(object_portal_bridge, TASK)

    failed_with(result, OVERLAP.format(uri=TASK["bucket_uri"], prefix="results/", other="/data/elsewhere", theirs="(none)"))
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_provisioning_answers_until_retry_timeout_ends_fail_with_qumulo_core_s_message(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", BRIDGES, status=503, response=PROVISIONING)

    result = run_module(object_portal_bridge, {**TASK, "retry_timeout": 12})

    assert result["failed"] is True
    assert "HTTP 503 object_bridges_api_provisioning_in_progress_error" in result["msg"]
    assert "retry_timeout" in result["msg"]
    assert result.get("changed", False) is False
    assert result["status"] == 503
    assert len(writes(fake)) == 2


def test_another_503_on_the_create_fails_at_once_with_qumulo_core_s_message(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    unchecked = {"error_class": "frozen_notification_queue_unchecked_error", "description": "SQS did not answer"}
    fake.expect("POST", BRIDGES, status=503, response=unchecked)

    result = run_module(object_portal_bridge, TASK)

    assert result["failed"] is True
    assert "HTTP 503 frozen_notification_queue_unchecked_error: SQS did not answer" in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


# The delete (FR-028, FR-029, FR-030)

ABSENT = {**CONNECTION, "mount_path": PATH, "state": "absent"}
PAUSED = "file access across the cluster paused while the bridge was deleted"


def test_a_read_only_bridge_is_deleted_without_consent_noting_the_pause(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}")

    result = run_module(object_portal_bridge, ABSENT, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["bridge"] == {}
    assert result["notes"] == [PAUSED]
    assert result["diff"] == {"before": option_shape(entry()), "after": {}}
    assert [e.path for e in writes(fake)] == [f"{BRIDGES}{UUID}"]


def test_absent_ignores_every_option_but_allow_data_loss(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}")

    result = run_module(object_portal_bridge, {**TASK, "state": "absent", "key_prefix": "other/", "bucket_uri": "memory://x"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_check_mode_predicts_the_delete_and_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())

    result = run_module(object_portal_bridge, ABSENT, check_mode=True, diff=True)

    assert result["changed"] is True
    assert result["diff"] == {"before": option_shape(entry()), "after": {}}
    assert writes(fake) == []


def test_no_bridge_at_the_path_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry(mount_path="/data/other"))

    result = run_module(object_portal_bridge, ABSENT)

    assert result["changed"] is False
    assert result["bridge"] == {}
    assert writes(fake) == []


WRITABLE = entry(protocol_access="READ_WRITE_EXPORT", notification_queue_url=QUEUE)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_writable_bridge_s_delete_needs_allow_data_loss(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, WRITABLE)

    result = run_module(object_portal_bridge, ABSENT, check_mode=check_mode)

    failed_with(
        result,
        f"deleting the READ_WRITE_EXPORT bridge at {PATH} loses every change clients made on it that is not written back to the bucket, "
        "which without export to the bucket is every change; set allow_data_loss=true to delete it",
    )
    assert writes(fake) == []


def test_a_writable_bridge_is_deleted_with_allow_data_loss_never_with_force(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, WRITABLE)
    fake.expect("DELETE", f"{BRIDGES}{UUID}")

    result = run_module(object_portal_bridge, {**ABSENT, "allow_data_loss": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert [e.path for e in writes(fake)] == [f"{BRIDGES}{UUID}"]


def test_a_delete_answered_404_reads_as_already_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}", status=404, response=NOT_FOUND)
    listed(fake)

    result = run_module(object_portal_bridge, ABSENT)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["notes"] == [f"another client deleted the bridge at {PATH} after this task read it"]


@pytest.mark.parametrize("error_class", ["http_not_found_error", "frozen_api_not_found_error"])
def test_a_delete_answered_another_404_fails_with_qumulo_core_s_message(fake_api, run_module, error_class):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}", status=404, response={"error_class": error_class, "description": "not here"})

    result = run_module(object_portal_bridge, ABSENT)

    assert result["failed"] is True
    assert f"HTTP 404 {error_class}: not here" in result["msg"]
    assert "another client" not in json.dumps(result)


def test_a_lost_delete_that_the_list_shows_gone_is_changed_and_reconciled(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}", raises=LOST)
    listed(fake, entry())
    listed(fake)
    listed(fake)

    result = run_module(object_portal_bridge, ABSENT)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == [PAUSED, "write reconciled after a lost connection"]
    assert len(writes(fake)) == 1


def test_a_lost_delete_still_listed_when_retry_timeout_ends_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake, entry())
    fake.expect("DELETE", f"{BRIDGES}{UUID}", raises=LOST)
    for _read in range(4):  # at 0, 5 and 10 seconds after the loss, then the read that decides
        listed(fake, entry())

    result = run_module(object_portal_bridge, {**ABSENT, "retry_timeout": 10})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "reading back shows the bridge at /data/instruments still exists" in result["msg"]
    assert "reading back failed" not in result["msg"]
    assert PAUSED not in json.dumps(result)
    assert len(writes(fake)) == 1
