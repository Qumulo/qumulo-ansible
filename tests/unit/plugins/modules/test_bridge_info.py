# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.bridge_info, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.11.1 returns."""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import bridge_info
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
SUBSETS = ["object_portal_bridges", "frozen_bridges", "availability", "frozen_jobs", "frozen_deletes"]

RO_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e01"
AZURE_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e02"
FROZEN_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e03"
AZURE_FROZEN_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e04"
QUEUE = "https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo-frozen"

RO_BRIDGE = {
    "filesystem_uuid": RO_UUID,
    "mount_path": "/instruments",
    "bucket_uri": "https://ansible-demo.s3.us-east-1.amazonaws.com/",
    "key_prefix": "results/",
    "delimiter": "/",
    "protocol_access": "READ_ONLY",
    "metadata_import": "OFF",
    "allow_archived_metadata_changes": False,
}
AZURE_BRIDGE = {
    "filesystem_uuid": AZURE_UUID,
    "mount_path": "/azure-data",
    "bucket_uri": "https://acct.blob.core.windows.net/bridge",
    "delimiter": "/",
    "key_vault_hostname": "bridge-vault.vault.azure.net",
    "protocol_access": "READ_ONLY",
    "metadata_import": "AUTO",
    "allow_archived_metadata_changes": False,
}
FROZEN_PORTAL = {
    "filesystem_uuid": FROZEN_UUID,
    "mount_path": "/archive",
    "bucket_uri": "https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/",
    "delimiter": "/",
    "notification_queue_url": QUEUE,
    "protocol_access": "FROZEN",
    "metadata_import": "OFF",
    "allow_archived_metadata_changes": False,
}
AZURE_FROZEN_PORTAL = {
    "filesystem_uuid": AZURE_FROZEN_UUID,
    "mount_path": "/cold",
    "bucket_uri": "https://frozenacct.blob.core.windows.net/fz-1",
    "delimiter": "/",
    "key_vault_hostname": "cluster-vault.vault.azure.net",
    "protocol_access": "FROZEN",
    "metadata_import": "OFF",
    "allow_archived_metadata_changes": True,
}
FROZEN = {
    "filesystem_uuid": FROZEN_UUID,
    "mount_path": "/archive",
    "allow_archived_metadata_changes": False,
    "provider": "AWS",
    "archive_class": "GLACIER",
    "restore_days_max": 365,
}
AZURE_FROZEN = {"filesystem_uuid": AZURE_FROZEN_UUID, "mount_path": "/cold", "allow_archived_metadata_changes": True, "provider": "AZURE"}

COUNTS = {"files_started": "1", "bytes_started": "10", "files_done": "1", "bytes_done": "10", "files_deleted": "0", "bytes_deleted": "0"}
SKIPPED = {
    "symlinks": "0",
    "busy": "0",
    "already_frozen": "0",
    "not_frozen": "0",
    "key_too_long": "0",
    "key_holds_archive": "0",
    "changed_while_archived": "0",
    "key_holds_online_object": "0",
}


def job(job_id, **fields):
    return {
        "id": job_id,
        "kind": "FREEZE",
        "subtree": "/",
        "exclude": [],
        "state": "FINISHED",
        "all_files_started": True,
        "start_time": "2026-12-01T00:00:00Z",
        "end_time": "2026-12-01T00:10:00Z",
        "estimate": {"files": "1", "cluster_bytes": "10", "bucket_bytes": "0"},
        "counts": COUNTS,
        "skipped": SKIPPED,
        **fields,
    }


def delete(delete_id, **fields):
    return {
        "id": delete_id,
        "files": ["/projects/2019", "/notes.txt"],
        "state": "IN_PROGRESS",
        "start_time": "2026-12-02T00:00:00Z",
        "files_deleted": "2",
        "bytes_deleted": "20",
        **fields,
    }


def jobs_page(uuid, query="limit=100"):
    return f"/v1/frozen/bridges/{uuid}/jobs/?{query}"


def deletes_page(uuid, query="limit=100"):
    return f"/v1/frozen/bridges/{uuid}/deletes/?{query}"


def expect_lists(fake, portal, frozen):
    fake.expect("GET", "/v1/object-portal/bridges/", response={"entries": portal})
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": frozen})


