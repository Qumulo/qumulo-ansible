# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The bridge area's shared pieces: the bucket URI functions that mirror Qumulo Core's, the checks before a create, and
the normalizers every bridge module builds its results with. Response bodies follow Qumulo Core 7.11.1's."""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils import bridges
from ansible_collections.qumulo.cluster.plugins.module_utils.client import QumuloClient, QumuloError
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import client_params

AWS_URI = "https://ansible-demo.s3.us-east-1.amazonaws.com/"
AZURE_URI = "https://acct.blob.core.windows.net/bridge"
MOUNT = "/archive"


def client():
    return QumuloClient(client_params(api_token="t"))


def sent(fake):
    return [(e.method, e.path) for e in fake.log if not e.background]


# ---- the fold, on Qumulo Core's own vectors (object/types/bucket_uri_test.c)


@pytest.mark.parametrize(
    ("uri", "folded"),
    [
        ("HTTPS://MyBucket.S3.US-WEST-2.AMAZONAWS.COM/", "https://mybucket.s3.us-west-2.amazonaws.com"),
        ("https://S3.US-WEST-2.AMAZONAWS.COM/MyBucket/Key", "https://s3.us-west-2.amazonaws.com/MyBucket/Key"),
        ("https://STORAGE.GOOGLEAPIS.COM/bucket", "https://storage.googleapis.com/bucket"),
        ("https://Demo.S3.US-WEST-2.amazonaws.com/data/", "https://demo.s3.us-west-2.amazonaws.com/data"),
        ("https://Acct.Blob.Core.Windows.Net/MyContainer", "https://acct.blob.core.windows.net/MyContainer"),
        ("memory://Store", "memory://Store"),
    ],
    ids=["virtual-hosted", "path-style keeps the path's case", "another store", "a path after the host", "Azure", "memory"],
)
def test_the_fold_lowers_only_the_scheme_and_host_and_drops_one_trailing_slash(uri, folded):
    assert bridges.fold_bucket_uri(uri) == folded


def test_a_virtual_hosted_uri_with_and_without_its_slash_folds_alike_on_both_sides():
    stored, declared = "https://ansible-demo.s3.us-east-1.amazonaws.com/", "HTTPS://Ansible-Demo.S3.US-EAST-1.amazonaws.com"

    assert bridges.fold_bucket_uri(stored) == bridges.fold_bucket_uri(declared)


@pytest.mark.parametrize(
    ("uri", "to_send"),
    [
        ("https://ansible-demo.s3.us-east-1.amazonaws.com", "https://ansible-demo.s3.us-east-1.amazonaws.com/"),
        ("HTTPS://Ansible-Demo.S3.US-EAST-1.AMAZONAWS.COM", "HTTPS://Ansible-Demo.S3.US-EAST-1.AMAZONAWS.COM/"),
        (AWS_URI, AWS_URI),
        ("https://s3.us-east-1.amazonaws.com/ansible-demo", "https://s3.us-east-1.amazonaws.com/ansible-demo"),
        (AZURE_URI, AZURE_URI),
        ("https://minio.example.com/bucket", "https://minio.example.com/bucket"),
    ],
    ids=["virtual-hosted without its slash", "upper case, slash added as declared", "with its slash", "path-style", "Azure", "another store"],
)
def test_a_virtual_hosted_aws_uri_is_sent_with_its_slash_and_any_other_as_given(uri, to_send):
    assert bridges.uri_to_send(uri) == to_send


# ---- the credential refusal


@pytest.mark.parametrize(
    "uri",
    [
        "https://acct.blob.core.windows.net/frozen?sv=2024-01-01&sig=SECRETSIGNATURE",
        "https://user:SECRETSIGNATURE@s3.us-east-1.amazonaws.com/bucket",
        "https://ansible-demo.s3.us-east-1.amazonaws.com/#SECRETSIGNATURE",
    ],
    ids=["a query", "a user name", "a fragment"],
)
def test_a_uri_that_can_carry_a_credential_is_refused_without_quoting_it(uri):
    with pytest.raises(QumuloError) as caught:
        bridges.refuse_credential_parts(uri)

    assert str(caught.value) == "bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it"
    assert "SECRETSIGNATURE" not in repr(caught.value.details)


