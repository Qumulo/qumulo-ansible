# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.frozen_bridge, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.11.1 returns; error
classes and their messages are Qumulo Core's."""

from __future__ import annotations

import json
from urllib.error import URLError
from urllib.parse import urlsplit

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils import client
from ansible_collections.qumulo.cluster.plugins.modules import frozen_bridge
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_local_data import attributes, attributes_path, entries_path

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))

BRIDGES = "/v1/object-portal/bridges/"
FROZEN = "/v1/frozen/bridges/"
AVAILABILITY = "/v1/object-portal/bridge-availability"
PROTECTION = "/v1/cluster/protection/status"
UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e03"
OTHER_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e04"
PATH = "/archive"
STORED_URI = "https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/"
QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo-frozen"
CONTAINER = "https://acct.blob.core.windows.net/fz-one"
NO_SUCH_ENTRY = {"error_class": "fs_no_such_entry_error", "description": "No such entry"}
PROVISIONING = {
    "error_class": "object_bridges_api_provisioning_in_progress_error",
    "description": "The cluster is still preparing storage for bridges; retry the request shortly",
}
FIXED = (
    "a bridge's configuration is fixed when it is created, and this module never deletes and recreates one: create the changed Frozen "
    "bridge over a new empty bucket, since Qumulo Core refuses a Frozen create over a bucket that holds objects or that another bridge "
    "uses (G-BRIDGE-FIXED)"
)
PAUSED = "file access across the cluster paused while the bridge was deleted"

# User story 6: an archive whose files can go to GLACIER, its bucket URI given without the slash Qumulo Core stores.
TASK = {
    **CONNECTION,
    "mount_path": PATH,
    "bucket_uri": "https://ansible-demo-frozen.s3.us-east-1.amazonaws.com",
    "notification_queue_url": QUEUE,
    "archive_class": "GLACIER",
}
AZURE_TASK = {**CONNECTION, "mount_path": PATH}
ABSENT = {**CONNECTION, "mount_path": PATH, "state": "absent"}


def portal(**fields):
    """A bridge as GET /v1/object-portal/bridges/ lists it; Qumulo Core leaves out an unset field."""
    found = {
        "filesystem_uuid": UUID,
        "mount_path": PATH,
        "bucket_uri": STORED_URI,
        "delimiter": "/",
        "notification_queue_url": QUEUE,
        "protocol_access": "FROZEN",
        "metadata_import": "OFF",
        "allow_archived_metadata_changes": False,
        **fields,
    }
    return {key: value for key, value in found.items() if value is not None}


def frozen(**fields):
    """A Frozen bridge as GET /v1/frozen/bridges/ lists it and POST answers it."""
    found = {
        "filesystem_uuid": UUID,
        "mount_path": PATH,
        "allow_archived_metadata_changes": False,
        "provider": "AWS",
        "archive_class": "GLACIER",
        "restore_days_max": 365,
        **fields,
    }
    return {key: value for key, value in found.items() if value is not None}


def portal_on_azure(**fields):
    return portal(bucket_uri=CONTAINER, notification_queue_url=None, key_vault_hostname="cluster-vault.vault.azure.net", **fields)


def frozen_on_azure(**fields):
    return frozen(provider="AZURE", archive_class=None, restore_days_max=None, **fields)


def option_shape(found_portal, found_frozen):
    return {
        "mount_path": found_frozen["mount_path"],
        "allow_archived_metadata_changes": found_frozen["allow_archived_metadata_changes"],
        "provider": found_frozen["provider"],
        "bucket_uri": found_portal["bucket_uri"],
        "notification_queue_url": found_portal.get("notification_queue_url"),
        "archive_class": found_frozen.get("archive_class"),
        "restore_days_max": found_frozen.get("restore_days_max"),
        "filesystem_uuid": found_frozen["filesystem_uuid"],
    }


AWS_SHAPE = option_shape(portal(), frozen())
AZURE_SHAPE = option_shape(portal_on_azure(), frozen_on_azure())


def listed(fake, *bridges):
    fake.expect("GET", BRIDGES, response={"entries": list(bridges)})


def frozen_listed(fake, *bridges):
    fake.expect("GET", FROZEN, response={"entries": list(bridges)})


def at_path(fake, found_portal=None, found_frozen=None):
    """The two lists' reads of a Frozen bridge at the path, the AWS one by default."""
    listed(fake, found_portal or portal())
    frozen_listed(fake, found_frozen or frozen())


def protection(fake, kind="PROTECTION_SYSTEM_TYPE_OBJECT_BACKED"):
    fake.expect("GET", PROTECTION, response={"protection_system_type": kind})


def availability(fake, level="READ_WRITE", **fields):
    fake.expect("GET", AVAILABILITY, response={"level": level, **fields})


def nothing_at(fake, path):
    fake.expect("GET", attributes_path(path), status=404, response=NO_SUCH_ENTRY)


def directory_at(fake, path):
    fake.expect("GET", attributes_path(path), response=attributes(path))


def free_path(fake, path=PATH):
    nothing_at(fake, path)
    directory_at(fake, path.rsplit("/", 1)[0] or "/")


def before_create(fake, version="7.11.1", aws=True):
    """The reads on the way to a create: the protection, the availability for an AWS create from 7.11.1, and the path
    and its parent."""
    protection(fake)
    if aws and version != "7.11.0":
        availability(fake)
    free_path(fake)


def settled(fake, found_portal=None, found_frozen=None, *others):
    listed(fake, *others, found_portal or portal())
    frozen_listed(fake, found_frozen or frozen())
    directory_at(fake, PATH)


def aws_body(**fields):
    body = {
        "mount_path": PATH,
        "allow_archived_metadata_changes": False,
        "bucket_uri": STORED_URI,
        "notification_queue_url": QUEUE,
        "archive_class": "GLACIER",
        **fields,
    }
    return {key: value for key, value in body.items() if value is not None}


def page(*entries, following=None):
    return {"entries": list(entries), "paging": {"next": following}}


def deletes_page(query="state=IN_PROGRESS&limit=100"):
    return f"{FROZEN}{UUID}/deletes/?{query}"


def jobs_page(query="state=IN_PROGRESS&limit=100"):
    return f"{FROZEN}{UUID}/jobs/?{query}"


ENTRY = f"{entries_path(PATH)}?limit=1"
# The bridge's own aggregates. Qumulo Core reads the parameter as max-entries and ignores max_entries, which would list
# every entry of the bridge's root.
AGGREGATES = "/v1/files/%2Farchive/aggregates/?max-entries=0"
FROZEN_DELETE = f"{FROZEN}{UUID}"
FORCED_DELETE = f"{BRIDGES}{UUID}?force=true"


def job(job_id, kind="FREEZE", **fields):
    return {"id": job_id, "kind": kind, "subtree": "/", "state": "IN_PROGRESS", **fields}


def frozen_delete(delete_id, **fields):
    return {"id": delete_id, "files": ["/projects"], "state": "IN_PROGRESS", **fields}


def folder(name="projects"):
    return {"path": f"{PATH}/{name}/", "name": name, "type": "FS_FILE_TYPE_DIRECTORY", "id": "200"}


def holds_nothing(fake):
    """The reads of a delete without allow_data_loss that find nothing on the bridge."""
    fake.expect("GET", deletes_page(), response=page())
    fake.expect("GET", jobs_page(), response=page())
    fake.expect("GET", ENTRY, response={"files": [], "paging": {"next": None}})