def expect_edge(fake, availability=True):
    expect_lists(fake, [], [])
    if availability:
        fake.expect("GET", "/v1/object-portal/bridge-availability", response={"level": "OFF"})


def background_only(fake):
    return [e.path for e in fake.log if not e.background] == []


def test_below_the_floor_every_subset_is_unavailable_and_nothing_but_the_version_is_read(fake_api, run_module):
    fake = fake_api(version="7.10.3")

    result = run_module(bridge_info, CONNECTION)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["bridges"] == {}
    assert result["unavailable_subsets"] == dict.fromkeys(SUBSETS, "reading bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert background_only(fake)


def test_on_7_11_0_availability_is_unavailable_through_its_404_and_the_rest_is_gathered(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    expect_lists(fake, [], [])
    fake.expect(
        "GET",
        "/v1/object-portal/bridge-availability",
        status=404,
        response={"error_class": "http_not_found_error", "description": "No such route"},
    )

    result = run_module(bridge_info, CONNECTION)

    assert not result.get("failed"), result.get("msg")
    assert result["bridges"] == {"object_portal_bridges": [], "frozen_bridges": [], "frozen_jobs": [], "frozen_deletes": []}
    assert list(result["unavailable_subsets"]) == ["availability"]
    assert "HTTP 404 http_not_found_error" in result["unavailable_subsets"]["availability"]


def test_a_cluster_that_cannot_hold_bridges_reads_empty_lists_and_level_off(fake_api, run_module):
    expect_edge(fake_api(version="7.11.1"))

    result = run_module(bridge_info, CONNECTION, check_mode=True)

    assert not result.get("failed"), result.get("msg")
    assert "unavailable_subsets" not in result
    assert result["bridges"] == {
        "object_portal_bridges": [],
        "frozen_bridges": [],
        "availability": {"level": "OFF", "frozen": None},
        "frozen_jobs": [],
        "frozen_deletes": [],
    }


def test_frozen_is_reported_from_7_11_2_which_serves_it(fake_api, run_module):
    fake = fake_api(version="7.11.2")
    fake.expect("GET", "/v1/object-portal/bridge-availability", response={"level": "READ_WRITE", "frozen": True})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["availability"]})

    assert result["bridges"] == {"availability": {"level": "READ_WRITE", "frozen": True}}


def expect_everything(fake):
    expect_lists(fake, [FROZEN_PORTAL, RO_BRIDGE, AZURE_FROZEN_PORTAL, AZURE_BRIDGE], [AZURE_FROZEN, FROZEN])
    fake.expect("GET", "/v1/object-portal/bridge-availability", response={"level": "READ_WRITE"})
    thaw = job(
        "4", kind="THAW", subtree="/projects", tier="COOL", priority="STANDARD", state="IN_PROGRESS", all_files_started=False, end_time=None, estimate=None
    )
    fake.expect("GET", jobs_page(AZURE_FROZEN_UUID), response={"entries": [thaw]})
    fake.expect("GET", jobs_page(FROZEN_UUID), response={"entries": [job("10"), job("9", state="CANCELED")], "paging": {"next": None}})
    fake.expect("GET", deletes_page(AZURE_FROZEN_UUID), response={"entries": []})
    fake.expect("GET", deletes_page(FROZEN_UUID), response={"entries": [delete("11")]})