def test_a_plain_uri_carries_no_credential():
    bridges.refuse_credential_parts(AWS_URI)


# ---- the provider


@pytest.mark.parametrize(
    ("uri", "provider"),
    [
        (AWS_URI, "AWS"),
        ("https://ansible-demo.s3.us-east-1.amazonaws.com", "AWS"),
        ("https://S3.EU-WEST-1.AMAZONAWS.COM/ansible-demo", "AWS"),
        (AZURE_URI, "AZURE"),
        ("https://acct.blob.core.usgovcloudapi.net/bridge", "AZURE"),
        ("https://acct.blob.storage.azure.net/bridge", "AZURE"),
        ("https://acct.blob.core.microsoftazure.de/bridge", "AZURE"),
        ("https://minio.example.com/bucket", None),
        ("https://storage.googleapis.com/bucket", None),
        ("https://ansible-demo.s3.us-east-1.amazonaws.com.example.com/", None),
        ("http://ansible-demo.s3.us-east-1.amazonaws.com/", None),
        ("memory://store", None),
        ("file://store", None),
    ],
)
def test_the_provider_is_read_from_the_host(uri, provider):
    assert bridges.provider_of(uri) == provider


# ---- the bucket identity


@pytest.mark.parametrize(
    "uri",
    [
        AWS_URI,
        "https://ansible-demo.s3.us-east-1.amazonaws.com",
        "https://ansible-demo.s3.eu-west-1.amazonaws.com/",
        "https://s3.us-east-1.amazonaws.com/ansible-demo",
        "https://S3.EU-WEST-1.amazonaws.com/ansible-demo",
    ],
    ids=["virtual-hosted", "without its slash", "another region", "path-style", "path-style in another region"],
)
def test_one_aws_bucket_has_one_identity_through_every_form_and_region(uri):
    assert bridges.bucket_identity(uri) == bridges.bucket_identity(AWS_URI)


def test_a_path_style_aws_bucket_name_keeps_its_case_as_qumulo_core_keeps_it():
    assert bridges.bucket_identity("https://s3.us-east-1.amazonaws.com/Ansible-Demo") != bridges.bucket_identity(AWS_URI)


def test_an_azure_container_is_its_account_host_in_any_case_and_its_container():
    assert bridges.bucket_identity("https://ACCT.Blob.Core.Windows.Net/bridge") == bridges.bucket_identity(AZURE_URI)
    assert bridges.bucket_identity("https://acct.blob.core.windows.net:443/bridge") == bridges.bucket_identity(AZURE_URI)
    assert bridges.bucket_identity("https://acct.blob.core.windows.net:8443/bridge") != bridges.bucket_identity(AZURE_URI)
    assert bridges.bucket_identity("https://acct.blob.core.windows.net:0443/bridge") == bridges.bucket_identity(AZURE_URI)
    assert bridges.bucket_identity("https://acct.blob.core.windows.net/bridge-writable") != bridges.bucket_identity(AZURE_URI)
    assert bridges.bucket_identity("https://other.blob.core.windows.net/bridge") != bridges.bucket_identity(AZURE_URI)


@pytest.mark.parametrize("uri", ["https://acc%74.blob.core.windows.net/bridge", "https://%41CCT.blob.core.windows.net/bridge"], ids=["lower", "upper"])
def test_an_azure_host_is_percent_decoded_before_it_is_folded_as_qumulo_core_s_url_parser_does(uri):
    assert bridges.bucket_identity(uri) == bridges.bucket_identity(AZURE_URI)
    assert bridges.provider_of(uri) == "AZURE"


def test_a_percent_encoded_azure_host_suffix_is_still_azure():
    assert bridges.provider_of("https://acct.blob.core.windows.n%65t/bridge") == "AZURE"


@pytest.mark.parametrize("port", ["0", "000"])
def test_an_azure_port_of_zero_is_not_the_default_port_as_qumulo_core_reads_it(port):
    assert bridges.bucket_identity(f"https://acct.blob.core.windows.net:{port}/bridge") == ("AZURE", f"acct.blob.core.windows.net:{port}", "bridge")