def aggregates(files="0", directories="0", archived=None):
    tiers = None
    if archived is not None:
        tiers = {
            tier: {"num_objects": "0", "bytes": "0", "unfilled_bytes": "0"} for tier in ("online_hot", "online_cold", "auto_online", "deep_archive", "unknown")
        }
        tiers["archive"] = {"num_objects": "1", "bytes": archived, "unfilled_bytes": "0"}
    return {"path": f"{PATH}/", "files": [], "total_files": files, "total_directories": directories, "total_capacity": "0", "total_external_objects": tiers}


def sent(fake):
    """The requests the module made, apart from the version, node state and login reads every module makes."""
    return [f"{e.method} {e.path}" for e in fake.log if not e.background]


def writes(fake):
    return [e for e in fake.log if e.method != "GET" and not e.background]


def failed_with(result, message):
    assert result.get("failed") is True, result
    assert result["msg"] == message
    return result


# The support floor (FR-001) and the slash a virtual-hosted AWS URI is sent with (FR-014)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
@pytest.mark.parametrize("task", [TASK, AZURE_TASK, ABSENT], ids=["AWS create", "create without the AWS options", "absent"])
def test_below_7_11_0_every_task_is_refused_before_any_request_but_the_version_read(fake_api, run_module, task, check_mode):
    fake = fake_api(version="7.10.3")

    result = run_module(frozen_bridge, task, check_mode=check_mode)

    failed_with(result, "managing bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert sent(fake) == []


def test_below_7_11_0_the_version_refusal_comes_before_the_partial_set_refusal(fake_api, run_module):
    fake = fake_api(version="7.10.3")

    result = run_module(frozen_bridge, {k: v for k, v in TASK.items() if k != "archive_class"})

    failed_with(result, "managing bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert sent(fake) == []


@pytest.mark.parametrize("version", ["7.11.0", "7.11.1"])
def test_a_virtual_hosted_aws_uri_without_its_slash_is_sent_with_it(fake_api, run_module, version):
    fake = fake_api(version=version)
    listed(fake)
    before_create(fake, version=version)
    fake.expect("POST", FROZEN, body=aws_body(), status=201, response=frozen())
    settled(fake)

    result = run_module(frozen_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["frozen_bridge"]["bucket_uri"] == STORED_URI


def test_a_bridge_stored_with_the_slash_matches_a_task_without_it_and_nothing_is_written(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    at_path(fake)

    result = run_module(frozen_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["frozen_bridge"] == AWS_SHAPE
    assert writes(fake) == []


# The checks before a create (FR-002, FR-043)


@pytest.mark.parametrize("task", [TASK, AZURE_TASK], ids=["AWS", "without the AWS options"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_cluster_that_is_not_object_backed_cannot_hold_a_frozen_bridge(fake_api, run_module, task, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake, "PROTECTION_SYSTEM_TYPE_EC")

    result = run_module(frozen_bridge, task, check_mode=check_mode)

    failed_with(
        result,
        "qumulo.example.com cannot hold bridges: Qumulo Core holds them only on an object-backed cluster, such as Cloud Native "
        "Qumulo, and its protection system is PROTECTION_SYSTEM_TYPE_EC",
    )
    assert writes(fake) == []


@pytest.mark.parametrize("level", ["OFF", "READ_ONLY"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_from_7_11_1_an_aws_create_needs_a_license_that_permits_read_write(fake_api, run_module, level, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake, level)

    result = run_module(frozen_bridge, TASK, check_mode=check_mode)

    failed_with(result, f"a Frozen bridge on AWS needs a license that permits READ_WRITE bridges; the license of qumulo.example.com permits {level}")
    assert writes(fake) == []


def test_on_7_11_0_an_aws_create_reads_no_availability(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    listed(fake)
    before_create(fake, version="7.11.0")

    result = run_module(frozen_bridge, TASK, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert AVAILABILITY not in " ".join(sent(fake))


def test_the_aws_license_rule_holds_whatever_bucket_the_options_name(fake_api, run_module):
    """The AWS options make an AWS Frozen create, which Qumulo Core refuses itself on an Azure cluster."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake, "OFF")

    result = run_module(frozen_bridge, {**TASK, "bucket_uri": CONTAINER}, check_mode=True)

    failed_with(result, "a Frozen bridge on AWS needs a license that permits READ_WRITE bridges; the license of qumulo.example.com permits OFF")


# The refusals before any request (FR-005, FR-043)

PARTIAL = "bucket_uri, notification_queue_url and archive_class go together: give all three for a Frozen bridge on AWS"


@pytest.mark.parametrize(
    ("task", "message"),
    [
        ({"notification_queue_url": None, "archive_class": None}, PARTIAL),
        ({"bucket_uri": None, "archive_class": None}, PARTIAL),
        ({"bucket_uri": None, "notification_queue_url": None}, PARTIAL),
        ({"archive_class": None}, PARTIAL),
        ({"notification_queue_url": None}, PARTIAL),
        ({"bucket_uri": None}, PARTIAL),
        (
            {"bucket_uri": "https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/?X-Amz-Signature=abc"},
            "bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it",
        ),
        (
            {"bucket_uri": "https://user:pass@ansible-demo-frozen.s3.us-east-1.amazonaws.com/"},
            "bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it",
        ),
        (
            {"bucket_uri": "https://S3.us-east-1.amazonaws.com/b/"},
            "bucket_uri 'https://s3.us-east-1.amazonaws.com/b/' must name only the bucket, since a Frozen bridge covers its whole bucket",
        ),
        (
            {"bucket_uri": "https://S3.us-east-1.amazonaws.com/b/archive/"},
            "bucket_uri 'https://s3.us-east-1.amazonaws.com/b/archive/' must name only the bucket, since a Frozen bridge covers its whole bucket",
        ),
        (
            {"bucket_uri": "https://Ansible-Demo-Frozen.s3.us-east-1.amazonaws.com/Archive/"},
            (
                "bucket_uri 'https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/Archive/' must name only the bucket, since a Frozen bridge covers "
                "its whole bucket"
            ),
        ),
        (
            {"notification_queue_url": "https://sqs.us-west-2.amazonaws.com/123456789012/ansible-demo-frozen"},
            (
                "notification_queue_url is in region us-west-2, but bucket_uri is in region us-east-1; SQS delivers a bucket's events only "
                "to a queue in the bucket's region"
            ),
        ),
    ],
    ids=[
        "the bucket alone",
        "the queue alone",
        "the class alone",
        "no class",
        "no queue",
        "no bucket",
        "query",
        "user name",
        "slash after a path-style bucket",
        "path after a path-style bucket",
        "path after a virtual-hosted host",
        "queue in another region",
    ],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_request_qumulo_core_would_refuse_is_refused_before_any_request(fake_api, run_module, task, message, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_bridge, {k: v for k, v in {**TASK, **task}.items() if v is not None}, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []
    assert "pass@" not in json.dumps(result)


@pytest.mark.parametrize(
    ("task", "message"),
    [
        (
            {"bucket_uri": "https://user@ansible-demo-frozen.s3.us-east-1.amazonaws.com/archive/"},
            "bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it",
        ),
        (
            {
                "bucket_uri": "https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/archive/",
                "notification_queue_url": "https://sqs.us-west-2.amazonaws.com/123456789012/ansible-demo-frozen",
            },
            (
                "bucket_uri 'https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/archive/' must name only the bucket, since a Frozen bridge "
                "covers its whole bucket"
            ),
        ),
        (
            {"bucket_uri": "https://user@ansible-demo-frozen.s3.us-east-1.amazonaws.com/", "archive_class": None},
            "bucket_uri, notification_queue_url and archive_class go together: give all three for a Frozen bridge on AWS",
        ),
    ],
    ids=["a user name before a path", "a path before a queue in another region", "a partial set before a user name"],
)
def test_of_two_faults_the_refusal_names_the_one_checked_first(fake_api, run_module, task, message):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_bridge, {k: v for k, v in {**TASK, **task}.items() if v is not None})

    failed_with(result, message)
    assert sent(fake) == []


def test_absent_ignores_every_option_but_allow_data_loss(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    fake.expect("DELETE", FROZEN_DELETE, status=204)

    result = run_module(frozen_bridge, {**ABSENT, "archive_class": "DEEP_ARCHIVE", "bucket_uri": "memory://x"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_archive_class_takes_only_qumulo_core_s_classes(fake_api, run_module):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_bridge, {**TASK, "archive_class": "STANDARD"})

    assert result["failed"] is True
    assert "value of archive_class must be one of: GLACIER, DEEP_ARCHIVE, got: STANDARD" in result["msg"]
    assert fake.log == []


# The create on AWS (FR-043, FR-044, FR-048, FR-049)


def test_an_aws_create_sends_the_bridge_settles_and_returns_it_from_both_lists(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, body=aws_body(), status=201, response=frozen())
    settled(fake)

    result = run_module(frozen_bridge, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["frozen_bridge"] == AWS_SHAPE
    assert result["frozen_bridge"]["provider"] == "AWS"
    assert result["frozen_bridge"]["restore_days_max"] == 365
    assert result["diff"] == {"before": {}, "after": AWS_SHAPE}
    assert "notes" not in result


def test_check_mode_predicts_an_aws_create_with_no_filesystem_uuid_and_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)

    result = run_module(frozen_bridge, TASK, check_mode=True, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    declared = {**AWS_SHAPE, "filesystem_uuid": None, "restore_days_max": None}
    assert result["diff"] == {"before": {}, "after": declared}
    assert result["frozen_bridge"] == declared
    assert writes(fake) == []


def test_a_second_run_of_the_create_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)

    result = run_module(frozen_bridge, TASK, diff=True)

    assert result["changed"] is False
    assert result["diff"]["before"] == result["diff"]["after"] == AWS_SHAPE
    assert writes(fake) == []


def test_allow_archived_metadata_changes_is_sent_as_given(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, body=aws_body(allow_archived_metadata_changes=True), status=201, response=frozen(allow_archived_metadata_changes=True))
    settled(fake, portal(allow_archived_metadata_changes=True), frozen(allow_archived_metadata_changes=True))

    result = run_module(frozen_bridge, {**TASK, "allow_archived_metadata_changes": True})

    assert not result.get("failed"), result.get("msg")
    assert result["frozen_bridge"]["allow_archived_metadata_changes"] is True


def test_the_join_takes_the_bucket_and_queue_from_the_object_portal_list_and_the_rest_from_the_frozen_list(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    elsewhere_portal = portal(filesystem_uuid=OTHER_UUID, mount_path="/older", bucket_uri="https://older.s3.us-east-1.amazonaws.com/")
    elsewhere_frozen = frozen(filesystem_uuid=OTHER_UUID, mount_path="/older", archive_class="DEEP_ARCHIVE")
    listed(fake, portal(), elsewhere_portal)
    frozen_listed(fake, elsewhere_frozen, frozen())

    result = run_module(frozen_bridge, TASK)

    assert result["changed"] is False
    assert result["frozen_bridge"] == AWS_SHAPE


def test_a_settle_that_finds_another_field_fails_with_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=201, response=frozen())
    listed(fake, portal())
    frozen_listed(fake, frozen(archive_class="DEEP_ARCHIVE"))

    result = run_module(frozen_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert "the bridge at /archive did not converge on archive_class" in result["msg"]


def test_a_response_field_outside_the_fixed_keys_never_reaches_the_result_or_the_diff(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    leaky_portal = portal(secret_access_key="wJalrXUtnFEMI-example", access_key_id="AKIA-example")
    leaky_frozen = frozen(sas_token="sv=example")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=201, response=leaky_frozen)
    settled(fake, leaky_portal, leaky_frozen)

    result = run_module(frozen_bridge, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert set(result["frozen_bridge"]) == set(AWS_SHAPE)
    assert "example" not in json.dumps(result)


@pytest.mark.parametrize("request_timeout", [60, 600])
@pytest.mark.parametrize("allow_data_loss", [False, True], ids=["the Frozen route", "the forced delete"])
def test_the_create_and_the_delete_alone_carry_the_long_request_timeout(fake_api, run_module, request_timeout, allow_data_loss):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=201, response=frozen())
    settled(fake)
    at_path(fake)
    if allow_data_loss:
        fake.expect("GET", AGGREGATES, response=aggregates())
        fake.expect("GET", jobs_page(), response=page())
        fake.expect("GET", deletes_page(), response=page())
        fake.expect("DELETE", FORCED_DELETE)
    else:
        holds_nothing(fake)
        fake.expect("DELETE", FROZEN_DELETE, status=204)

    created = run_module(frozen_bridge, {**TASK, "request_timeout": request_timeout})
    deleted = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": allow_data_loss, "request_timeout": request_timeout})

    assert not created.get("failed") and not deleted.get("failed"), (created.get("msg"), deleted.get("msg"))
    long_wait = max(request_timeout, 300)
    assert [(e.method, e.timeout) for e in fake.log if e.method != "GET" and not e.background] == [("POST", long_wait), ("DELETE", long_wait)]
    assert {e.timeout for e in fake.log if e.method == "GET"} == {None}


# The mount path and the bucket (FR-025, FR-043)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_something_already_at_the_path_is_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake)
    protection(fake)
    availability(fake)
    directory_at(fake, PATH)

    result = run_module(frozen_bridge, TASK, check_mode=check_mode)

    failed_with(result, "/archive already exists and is not a bridge; a bridge's create makes its directory, so give a path where nothing exists")
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_path_inside_another_bridge_is_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, portal(mount_path="/old", filesystem_uuid=OTHER_UUID, bucket_uri="https://other.s3.us-east-1.amazonaws.com/"))

    result = run_module(frozen_bridge, {**TASK, "mount_path": "/old/archive"}, check_mode=check_mode)

    failed_with(result, "/old/archive lies inside the bridge at /old; a bridge cannot be mounted inside another")
    assert writes(fake) == []


def test_a_missing_parent_is_a_note_in_check_mode_and_a_refusal_in_a_real_run(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    task = {**TASK, "mount_path": "/projects/archive"}
    for _run in ("check mode", "real"):
        listed(fake)
        protection(fake)
        availability(fake)
        nothing_at(fake, "/projects/archive")
        nothing_at(fake, "/projects")

    checked = run_module(frozen_bridge, task, check_mode=True)
    refused = run_module(frozen_bridge, task)

    assert checked["changed"] is True
    assert checked["notes"] == ["the parent /projects of mount_path does not exist yet; an earlier task must create it before this one runs"]
    failed_with(refused, "the parent /projects of mount_path does not exist; create it first, for example with qumulo.cluster.directory")
    assert writes(fake) == []


USED = "bucket_uri {uri} is already used by the bridge at {other}; a Frozen bridge covers its whole bucket"


@pytest.mark.parametrize(
    ("task", "existing"),
    [
        ({}, portal(mount_path="/other", filesystem_uuid=OTHER_UUID)),
        ({}, portal(mount_path="/other", filesystem_uuid=OTHER_UUID, protocol_access="READ_ONLY", key_prefix="results/", notification_queue_url=None)),
        ({"bucket_uri": "https://s3.eu-west-1.amazonaws.com/ansible-demo-frozen"}, portal(mount_path="/other", filesystem_uuid=OTHER_UUID)),
    ],
    ids=["a Frozen bridge", "a READ_ONLY bridge over a prefix", "another region's endpoint"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_bucket_any_bridge_uses_at_another_path_is_refused(fake_api, run_module, task, existing, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, existing)
    wanted = {**TASK, **task}
    if "eu-west-1" in wanted["bucket_uri"]:
        wanted["notification_queue_url"] = "https://sqs.eu-west-1.amazonaws.com/123456789012/ansible-demo-frozen"

    result = run_module(frozen_bridge, wanted, check_mode=check_mode)

    failed_with(result, USED.format(uri=wanted["bucket_uri"], other="/other"))
    assert writes(fake) == []


def test_another_bucket_at_another_path_is_no_obstacle(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, portal(mount_path="/other", filesystem_uuid=OTHER_UUID, bucket_uri="https://other.s3.us-east-1.amazonaws.com/"))
    before_create(fake)

    result = run_module(frozen_bridge, TASK, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


# A bridge as declared (FR-022, FR-041, FR-042, FR-054)


def changed_field(field, stored, declared):
    shown = [f"'{value}'" if value is not None else "(none)" for value in (stored, declared)]
    return f"{field} {shown[0]}, and the task gives {shown[1]}"


@pytest.mark.parametrize(
    ("task", "existing_portal", "existing_frozen", "field", "stored", "declared"),
    [
        ({"archive_class": "DEEP_ARCHIVE"}, portal(), frozen(), "archive_class", "GLACIER", "DEEP_ARCHIVE"),
        (
            {"bucket_uri": "https://other.s3.us-east-1.amazonaws.com/"},
            portal(),
            frozen(),
            "bucket_uri",
            STORED_URI,
            "https://other.s3.us-east-1.amazonaws.com/",
        ),
        (
            {"notification_queue_url": "https://sqs.us-east-1.amazonaws.com/123456789012/other"},
            portal(),
            frozen(),
            "notification_queue_url",
            QUEUE,
            "https://sqs.us-east-1.amazonaws.com/123456789012/other",
        ),
        ({"allow_archived_metadata_changes": True}, portal(), frozen(), "allow_archived_metadata_changes", "false", "true"),
    ],
    ids=["archive class", "bucket", "queue", "archived metadata changes"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_each_field_that_differs_is_refused_naming_both_values(
    fake_api, run_module, task, existing_portal, existing_frozen, field, stored, declared, check_mode
):
    fake = fake_api(version="7.11.1")
    at_path(fake, existing_portal, existing_frozen)

    result = run_module(frozen_bridge, {**TASK, **task}, check_mode=check_mode)

    failed_with(result, f"the bridge at {PATH} was created with {changed_field(field, stored, declared)}; {FIXED}")
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_several_fields_that_differ_are_named_in_option_order(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    at_path(fake)

    result = run_module(frozen_bridge, {**TASK, "allow_archived_metadata_changes": True, "archive_class": "DEEP_ARCHIVE"}, check_mode=check_mode)

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('archive_class', 'GLACIER', 'DEEP_ARCHIVE')}; "
        f"{changed_field('allow_archived_metadata_changes', 'false', 'true')}; {FIXED}",
    )


def test_the_same_bucket_spelled_another_way_is_refused_naming_the_cluster_s_spelling(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    path_style = "https://s3.us-east-1.amazonaws.com/ansible-demo-frozen"

    result = run_module(frozen_bridge, {**TASK, "bucket_uri": path_style})

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('bucket_uri', STORED_URI, path_style)}; "
        f"give bucket_uri as the cluster spells it, '{STORED_URI}'; {FIXED}",
    )


def test_a_uri_that_differs_only_in_its_folded_case_and_slash_is_the_same_bridge(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)

    result = run_module(frozen_bridge, {**TASK, "bucket_uri": "HTTPS://Ansible-Demo-Frozen.S3.US-EAST-1.amazonaws.com"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_an_aws_bridge_is_refused_to_a_task_without_the_aws_options_naming_each(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    at_path(fake)

    result = run_module(frozen_bridge, AZURE_TASK, check_mode=check_mode)

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('bucket_uri', STORED_URI, None)}; "
        f"{changed_field('notification_queue_url', QUEUE, None)}; {changed_field('archive_class', 'GLACIER', None)}; {FIXED}",
    )
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_the_aws_options_against_an_azure_bridge_are_refused_as_fields_the_bridge_holds_none_of(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    at_path(fake, portal_on_azure(), frozen_on_azure())

    result = run_module(frozen_bridge, TASK, check_mode=check_mode)

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('bucket_uri', None, TASK['bucket_uri'])}; "
        f"{changed_field('notification_queue_url', None, QUEUE)}; {changed_field('archive_class', None, 'GLACIER')}; {FIXED}",
    )
    assert writes(fake) == []


def test_an_azure_bridge_matches_a_task_without_the_aws_options_and_returns_its_container(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake, portal_on_azure(), frozen_on_azure())

    result = run_module(frozen_bridge, AZURE_TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["frozen_bridge"] == AZURE_SHAPE
    assert result["frozen_bridge"]["bucket_uri"] == CONTAINER
    assert (result["frozen_bridge"]["notification_queue_url"], result["frozen_bridge"]["archive_class"], result["frozen_bridge"]["restore_days_max"]) == (
        None,
        None,
        None,
    )
    assert "cluster-vault" not in json.dumps(result)
    assert writes(fake) == []


@pytest.mark.parametrize("state", ["present", "absent"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_bridge_that_is_not_frozen_at_the_path_is_refused_with_nothing_sent(fake_api, run_module, state, check_mode):
    fake = fake_api(version="7.11.1")
    listed(fake, portal(protocol_access="READ_WRITE_EXPORT", key_prefix="results/"))

    result = run_module(frozen_bridge, {**TASK, "state": state, "allow_data_loss": True}, check_mode=check_mode)

    failed_with(result, f"the bridge at {PATH} is not a Frozen bridge (protocol_access READ_WRITE_EXPORT); manage it with qumulo.cluster.object_portal_bridge")
    assert sent(fake) == [f"GET {BRIDGES}"]


# The create without the AWS options (FR-051 to FR-053)

AZURE_BODY = {"mount_path": PATH, "allow_archived_metadata_changes": False}


def test_a_create_without_the_aws_options_sends_the_path_and_the_metadata_flag_alone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, aws=False)
    fake.expect("POST", FROZEN, body=AZURE_BODY, status=201, response=frozen_on_azure())
    settled(fake, portal_on_azure(), frozen_on_azure())

    result = run_module(frozen_bridge, AZURE_TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["frozen_bridge"] == AZURE_SHAPE
    assert result["diff"]["after"] == AZURE_SHAPE
    assert AVAILABILITY not in " ".join(sent(fake))


@pytest.mark.parametrize(
    ("version", "reported"),
    [("7.11.0", None), ("7.11.1", {}), ("7.11.2", {"frozen": True})],
    ids=["7.11.0, no availability route", "7.11.1, frozen absent", "7.11.2, frozen true"],
)
def test_check_mode_predicts_a_create_without_the_aws_options_and_notes_what_it_cannot_see(fake_api, run_module, version, reported):
    fake = fake_api(version=version)
    listed(fake)
    protection(fake)
    if reported is not None:
        availability(fake, **reported)
    free_path(fake)

    result = run_module(frozen_bridge, AZURE_TASK, check_mode=True, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    declared = {**AZURE_SHAPE, "bucket_uri": None, "filesystem_uuid": None}
    assert result["diff"] == {"before": {}, "after": declared}
    note = "check mode cannot see whether Qumulo Core will accept a Frozen bridge on this cluster; a real run reports Qumulo Core's refusal"
    assert result["notes"] == [note]
    assert writes(fake) == []


def test_check_mode_fails_a_create_without_the_aws_options_when_the_availability_reports_frozen_false(fake_api, run_module):
    fake = fake_api(version="7.11.2")
    listed(fake)
    protection(fake)
    availability(fake, "OFF", frozen=False)

    result = run_module(frozen_bridge, AZURE_TASK, check_mode=True)

    failed_with(
        result,
        "Qumulo Core would refuse this create: bridge availability on qumulo.example.com reports frozen false. For a Frozen bridge on AWS give "
        "bucket_uri, notification_queue_url and archive_class",
    )
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("status", "refusal"),
    [
        (
            404,
            {
                "error_class": "object_bridges_api_not_available_error",
                "description": "Frozen bridges need a Qumulo-managed Azure cluster or an object-backed cluster on AWS",
            },
        ),
        (400, {"error_class": "object_bridges_api_bad_request_error", "description": "A Frozen bridge on AWS needs bucket_uri"}),
        (
            409,
            {
                "error_class": "frozen_no_bucket_available_error",
                "description": "This cluster has no storage ready for another Frozen bridge. Contact Qumulo to prepare some.",
            },
        ),
        (
            503,
            {
                "error_class": "frozen_bucket_unusable_error",
                "description": "The storage set aside for Frozen bridges can't be used right now. Contact Qumulo.",
            },
        ),
    ],
    ids=["not available", "an AWS cluster", "no storage ready", "storage unusable"],
)
def test_qumulo_core_s_refusal_of_a_create_without_the_aws_options_reaches_the_task_unchanged(fake_api, run_module, status, refusal):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, aws=False)
    fake.expect("POST", FROZEN, body=AZURE_BODY, status=status, response=refusal)

    result = run_module(frozen_bridge, AZURE_TASK)

    assert result["failed"] is True
    assert f"HTTP {status} {refusal['error_class']}: {refusal['description']}" in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_a_frozen_bridge_deleted_before_its_create_returned_is_a_change_that_fails(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, aws=False)
    gone = {"error_class": "object_bridges_api_conflict_error", "description": "The bridge this request created has since been deleted."}
    fake.expect("POST", FROZEN, body=AZURE_BODY, status=409, response=gone)

    result = run_module(frozen_bridge, AZURE_TASK)

    assert result["failed"] is True
    assert "HTTP 409 object_bridges_api_conflict_error: The bridge this request created has since been deleted." in result["msg"]
    assert result["changed"] is True
    assert result["notes"] == ["a Frozen bridge was created at /archive and deleted before the create returned"]
    assert len(writes(fake)) == 1


def test_an_overlap_conflict_on_an_aws_create_is_qumulo_core_s_refusal_and_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    overlap = {"error_class": "object_bridges_api_conflict_error", "description": "Bridge 2c6a0b1e overlaps this bucket"}
    fake.expect("POST", FROZEN, status=409, response=overlap)

    result = run_module(frozen_bridge, TASK)

    assert result["failed"] is True
    assert "Bridge 2c6a0b1e overlaps this bucket" in result["msg"]
    assert result.get("changed", False) is False
    assert "notes" not in result


# The provisioning answer and a lost create (FR-007, FR-027, FR-044)


DEADLINE = {
    "error_class": "object_bridges_api_provisioning_in_progress_error",
    "description": "The Frozen bridge create ran out of time before it committed; retry the request",
}
# The two answers Qumulo Core gives a create that did not commit, with one class.
NOT_COMMITTED = [PROVISIONING, DEADLINE]
RESENT = (
    "Qumulo Core answered that the create did not commit, as storage for bridges was not ready or the create ran out of time, so "
    "the create waited and was sent again {times}"
)
ANOTHER_CLIENT = (
    "another client made the bridge at /archive while the create waited to be sent again after Qumulo Core's answer; this task did not send the create again"
)
PROBES = (
    "the create was sent {times}; each send may have written one probe object at the archive class, which AWS bills for the class's "
    "minimum storage duration; running the task again sends the create again"
)


def slow_posts(monkeypatch, fake, clock, seconds):
    """Each create takes seconds of the fake clock before Qumulo Core answers it, as one cut off by its deadline does."""

    def transport(params):
        sender = fake.transport(params)

        def send(method, url, data, headers, timeout=None):
            if method == "POST" and urlsplit(url).path == FROZEN:
                clock.now += seconds
            return sender(method, url, data, headers, timeout=timeout)

        return send

    monkeypatch.setattr(client, "UrlsTransport", transport)


def test_a_provisioning_answer_is_read_back_and_the_create_sent_again(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, body=aws_body(), status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", FROZEN, body=aws_body(), status=201, response=frozen())
    settled(fake)

    result = run_module(frozen_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert len(writes(fake)) == 2
    assert [s for s in fake_clock.sleeps if s >= 5] == [5]
    assert result["notes"] == [RESENT.format(times="1 time")]


def test_a_matching_frozen_bridge_another_client_made_during_the_wait_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=PROVISIONING)
    at_path(fake)

    result = run_module(frozen_bridge, TASK, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["frozen_bridge"] == AWS_SHAPE
    assert result["diff"]["before"] == result["diff"]["after"] == AWS_SHAPE
    assert ANOTHER_CLIENT in result["notes"]
    assert len(writes(fake)) == 1


def test_a_bridge_another_client_made_on_the_bucket_during_the_wait_holds_the_create_back(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=PROVISIONING)
    listed(fake, portal(mount_path="/elsewhere", filesystem_uuid=OTHER_UUID))

    result = run_module(frozen_bridge, TASK)

    failed_with(result, USED.format(uri=TASK["bucket_uri"], other="/elsewhere"))
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


@pytest.mark.parametrize(
    ("found_portal", "found_frozen", "field", "stored", "declared"),
    [
        (portal(), frozen(archive_class="DEEP_ARCHIVE"), "archive_class", "DEEP_ARCHIVE", "GLACIER"),
        (portal(allow_archived_metadata_changes=True), frozen(allow_archived_metadata_changes=True), "allow_archived_metadata_changes", "true", "false"),
    ],
    ids=["another archive class", "archived metadata changes allowed"],
)
def test_a_differing_frozen_bridge_another_client_made_during_the_wait_is_refused_with_no_change(
    fake_api, run_module, found_portal, found_frozen, field, stored, declared
):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=PROVISIONING)
    at_path(fake, found_portal, found_frozen)

    result = run_module(frozen_bridge, TASK)

    failed_with(result, f"the bridge at {PATH} was created with {changed_field(field, stored, declared)}; {FIXED}")
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_an_azure_frozen_bridge_another_client_made_during_the_wait_is_refused_naming_the_aws_options(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=PROVISIONING)
    at_path(fake, portal_on_azure(), frozen_on_azure())

    result = run_module(frozen_bridge, TASK)

    failed_with(
        result,
        f"the bridge at {PATH} was created with {changed_field('bucket_uri', None, TASK['bucket_uri'])}; "
        f"{changed_field('notification_queue_url', None, QUEUE)}; {changed_field('archive_class', None, 'GLACIER')}; {FIXED}",
    )
    assert result.get("changed", False) is False


@pytest.mark.parametrize("answers", [[PROVISIONING, PROVISIONING], [DEADLINE, DEADLINE], [PROVISIONING, DEADLINE]], ids=["storage", "deadline", "both"])
def test_an_aws_create_is_sent_at_most_twice_whatever_retry_timeout_allows(fake_api, run_module, fake_clock, answers):
    """Each send of an AWS Frozen create that passes Qumulo Core's checks writes a billed probe object at the archive class."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, body=aws_body(), status=503, response=answers[0])
    listed(fake)
    fake.expect("POST", FROZEN, body=aws_body(), status=503, response=answers[1])

    result = run_module(frozen_bridge, {**TASK, "retry_timeout": 900})

    assert result["failed"] is True
    assert result["msg"].endswith(f"HTTP 503 object_bridges_api_provisioning_in_progress_error: {answers[1]['description']}")
    assert result.get("changed", False) is False
    assert result["notes"] == [PROBES.format(times="2 times")]
    assert len(writes(fake)) == 2


def test_an_aws_create_cut_off_by_its_deadline_twice_is_sent_twice_and_fails_with_qumulo_core_s_message(fake_api, run_module, fake_clock, monkeypatch):
    """Qumulo Core answers an AWS Frozen create 180 seconds after it starts handling it when the create ran out of time."""
    fake = fake_api(version="7.11.1")
    slow_posts(monkeypatch, fake, fake_clock, 180)
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=DEADLINE)
    listed(fake)
    fake.expect("POST", FROZEN, status=503, response=DEADLINE)

    result = run_module(frozen_bridge, TASK)

    assert result["failed"] is True
    assert result["msg"].endswith(f"HTTP 503 object_bridges_api_provisioning_in_progress_error: {DEADLINE['description']}")
    assert result.get("changed", False) is False
    assert result["notes"] == [PROBES.format(times="2 times")]
    assert len(writes(fake)) == 2
    assert fake_clock.now == 365


def test_an_aws_create_whose_retry_timeout_ends_after_one_send_notes_the_one_probe(fake_api, run_module, fake_clock, monkeypatch):
    fake = fake_api(version="7.11.1")
    slow_posts(monkeypatch, fake, fake_clock, 180)
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=DEADLINE)

    result = run_module(frozen_bridge, {**TASK, "retry_timeout": 120})

    assert result["failed"] is True
    assert "retry_timeout (120s) ended after 1 send" in result["msg"]
    assert "1 sends" not in result["msg"]
    assert result.get("changed", False) is False
    assert result["notes"] == [PROBES.format(times="1 time")]
    assert len(writes(fake)) == 1


def test_a_create_without_the_aws_options_is_resent_while_retry_timeout_allows_counting_the_time_each_send_takes(fake_api, run_module, fake_clock, monkeypatch):
    """No probe object is billed for it, so the general rule holds: the sends go on until the next wait would pass retry_timeout,
    counted from the first send with the time each request took."""
    fake = fake_api(version="7.11.1")
    slow_posts(monkeypatch, fake, fake_clock, 180)
    listed(fake)
    before_create(fake, aws=False)
    fake.expect("POST", FROZEN, body=AZURE_BODY, status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", FROZEN, body=AZURE_BODY, status=503, response=PROVISIONING)

    result = run_module(frozen_bridge, AZURE_TASK)

    assert result["failed"] is True
    assert "retry_timeout (300s) ended after 2 sends" in result["msg"]
    assert result.get("changed", False) is False
    assert "notes" not in result
    assert len(writes(fake)) == 2


def test_a_create_without_the_aws_options_is_sent_more_than_twice(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, aws=False)
    for _send in range(3):
        fake.expect("POST", FROZEN, body=AZURE_BODY, status=503, response=PROVISIONING)
        listed(fake)
    fake.expect("POST", FROZEN, body=AZURE_BODY, status=201, response=frozen_on_azure())
    settled(fake, portal_on_azure(), frozen_on_azure())

    result = run_module(frozen_bridge, AZURE_TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == [RESENT.format(times="3 times")]
    assert len(writes(fake)) == 4


def test_a_frozen_bridge_made_and_deleted_by_another_client_during_the_wait_stops_the_create(fake_api, run_module):
    """The object portal list shows it at the path and the Frozen list, read after it, no longer does: it was deleted between
    the two reads. Nothing shows whether it matched the task, so the create is not sent again."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, status=503, response=PROVISIONING)
    listed(fake, portal())
    frozen_listed(fake)

    result = run_module(frozen_bridge, TASK)

    failed_with(
        result,
        "another client made a Frozen bridge at /archive while the create waited to be sent again after Qumulo Core's answer, and it was "
        "deleted before this task could read it; this task did not send the create again. Run the task again",
    )
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


LOST_AWS = (
    "the create's answer was lost, and no Frozen bridge appeared at /archive within 240 seconds; Qumulo Core gives up on an AWS Frozen create "
    "180 seconds after it starts handling it, so none was likely made. Its checks may have written and removed a probe object in the bucket. "
    "Run the task again: it reads the list first, and a new create bills one more probe object"
)


@pytest.mark.parametrize("lost", [LOST, TimeoutError("timed out")], ids=["connection reset", "request timeout"])
def test_a_lost_aws_create_with_no_bridge_after_240_seconds_is_no_change_whatever_retry_timeout_says(fake_api, run_module, fake_clock, lost):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, body=aws_body(), raises=lost)
    for _read in range(49):  # every 5 seconds from the loss to 240 seconds after it
        listed(fake)

    result = run_module(frozen_bridge, {**TASK, "retry_timeout": 20})

    failed_with(result, LOST_AWS)
    assert result.get("changed", False) is False
    assert "maybe_applied" not in result
    assert "notes" not in result
    assert len(writes(fake)) == 1
    assert sum(fake_clock.sleeps[-48:]) == 240


def test_a_lost_aws_create_after_a_not_committed_answer_counts_both_sends(fake_api, run_module, fake_clock):
    """The first send may have written a probe object before Qumulo Core's answer, and the second before its answer was lost."""
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, body=aws_body(), status=503, response=PROVISIONING)
    listed(fake)
    fake.expect("POST", FROZEN, body=aws_body(), raises=LOST)
    for _read in range(49):  # every 5 seconds from the loss to 240 seconds after it
        listed(fake)

    result = run_module(frozen_bridge, TASK)

    failed_with(result, LOST_AWS)
    assert result.get("changed", False) is False
    assert result["notes"] == [PROBES.format(times="2 times")]
    assert len(writes(fake)) == 2


def test_a_lost_aws_create_that_the_poll_finds_matching_is_changed_and_reconciled(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, raises=LOST)
    listed(fake)
    listed(fake, portal())
    settled(fake)

    result = run_module(frozen_bridge, TASK)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert len(writes(fake)) == 1


def test_a_lost_aws_create_that_the_poll_finds_differing_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, raises=LOST)
    listed(fake, portal())
    at_path(fake, portal(), frozen(archive_class="DEEP_ARCHIVE"))

    result = run_module(frozen_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "archive_class" in result["msg"]
    assert len(writes(fake)) == 1


def test_a_lost_aws_create_whose_poll_read_fails_is_changed_and_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake)
    fake.expect("POST", FROZEN, raises=LOST)
    fake.expect("GET", BRIDGES, status=500, response={"error_class": "internal_error", "description": "boom"})

    result = run_module(frozen_bridge, TASK)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "reading back failed" in result["msg"]
    assert len(writes(fake)) == 1


def test_a_lost_create_without_the_aws_options_fails_as_maybe_applied_after_retry_timeout(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    listed(fake)
    before_create(fake, aws=False)
    fake.expect("POST", FROZEN, body=AZURE_BODY, raises=LOST)
    for _read in range(5):  # at 0, 5, 10, 15 and 20 seconds after the loss
        listed(fake)

    result = run_module(frozen_bridge, {**AZURE_TASK, "retry_timeout": 20})

    failed_with(
        result,
        "the create's answer was lost and no bridge has appeared at /archive within retry_timeout; Qumulo Core may still be creating it. Run "
        "the task again: it reads first and never creates a second bridge",
    )
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert len(writes(fake)) == 1


# The delete without allow_data_loss (FR-046)


def test_an_empty_bridge_is_deleted_through_the_frozen_route_noting_the_pause(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    fake.expect("DELETE", FROZEN_DELETE, status=204)

    result = run_module(frozen_bridge, ABSENT, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["frozen_bridge"] == {}
    assert result["notes"] == [PAUSED]
    assert result["diff"] == {"before": AWS_SHAPE, "after": {}}
    assert [e.path for e in writes(fake)] == [FROZEN_DELETE]


def test_check_mode_predicts_the_delete_of_an_empty_bridge_and_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)

    result = run_module(frozen_bridge, ABSENT, check_mode=True, diff=True)

    assert result["changed"] is True
    assert result["diff"] == {"before": AWS_SHAPE, "after": {}}
    assert writes(fake) == []


def test_no_bridge_at_the_path_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, portal(mount_path="/other", filesystem_uuid=OTHER_UUID))

    result = run_module(frozen_bridge, ABSENT)

    assert result["changed"] is False
    assert result["frozen_bridge"] == {}
    assert sent(fake) == [f"GET {BRIDGES}"]


def test_a_frozen_bridge_the_frozen_list_no_longer_holds_was_deleted_between_the_reads(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    listed(fake, portal())
    frozen_listed(fake)

    result = run_module(frozen_bridge, ABSENT)

    assert result["changed"] is False
    assert writes(fake) == []


DELETE_RUNNING = (
    "Frozen delete 7 is in progress on /archive; wait for it to finish (qumulo.cluster.bridge_info with gather_subset frozen_deletes) and run "
    "this task again, then again until the cluster has removed the deleted files' data, which usually takes up to a few hours; or set allow_data_loss=true "
    "to delete the bridge now, which leaves in the bucket the objects of every file not yet removed from it, and loses every file still on "
    "the bridge, with the data of those not yet frozen and the attributes of the frozen ones"
)
JOB_RUNNING = (
    "{kind} job {id} is in progress on /archive; wait for it to finish (qumulo.cluster.bridge_info with gather_subset frozen_jobs), or "
    "cancel it with qumulo.cluster.frozen_job state=canceled and wait for it to stop, and run this task again; or set allow_data_loss=true to "
    "delete the bridge anyway, which can leave "
    "objects the job wrote in the bucket, and loses every file still on the bridge, with the data of those not yet frozen and the "
    "attributes of the frozen ones"
)
HOLDS_FILES = (
    "the Frozen bridge at /archive still holds files or folders, and Qumulo Core deletes a Frozen bridge without force only when it is empty. "
    "Either delete them with qumulo.cluster.frozen_delete, wait for the delete to finish and for the cluster to delete their data, which "
    "usually takes up to a few hours, and run this task again; or set allow_data_loss=true to delete the bridge with them, which loses every "
    "file not yet frozen and the owners, permissions and other attributes of the frozen ones, and leaves the frozen files' objects in the "
    "bucket, still billed, where no new bridge can take them back"
)


def deletes_then(fake, *found):
    fake.expect("GET", deletes_page(), response=page(*found))


def jobs_then(fake, *found):
    fake.expect("GET", jobs_page(), response=page(*found))


@pytest.mark.parametrize(
    ("reads", "message"),
    [
        (lambda fake: deletes_then(fake, frozen_delete("7")), DELETE_RUNNING),
        (lambda fake: (deletes_then(fake), jobs_then(fake, job("4"))), JOB_RUNNING.format(kind="Freeze", id="4")),
        (lambda fake: (deletes_then(fake), jobs_then(fake, job("5", kind="THAW"))), JOB_RUNNING.format(kind="Thaw", id="5")),
        (
            lambda fake: (
                deletes_then(fake),
                fake.expect("GET", jobs_page(), response=page(following=jobs_page("state=IN_PROGRESS&limit=100&after=3"))),
                fake.expect("GET", jobs_page("state=IN_PROGRESS&limit=100&after=3"), response=page(job("6"))),
            ),
            JOB_RUNNING.format(kind="Freeze", id="6"),
        ),
        (
            lambda fake: (deletes_then(fake), jobs_then(fake), fake.expect("GET", ENTRY, response={"files": [folder()], "paging": {"next": None}})),
            HOLDS_FILES,
        ),
    ],
    ids=["a running Frozen delete", "a running freeze", "a running thaw", "a running job on a later page", "an empty folder"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_bridge_that_holds_anything_is_refused_before_the_delete(fake_api, run_module, reads, message, check_mode):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    reads(fake)

    result = run_module(frozen_bridge, ABSENT, check_mode=check_mode)

    failed_with(result, message)
    assert writes(fake) == []


def test_the_refusal_names_the_running_delete_first_whatever_else_holds_the_bridge(fake_api, run_module):
    """A bridge a delete is emptying still holds entries; naming them would lead the user to start a second delete."""
    fake = fake_api(version="7.11.1")
    at_path(fake)
    deletes_then(fake, frozen_delete("7"))

    result = run_module(frozen_bridge, ABSENT)

    failed_with(result, DELETE_RUNNING)
    assert sent(fake) == [f"GET {BRIDGES}", f"GET {FROZEN}", f"GET {deletes_page()}"]


def test_the_refusal_names_a_running_job_before_the_files(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    deletes_then(fake)
    jobs_then(fake, job("4"))

    result = run_module(frozen_bridge, ABSENT)

    failed_with(result, JOB_RUNNING.format(kind="Freeze", id="4"))
    assert ENTRY not in " ".join(sent(fake))


def test_qumulo_core_s_conflict_on_the_frozen_delete_is_passed_on_with_the_ways_out(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    conflict = {
        "error_class": "frozen_api_conflict_error",
        "description": (
            "The cluster is still deleting the data of files deleted from this Frozen bridge, which usually takes up to a few hours. Try "
            "again later, and if this lasts more than a day, contact Qumulo"
        ),
    }
    fake.expect("DELETE", FROZEN_DELETE, status=409, response=conflict)

    result = run_module(frozen_bridge, ABSENT)

    assert result["failed"] is True
    assert f"HTTP 409 frozen_api_conflict_error: {conflict['description']}" in result["msg"]
    assert result["msg"].endswith(
        ". Run the task again later; allow_data_loss=true deletes the bridge now, leaving in the bucket the objects the cluster had not yet "
        "removed, and losing every file still on the bridge, with the data of those not yet frozen and the attributes of the frozen ones"
    )
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


def test_a_frozen_delete_answered_404_reads_as_already_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    fake.expect("DELETE", FROZEN_DELETE, status=404, response={"error_class": "frozen_api_not_found_error", "description": f"No Frozen bridge {UUID}"})
    listed(fake)

    result = run_module(frozen_bridge, ABSENT)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["notes"] == [f"another client deleted the bridge at {PATH} after this task read it"]


@pytest.mark.parametrize("error_class", ["http_not_found_error", "object_bridges_api_not_found_error"])
def test_a_frozen_delete_answered_another_404_fails_with_qumulo_core_s_message(fake_api, run_module, error_class):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    fake.expect("DELETE", FROZEN_DELETE, status=404, response={"error_class": error_class, "description": "not here"})

    result = run_module(frozen_bridge, ABSENT)

    assert result["failed"] is True
    assert f"HTTP 404 {error_class}: not here" in result["msg"]


def test_a_bridge_deleted_between_the_lists_and_the_job_read_is_already_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    fake.expect("GET", deletes_page(), status=404, response={"error_class": "frozen_api_not_found_error", "description": f"No Frozen bridge {UUID}"})
    listed(fake)

    result = run_module(frozen_bridge, ABSENT)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


@pytest.mark.parametrize("allow_data_loss", [False, True], ids=["the entry read", "the aggregates read"])
@pytest.mark.parametrize("error_class", ["fs_no_such_entry_error", "fs_no_such_path_error"])
def test_a_bridge_deleted_before_its_files_read_is_already_gone(fake_api, run_module, allow_data_loss, error_class):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    miss = {"error_class": error_class, "description": "No such entry"}
    if allow_data_loss:
        fake.expect("GET", AGGREGATES, status=404, response=miss)
    else:
        deletes_then(fake)
        jobs_then(fake)
        fake.expect("GET", ENTRY, status=404, response=miss)
    listed(fake)

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": allow_data_loss})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["notes"] == [f"another client deleted the bridge at {PATH} after this task read it"]
    assert writes(fake) == []


def test_a_lost_frozen_delete_that_the_list_shows_gone_is_changed_and_reconciled(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    fake.expect("DELETE", FROZEN_DELETE, raises=LOST)
    listed(fake, portal())
    listed(fake)
    listed(fake)

    result = run_module(frozen_bridge, ABSENT)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == [PAUSED, "write reconciled after a lost connection"]
    assert len(writes(fake)) == 1


def test_a_lost_frozen_delete_still_listed_when_retry_timeout_ends_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    holds_nothing(fake)
    fake.expect("DELETE", FROZEN_DELETE, raises=LOST)
    for _read in range(3):  # at 0, 5 and 10 seconds after the loss
        listed(fake, portal())
    at_path(fake)  # the read that decides

    result = run_module(frozen_bridge, {**ABSENT, "retry_timeout": 10})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "reading back shows the bridge at /archive still exists" in result["msg"]
    assert len(writes(fake)) == 1


# The forced delete with allow_data_loss (FR-047, FR-048)

FORCED = (
    "deleted the Frozen bridge at /archive with force: it held {files} files and {folders} folders ({bytes} bytes in the bucket) by its "
    "aggregates; jobs {jobs} and deletes {deletes} were in progress. The frozen files' objects, and those of files deleted before whose "
    "removal had not finished, stay in the bucket"
)
FORCED_CHECK = (
    "would delete the Frozen bridge at /archive with force: it holds {files} files and {folders} folders ({bytes} bytes in the bucket) "
    "by its aggregates; jobs {jobs} and deletes {deletes} are in progress. The frozen files' objects, and those of files deleted before "
    "whose removal has not finished, would stay in the bucket"
)


def forced_reads(fake, held=None, jobs=(), deletes=()):
    fake.expect("GET", AGGREGATES, response=held or aggregates())
    jobs_then(fake, *jobs)
    deletes_then(fake, *deletes)


@pytest.mark.parametrize(
    ("held", "jobs", "deletes", "counts"),
    [
        (aggregates("3", "2", archived="4096"), (), (), {"files": 3, "folders": 2, "bytes": 4096, "jobs": "none", "deletes": "none"}),
        (aggregates("1", "0"), (job("4"), job("9", kind="THAW")), (), {"files": 1, "folders": 0, "bytes": 0, "jobs": "4, 9", "deletes": "none"}),
        (aggregates("1", "1", archived="10"), (), (frozen_delete("7"),), {"files": 1, "folders": 1, "bytes": 10, "jobs": "none", "deletes": "7"}),
        (aggregates(), (), (), {"files": 0, "folders": 0, "bytes": 0, "jobs": "none", "deletes": "none"}),
    ],
    ids=["holding files", "running jobs", "running a delete", "empty"],
)
def test_allow_data_loss_deletes_through_the_object_portal_route_with_force_whatever_the_bridge_holds(fake_api, run_module, held, jobs, deletes, counts):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    forced_reads(fake, held, jobs, deletes)
    fake.expect("DELETE", FORCED_DELETE)

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == [FORCED.format(**counts), PAUSED]
    assert result["diff"] == {"before": AWS_SHAPE, "after": {}}
    assert [e.path for e in writes(fake)] == [FORCED_DELETE]


def test_check_mode_predicts_the_forced_delete_with_its_counts_and_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    forced_reads(fake, aggregates("2", "1", archived="512"), (job("4"),))

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True}, check_mode=True, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == [FORCED_CHECK.format(files=2, folders=1, bytes=512, jobs="4", deletes="none")]
    assert result["diff"] == {"before": AWS_SHAPE, "after": {}}
    assert writes(fake) == []


def test_the_forced_delete_reads_every_page_of_running_jobs_and_deletes(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    fake.expect("GET", AGGREGATES, response=aggregates())
    following = jobs_page("state=IN_PROGRESS&limit=100&after=4")
    fake.expect("GET", jobs_page(), response=page(job("4"), following=following))
    fake.expect("GET", following, response=page(following=jobs_page("state=IN_PROGRESS&limit=100&after=5")))
    fake.expect("GET", jobs_page("state=IN_PROGRESS&limit=100&after=5"), response=page(job("8")))
    deletes_then(fake)
    fake.expect("DELETE", FORCED_DELETE)

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True})

    assert not result.get("failed"), result.get("msg")
    assert "jobs 4, 8 and deletes none were in progress" in result["notes"][0]


def test_a_forced_delete_answered_404_reads_as_already_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    forced_reads(fake)
    fake.expect("DELETE", FORCED_DELETE, status=404, response={"error_class": "object_bridges_api_not_found_error", "description": f"No bridge {UUID}"})
    listed(fake)

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["notes"] == [f"another client deleted the bridge at {PATH} after this task read it"]


def test_a_forced_delete_answered_the_frozen_route_s_404_fails_with_qumulo_core_s_message(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    forced_reads(fake)
    fake.expect("DELETE", FORCED_DELETE, status=404, response={"error_class": "frozen_api_not_found_error", "description": "not here"})

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True})

    assert result["failed"] is True
    assert "HTTP 404 frozen_api_not_found_error: not here" in result["msg"]


def test_a_lost_forced_delete_that_the_list_shows_gone_is_changed_and_reconciled(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    forced_reads(fake, aggregates("1", "0"))
    fake.expect("DELETE", FORCED_DELETE, raises=LOST)
    listed(fake)
    listed(fake)

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == [
        FORCED.format(files=1, folders=0, bytes=0, jobs="none", deletes="none"),
        PAUSED,
        "write reconciled after a lost connection",
    ]
    assert len(writes(fake)) == 1


def test_a_lost_forced_delete_still_listed_when_retry_timeout_ends_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    at_path(fake)
    forced_reads(fake)
    fake.expect("DELETE", FORCED_DELETE, raises=LOST)
    for _read in range(3):
        listed(fake, portal())
    at_path(fake)

    result = run_module(frozen_bridge, {**ABSENT, "allow_data_loss": True, "retry_timeout": 10})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert "reading back shows the bridge at /archive still exists" in result["msg"]
    assert len(writes(fake)) == 1


def test_allow_data_loss_is_ignored_under_present(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    at_path(fake)

    result = run_module(frozen_bridge, {**TASK, "allow_data_loss": True})

    assert result["changed"] is False
    assert writes(fake) == []