def test_every_subset_reads_each_bridge_once_in_its_module_s_shape(fake_api, run_module):
    expect_everything(fake_api(version="7.11.1"))

    result = run_module(bridge_info, CONNECTION)

    assert not result.get("failed"), result.get("msg")
    facts = result["bridges"]
    assert facts["object_portal_bridges"] == [
        {
            "mount_path": "/azure-data",
            "bucket_uri": "https://acct.blob.core.windows.net/bridge",
            "key_prefix": None,
            "delimiter": "/",
            "protocol_access": "READ_ONLY",
            "metadata_import": "AUTO",
            "key_vault_hostname": "bridge-vault.vault.azure.net",
            "notification_queue_url": None,
            "filesystem_uuid": AZURE_UUID,
        },
        {
            "mount_path": "/instruments",
            "bucket_uri": "https://ansible-demo.s3.us-east-1.amazonaws.com/",
            "key_prefix": "results/",
            "delimiter": "/",
            "protocol_access": "READ_ONLY",
            "metadata_import": "OFF",
            "key_vault_hostname": None,
            "notification_queue_url": None,
            "filesystem_uuid": RO_UUID,
        },
    ]
    assert facts["frozen_bridges"] == [
        {
            "mount_path": "/archive",
            "allow_archived_metadata_changes": False,
            "provider": "AWS",
            "bucket_uri": "https://ansible-demo-frozen.s3.us-east-1.amazonaws.com/",
            "notification_queue_url": QUEUE,
            "archive_class": "GLACIER",
            "restore_days_max": 365,
            "filesystem_uuid": FROZEN_UUID,
        },
        {
            "mount_path": "/cold",
            "allow_archived_metadata_changes": True,
            "provider": "AZURE",
            "bucket_uri": "https://frozenacct.blob.core.windows.net/fz-1",
            "notification_queue_url": None,
            "archive_class": None,
            "restore_days_max": None,
            "filesystem_uuid": AZURE_FROZEN_UUID,
        },
    ]
    assert facts["availability"] == {"level": "READ_WRITE", "frozen": None}
    assert [(j["mount_path"], j["id"]) for j in facts["frozen_jobs"]] == [("/archive", "9"), ("/archive", "10"), ("/cold", "4")]
    assert facts["frozen_jobs"][1]["paths"] == ["/archive"]
    assert facts["frozen_jobs"][1]["counts"] == {key: int(value) for key, value in COUNTS.items()}
    assert facts["frozen_deletes"] == [
        {
            "mount_path": "/archive",
            "id": "11",
            "paths": ["/archive/projects/2019", "/archive/notes.txt"],
            "state": "IN_PROGRESS",
            "failure_message": None,
            "start_time": "2026-12-02T00:00:00Z",
            "end_time": None,
            "files_deleted": 2,
            "bytes_deleted": 20,
        }
    ]


def test_an_azure_frozen_bridge_s_thaw_job_has_its_tier_and_no_readable_copies(fake_api, run_module):
    expect_everything(fake_api(version="7.11.1"))

    result = run_module(bridge_info, CONNECTION)

    [thaw] = [j for j in result["bridges"]["frozen_jobs"] if j["mount_path"] == "/cold"]
    assert thaw == {
        "mount_path": "/cold",
        "id": "4",
        "kind": "THAW",
        "paths": ["/cold/projects"],
        "exclude": [],
        "state": "IN_PROGRESS",
        "priority": "STANDARD",
        "tier": "COOL",
        "restore_days": None,
        "all_files_started": False,
        "estimate": None,
        "counts": {key: int(value) for key, value in COUNTS.items()},
        "skipped": {key: int(value) for key, value in SKIPPED.items()},
        "failure_message": None,
        "failure_reason": None,
        "start_time": "2026-12-01T00:00:00Z",
        "end_time": None,
        "copies_readable_until": None,
    }


def test_a_job_list_is_read_through_an_empty_page_to_the_page_without_a_next(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN]})
    after = f"/v1/frozen/bridges/{FROZEN_UUID}/jobs/?after=7"
    fake.expect("GET", jobs_page(FROZEN_UUID), response={"entries": [], "paging": {"next": after}})
    fake.expect("GET", after, response={"entries": [job("8")], "paging": {"next": ""}})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs"]})

    assert [j["id"] for j in result["bridges"]["frozen_jobs"]] == ["8"]


def test_a_bridge_deleted_between_the_list_and_its_records_read_is_skipped(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN, AZURE_FROZEN]})
    gone = {"error_class": "frozen_api_not_found_error", "description": f"No Frozen bridge has filesystem UUID {FROZEN_UUID}"}
    fake.expect("GET", jobs_page(FROZEN_UUID), status=404, response=gone)
    fake.expect("GET", jobs_page(AZURE_FROZEN_UUID), response={"entries": [job("2")]})
    fake.expect("GET", deletes_page(FROZEN_UUID), status=404, response=gone)
    fake.expect("GET", deletes_page(AZURE_FROZEN_UUID), response={"entries": []})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs", "frozen_deletes"]})

    assert not result.get("failed"), result.get("msg")
    assert [j["mount_path"] for j in result["bridges"]["frozen_jobs"]] == ["/cold"]
    assert result["bridges"]["frozen_deletes"] == []