@pytest.mark.parametrize("uri", ["https://minio.example.com/bucket", "memory://store", "https://acct.blob.core.windows.net"])
def test_a_store_the_module_does_not_know_has_no_identity(uri):
    assert bridges.bucket_identity(uri) is None


# ---- the overlap rule


@pytest.mark.parametrize(
    ("a", "b", "overlap"),
    [
        (None, None, True),
        ("results/", None, True),
        (None, "results/", True),
        ("results/", "results/2024/", True),
        ("results/2024/", "results/", True),
        ("results/", "results/", True),
        ("results/", "raw/", False),
        ("results/", "results-old/", False),
    ],
    ids=[
        "two whole buckets",
        "a prefix and a whole bucket",
        "a whole bucket, a Frozen bridge's, and a prefix",
        "nested",
        "nested the other way",
        "equal",
        "siblings",
        "a shared start that is not a prefix",
    ],
)
def test_two_prefixes_overlap_when_one_is_absent_or_starts_the_other(a, b, overlap):
    assert bridges.prefixes_overlap(a, b) is overlap


# ---- the mirrors of Qumulo Core's bucket_uri refusals


@pytest.mark.parametrize(
    ("uri", "message"),
    [
        (
            "https://S3.us-east-1.amazonaws.com/ansible-demo/",
            "bucket_uri 'https://s3.us-east-1.amazonaws.com/ansible-demo/' must name only the bucket; remove the trailing '/'",
        ),
        (
            "https://Acct.blob.core.windows.net/bridge/",
            "bucket_uri 'https://acct.blob.core.windows.net/bridge/' must name only the bucket; remove the trailing '/'",
        ),
        (
            "https://s3.us-east-1.amazonaws.com/ansible-demo/Data/",
            "bucket_uri 'https://s3.us-east-1.amazonaws.com/ansible-demo/Data/' must name only the bucket; put '/Data/' in key_prefix",
        ),
        (
            "https://Demo.S3.US-WEST-2.amazonaws.com/data/",
            "bucket_uri 'https://demo.s3.us-west-2.amazonaws.com/data/' must name only the bucket; put '/data/' in key_prefix",
        ),
        (
            "https://acct.blob.core.windows.net/bridge/seed",
            "bucket_uri 'https://acct.blob.core.windows.net/bridge/seed' must name only the bucket; put '/seed' in key_prefix",
        ),
    ],
    ids=[
        "a lone slash after a path-style bucket",
        "a lone slash after an Azure container",
        "a path after a path-style bucket",
        "a path after a virtual-hosted host",
        "a path after an Azure container",
    ],
)
def test_a_uri_with_anything_after_the_bucket_is_refused_quoting_it_as_qumulo_core_folds_it(uri, message):
    with pytest.raises(QumuloError) as caught:
        bridges.require_bucket_only(uri)

    assert str(caught.value) == message


def test_a_frozen_bridge_refuses_anything_after_the_bucket_in_qumulo_core_s_words():
    with pytest.raises(QumuloError) as caught:
        bridges.require_bucket_only("https://S3.us-east-1.amazonaws.com/b/", frozen=True)

    assert str(caught.value) == "bucket_uri 'https://s3.us-east-1.amazonaws.com/b/' must name only the bucket, since a Frozen bridge covers its whole bucket"


@pytest.mark.parametrize(
    "uri",
    [
        AWS_URI,
        "https://ansible-demo.s3.us-east-1.amazonaws.com",
        "https://s3.us-east-1.amazonaws.com/ansible-demo",
        AZURE_URI,
        "https://minio.example.com/bucket/x",
    ],
    ids=["virtual-hosted", "virtual-hosted without its slash", "path-style", "Azure", "another store, left to Qumulo Core"],
)
def test_a_uri_that_names_only_the_bucket_passes(uri):
    bridges.require_bucket_only(uri)
    bridges.require_bucket_only(uri, frozen=True)


@pytest.mark.parametrize("uri", [AWS_URI, "https://s3.us-east-1.amazonaws.com/ansible-demo"], ids=["virtual-hosted", "path-style"])
def test_a_queue_in_another_region_than_the_bucket_is_refused(uri):
    with pytest.raises(QumuloError) as caught:
        bridges.require_queue_in_bucket_region(uri, "https://sqs.us-west-2.amazonaws.com/123456789012/ansible-demo")

    assert str(caught.value) == (
        "notification_queue_url is in region us-west-2, but bucket_uri is in region us-east-1; "
        "SQS delivers a bucket's events only to a queue in the bucket's region"
    )