def test_a_frozen_bridge_missing_from_the_object_portal_list_is_skipped(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN, AZURE_FROZEN]})
    fake.expect("GET", "/v1/object-portal/bridges/", response={"entries": [AZURE_FROZEN_PORTAL]})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_bridges"]})

    assert [b["mount_path"] for b in result["bridges"]["frozen_bridges"]] == ["/cold"]


def test_mount_path_limits_the_jobs_and_deletes_to_the_frozen_bridge_there(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN, AZURE_FROZEN]})
    fake.expect("GET", jobs_page(AZURE_FROZEN_UUID), response={"entries": [job("2")]})
    fake.expect("GET", deletes_page(AZURE_FROZEN_UUID), response={"entries": [delete("3")]})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs", "frozen_deletes"], "mount_path": "/cold/"})

    assert [(j["mount_path"], j["id"]) for j in result["bridges"]["frozen_jobs"]] == [("/cold", "2")]
    assert [(d["mount_path"], d["id"]) for d in result["bridges"]["frozen_deletes"]] == [("/cold", "3")]


def test_a_mount_path_with_no_frozen_bridge_reads_empty_lists(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN]})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs", "frozen_deletes"], "mount_path": "/instruments"})

    assert result["bridges"] == {"frozen_jobs": [], "frozen_deletes": []}


def test_job_id_reads_that_job_and_finds_no_delete_of_the_same_id(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN]})
    fake.expect("GET", f"/v1/frozen/bridges/{FROZEN_UUID}/jobs/10", response=job("10"))
    fake.expect(
        "GET",
        f"/v1/frozen/bridges/{FROZEN_UUID}/deletes/10",
        status=404,
        response={"error_class": "frozen_api_not_found_error", "description": "No delete has ID 10"},
    )

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs", "frozen_deletes"], "mount_path": "/archive", "job_id": "10"})

    assert [j["id"] for j in result["bridges"]["frozen_jobs"]] == ["10"]
    assert result["bridges"]["frozen_deletes"] == []


def test_a_job_id_that_names_a_delete_fills_only_frozen_deletes(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN]})
    fake.expect(
        "GET",
        f"/v1/frozen/bridges/{FROZEN_UUID}/jobs/11",
        status=404,
        response={"error_class": "frozen_api_not_found_error", "description": "No job has ID 11"},
    )
    fake.expect("GET", f"/v1/frozen/bridges/{FROZEN_UUID}/deletes/11", response=delete("11"))

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs", "frozen_deletes"], "mount_path": "/archive", "job_id": "11"})

    assert result["bridges"]["frozen_jobs"] == []
    assert [(d["id"], d["files_deleted"]) for d in result["bridges"]["frozen_deletes"]] == [("11", 2)]


def test_job_id_needs_mount_path(fake_api, run_module):
    fake = fake_api(version="7.11.1")

    result = run_module(bridge_info, {**CONNECTION, "job_id": "10"})

    assert result["failed"] is True
    assert result["msg"] == "missing parameter(s) required by 'job_id': mount_path"
    assert fake.log == []


@pytest.mark.parametrize("error_class", ["object_bridges_api_not_available_error", "http_not_found_error"])
def test_another_failure_of_a_list_fails_the_module(fake_api, run_module, error_class):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/object-portal/bridges/", status=404, response={"error_class": error_class, "description": "refused"})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["object_portal_bridges"]})

    assert result["failed"] is True
    assert f"HTTP 404 {error_class}" in result["msg"]


def test_a_frozen_record_read_answered_with_another_404_fails_the_module(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    fake.expect("GET", "/v1/frozen/bridges/", response={"entries": [FROZEN]})
    fake.expect("GET", jobs_page(FROZEN_UUID), status=404, response={"error_class": "http_not_found_error", "description": "No such route"})

    result = run_module(bridge_info, {**CONNECTION, "gather_subset": ["frozen_jobs"]})

    assert result["failed"] is True
    assert "HTTP 404 http_not_found_error" in result["msg"]