@pytest.mark.parametrize(
    "queue",
    ["https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo", "https://queue.example.com/ansible-demo"],
    ids=["the bucket's region", "a URL that names no region, left to Qumulo Core"],
)
def test_a_queue_in_the_bucket_s_region_or_of_no_known_region_passes(queue):
    bridges.require_queue_in_bucket_region(AWS_URI, queue)


# ---- the store refusal before 7.11.1, and the checks before a create


@pytest.mark.parametrize(
    "uri",
    ["https://minio.example.com/bucket", "minio://minio.example.com:9000/bucket", "memory://store", "file://store"],
    ids=["S3-compatible", "minio", "memory", "file"],
)
def test_a_store_that_is_neither_aws_nor_azure_is_refused_on_7_11_0_after_only_the_version_read(fake_api, uri):
    fake = fake_api(version="7.11.0")

    with pytest.raises(QumuloError) as caught:
        bridges.require_known_store(client(), uri)

    assert str(caught.value) == "bucket_uri names neither an AWS S3 bucket nor an Azure Blob container; before 7.11.1 this collection sends only those"
    assert sent(fake) == []


@pytest.mark.parametrize(
    ("version", "uri"),
    [("7.11.0", AWS_URI), ("7.11.0", AZURE_URI), ("7.11.1", "https://minio.example.com/bucket"), ("7.11.1", "memory://store")],
    ids=["AWS on 7.11.0", "Azure on 7.11.0", "S3-compatible on 7.11.1", "memory on 7.11.1"],
)
def test_a_known_store_passes_and_from_7_11_1_any_store_is_left_to_qumulo_core(fake_api, version, uri):
    fake = fake_api(version=version)

    bridges.require_known_store(client(), uri)

    assert sent(fake) == []


def protection(fake, kind="PROTECTION_SYSTEM_TYPE_OBJECT_BACKED"):
    fake.expect("GET", "/v1/cluster/protection/status", response={"protection_system_type": kind})


def availability(fake, level):
    fake.expect("GET", "/v1/object-portal/bridge-availability", response={"level": level})


def test_a_cluster_that_is_not_object_backed_cannot_hold_bridges(fake_api):
    protection(fake_api(version="7.11.1"), "PROTECTION_SYSTEM_TYPE_EC")

    with pytest.raises(QumuloError) as caught:
        bridges.require_can_create(client(), "AWS", "READ_ONLY")

    assert str(caught.value) == (
        "qumulo.example.com cannot hold bridges: Qumulo Core holds them only on an object-backed cluster, such as Cloud Native "
        "Qumulo, and its protection system is PROTECTION_SYSTEM_TYPE_EC"
    )


@pytest.mark.parametrize(
    ("level", "kind", "message"),
    [
        ("OFF", "READ_ONLY", "the license of qumulo.example.com does not include bridges (bridge availability reads OFF); Qumulo adds them on request"),
        ("OFF", "READ_WRITE_EXPORT", "the license of qumulo.example.com does not include bridges (bridge availability reads OFF); Qumulo adds them on request"),
        ("READ_ONLY", "READ_WRITE_EXPORT", "the license of qumulo.example.com permits only READ_ONLY bridges"),
        ("OFF", "FROZEN", "a Frozen bridge on AWS needs a license that permits READ_WRITE bridges; the license of qumulo.example.com permits OFF"),
        ("READ_ONLY", "FROZEN", "a Frozen bridge on AWS needs a license that permits READ_WRITE bridges; the license of qumulo.example.com permits READ_ONLY"),
    ],
)
def test_from_7_11_1_an_aws_create_the_license_does_not_permit_is_refused(fake_api, level, kind, message):
    fake = fake_api(version="7.11.1")
    protection(fake)
    availability(fake, level)

    with pytest.raises(QumuloError) as caught:
        bridges.require_can_create(client(), "AWS", kind)

    assert str(caught.value) == message


@pytest.mark.parametrize(("level", "kind"), [("READ_ONLY", "READ_ONLY"), ("READ_WRITE", "READ_WRITE_EXPORT"), ("READ_WRITE", "FROZEN")])
def test_from_7_11_1_an_aws_create_the_license_permits_passes(fake_api, level, kind):
    fake = fake_api(version="7.11.1")
    protection(fake)
    availability(fake, level)

    bridges.require_can_create(client(), "AWS", kind)


@pytest.mark.parametrize(("version", "provider"), [("7.11.0", "AWS"), ("7.11.1", "AZURE"), ("7.11.1", None)], ids=["AWS on 7.11.0", "Azure", "another store"])
def test_the_license_is_left_to_qumulo_core_on_7_11_0_and_for_anything_but_aws(fake_api, version, provider):
    fake = fake_api(version=version)
    protection(fake)

    bridges.require_can_create(client(), provider, "READ_WRITE_EXPORT")

    assert sent(fake) == [("GET", "/v1/cluster/protection/status")]


# ---- the normalizers: fixed keys only, counts as integers, IDs as strings, cluster paths

AWS_BRIDGE_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e01"
AZURE_FROZEN_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e04"


def test_a_bridge_is_its_fixed_keys_and_nothing_a_later_release_adds():
    entry = {
        "filesystem_uuid": AWS_BRIDGE_UUID,
        "mount_path": "/instruments",
        "bucket_uri": AWS_URI,
        "key_prefix": "results/",
        "delimiter": "/",
        "notification_queue_url": "https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo",
        "protocol_access": "READ_ONLY",
        "metadata_import": "OFF",
        "allow_archived_metadata_changes": False,
        "secret_access_key": "SECRET-FROM-A-LATER-RELEASE",
        "access_key_id": "AKIAEXAMPLE",
    }

    found = bridges.bridge_options(entry)

    assert found == {
        "mount_path": "/instruments",
        "bucket_uri": AWS_URI,
        "key_prefix": "results/",
        "delimiter": "/",
        "protocol_access": "READ_ONLY",
        "metadata_import": "OFF",
        "key_vault_hostname": None,
        "notification_queue_url": "https://sqs.us-east-1.amazonaws.com/123456789012/ansible-demo",
        "filesystem_uuid": AWS_BRIDGE_UUID,
    }
    assert "SECRET" not in repr(found)


def test_a_frozen_bridge_takes_its_bucket_and_queue_from_the_object_portal_entry():
    frozen = {
        "filesystem_uuid": AWS_BRIDGE_UUID,
        "mount_path": "/archive",
        "allow_archived_metadata_changes": True,
        "provider": "AWS",
        "archive_class": "GLACIER",
        "restore_days_max": 365,
        "secret_access_key": "SECRET-FROM-A-LATER-RELEASE",
    }
    portal = {
        "filesystem_uuid": AWS_BRIDGE_UUID,
        "mount_path": "/archive",
        "bucket_uri": AWS_URI,
        "delimiter": "/",
        "notification_queue_url": "https://sqs.us-east-1.amazonaws.com/123456789012/frozen",
        "protocol_access": "FROZEN",
        "metadata_import": "OFF",
    }

    assert bridges.frozen_options(frozen, portal) == {
        "mount_path": "/archive",
        "allow_archived_metadata_changes": True,
        "provider": "AWS",
        "bucket_uri": AWS_URI,
        "notification_queue_url": "https://sqs.us-east-1.amazonaws.com/123456789012/frozen",
        "archive_class": "GLACIER",
        "restore_days_max": 365,
        "filesystem_uuid": AWS_BRIDGE_UUID,
    }


def test_an_azure_frozen_bridge_has_no_queue_class_or_restore_days():
    frozen = {"filesystem_uuid": AZURE_FROZEN_UUID, "mount_path": "/cold", "allow_archived_metadata_changes": False, "provider": "AZURE"}
    portal = {
        "filesystem_uuid": AZURE_FROZEN_UUID,
        "mount_path": "/cold",
        "bucket_uri": "https://acct.blob.core.windows.net/fz-1",
        "delimiter": "/",
        "key_vault_hostname": "cluster-vault.vault.azure.net",
        "protocol_access": "FROZEN",
        "metadata_import": "OFF",
    }

    assert bridges.frozen_options(frozen, portal) == {
        "mount_path": "/cold",
        "allow_archived_metadata_changes": False,
        "provider": "AZURE",
        "bucket_uri": "https://acct.blob.core.windows.net/fz-1",
        "notification_queue_url": None,
        "archive_class": None,
        "restore_days_max": None,
        "filesystem_uuid": AZURE_FROZEN_UUID,
    }


COUNTS = {"files_started": "3", "bytes_started": "3072", "files_done": "2", "bytes_done": "2048", "files_deleted": "1", "bytes_deleted": "1024"}
SKIPPED = {
    "symlinks": "0",
    "busy": "1",
    "already_frozen": "0",
    "not_frozen": "0",
    "key_too_long": "0",
    "key_holds_archive": "0",
    "changed_while_archived": "0",
    "key_holds_online_object": "0",
}


def test_a_job_has_cluster_paths_integer_counts_and_a_string_id():
    job = {
        "id": 12,
        "kind": "FREEZE",
        "files": ["/projects/2024", "/notes.txt"],
        "exclude": ["/projects/2024/drafts"],
        "state": "FAILED",
        "all_files_started": False,
        "failure_message": "The provider refused",
        "failure_reason": "A_REASON_A_LATER_RELEASE_ADDS",
        "start_time": "2026-12-01T00:00:00Z",
        "end_time": "2026-12-01T01:00:00Z",
        "estimate": {"files": "3", "cluster_bytes": "3072", "bucket_bytes": "0"},
        "counts": COUNTS,
        "skipped": SKIPPED,
        "monitor_uri": "/v1/frozen/bridges/x/jobs/12",
        "secret_access_key": "SECRET-FROM-A-LATER-RELEASE",
    }

    found = bridges.job_options(job, MOUNT)

    assert found == {
        "mount_path": MOUNT,
        "id": "12",
        "kind": "FREEZE",
        "paths": ["/archive/projects/2024", "/archive/notes.txt"],
        "exclude": ["/archive/projects/2024/drafts"],
        "state": "FAILED",
        "priority": None,
        "tier": None,
        "restore_days": None,
        "all_files_started": False,
        "estimate": {"files": 3, "cluster_bytes": 3072, "bucket_bytes": 0},
        "counts": {key: int(value) for key, value in COUNTS.items()},
        "skipped": {key: int(value) for key, value in SKIPPED.items()},
        "failure_message": "The provider refused",
        "failure_reason": "OTHER",
        "start_time": "2026-12-01T00:00:00Z",
        "end_time": "2026-12-01T01:00:00Z",
        "copies_readable_until": None,
    }
    assert "SECRET" not in repr(found)


def test_a_job_over_the_whole_bridge_has_the_bridge_s_own_path():
    job = {
        "id": "3",
        "kind": "THAW",
        "subtree": "/",
        "exclude": [],
        "state": "IN_PROGRESS",
        "priority": "HIGH",
        "restore_days": 7,
        "counts": COUNTS,
        "skipped": SKIPPED,
    }

    found = bridges.job_options(job, MOUNT)

    assert (found["paths"], found["exclude"], found["priority"], found["restore_days"], found["estimate"]) == ([MOUNT], [], "HIGH", 7, None)


def test_a_frozen_delete_has_cluster_paths_integer_counts_and_a_string_id():
    delete = {
        "id": 14,
        "subtree": "/projects/2019",
        "state": "FINISHED",
        "start_time": "2026-12-01T00:00:00Z",
        "end_time": "2026-12-01T00:05:00Z",
        "files_deleted": "3",
        "bytes_deleted": "3072",
        "monitor_uri": "/v1/frozen/bridges/x/deletes/14",
        "secret_access_key": "SECRET-FROM-A-LATER-RELEASE",
    }

    assert bridges.delete_options(delete, MOUNT) == {
        "mount_path": MOUNT,
        "id": "14",
        "paths": ["/archive/projects/2019"],
        "state": "FINISHED",
        "failure_message": None,
        "start_time": "2026-12-01T00:00:00Z",
        "end_time": "2026-12-01T00:05:00Z",
        "files_deleted": 3,
        "bytes_deleted": 3072,
    }
