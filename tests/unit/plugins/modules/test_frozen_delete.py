# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.frozen_delete, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.11.1 returns; error
classes and their messages are Qumulo Core's. A delete's paths are bridge-relative on the wire and cluster paths in a
result."""

from __future__ import annotations

from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import frozen_delete
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_local_data import attributes, attributes_path, ref

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))

FROZEN = "/v1/frozen/bridges/"
UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e05"
OTHER_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e06"
PATH = "/archive"
OTHER = "/vault"
DELETES = f"{FROZEN}{UUID}/deletes/"
JOBS_RUNNING = f"{FROZEN}{UUID}/jobs/?state=IN_PROGRESS&limit=100"
FILE = "FS_FILE_TYPE_FILE"
DIRECTORY = "FS_FILE_TYPE_DIRECTORY"
NOT_A_DIRECTORY = {"error_class": "fs_not_a_directory_error", "description": "System error"}
NO_SUCH_ENTRY = {"error_class": "fs_no_such_entry_error", "description": "No such entry"}
NOT_FOUND = {"error_class": "frozen_api_not_found_error", "description": f"No Frozen bridge has the filesystem UUID {UUID}"}

CONSENT = (
    "frozen_delete removes the files and folders at paths and everything under them, whether their data is online or archived, "
    "without checking file permissions, and the delete cannot be undone; set allow_data_loss=true to start it"
)
WHOLE_BRIDGE = (
    "/archive is the whole Frozen bridge, which a Frozen delete cannot cover; give its top-level files and folders in paths, up to "
    "256, or delete the bridge with its files with qumulo.cluster.frozen_bridge state=absent allow_data_loss=true"
)
LOST_START = (
    "the delete's start answer was lost, and no new Frozen delete over these paths was listed within retry_timeout; the start "
    "may not have reached the cluster. Run the task again: it lists first, and starts no delete over paths that are gone or "
    "that a running delete covers"
)
RECONCILED = "write reconciled after a lost connection"

# User story 10: a project archived on an AWS Frozen bridge, deleted with its frozen files.
TASK = {**CONNECTION, "paths": ["/archive/a", "/archive/b.txt"], "allow_data_loss": True}
ONE = {**CONNECTION, "paths": ["/archive/projects/2019"], "allow_data_loss": True}


def bridge(mount_path=PATH, uuid=UUID, **fields):
    """A Frozen bridge as GET /v1/frozen/bridges/ lists it."""
    return {
        "filesystem_uuid": uuid,
        "mount_path": mount_path,
        "allow_archived_metadata_changes": False,
        "provider": "AWS",
        "archive_class": "GLACIER",
        "restore_days_max": 365,
        **fields,
    }


def frozen_listed(fake, *bridges):
    fake.expect("GET", FROZEN, response={"entries": list(bridges)})


def present(fake, path, kind=FILE):
    fake.expect("GET", attributes_path(path), response=attributes(path, kind=kind))


def folder_at(fake, path):
    present(fake, path, kind="FS_FILE_TYPE_DIRECTORY")


def nothing_at(fake, path):
    fake.expect("GET", attributes_path(path), status=404, response=NO_SUCH_ENTRY)


def record(delete_id, *paths, state="IN_PROGRESS", **fields):
    """A Frozen delete as Qumulo Core lists it: one path as subtree, several as files, each bridge-relative."""
    scope = {"subtree": paths[0]} if len(paths) == 1 else {"files": list(paths)}
    finished = state != "IN_PROGRESS"
    return {
        "id": delete_id,
        **scope,
        "state": state,
        "start_time": "2026-12-09T10:00:00Z",
        **({"end_time": "2026-12-09T10:05:00Z"} if finished else {}),
        "files_deleted": "3",
        "bytes_deleted": "1024",
        **fields,
    }


def page(*entries, following=None):
    return {"entries": list(entries), "paging": {"next": following}}


def deletes_listed(fake, *records, uuid=UUID):
    fake.expect("GET", f"{FROZEN}{uuid}/deletes/?limit=100", response=page(*records))


def jobs_running(fake, *jobs):
    fake.expect("GET", JOBS_RUNNING, response=page(*jobs))


def job(job_id, kind="FREEZE", subtree="/", **fields):
    return {"id": job_id, "kind": kind, "subtree": subtree, "state": "IN_PROGRESS", **fields}


def aggregates_path(path):
    """The aggregates read of path alone. Qumulo Core reads the parameter as max-entries and ignores max_entries; without
    it the read lists path as a folder, which a file answers with 400 fs_not_a_directory_error."""
    return f"/v1/files/{ref(path)}/aggregates/?max-entries=0"


def aggregates(fake, path, files="1", directories="0", capacity="10", archived=None, file_id="100"):
    """The aggregates of path, which carry its file id as its attributes do; file_id None leaves it out."""
    tiers = None
    if archived is not None:
        tiers = {tier: {"num_objects": "0", "bytes": "0", "unfilled_bytes": "0"} for tier in ("online_hot", "online_cold", "auto_online", "deep_archive")}
        tiers["archive"] = {"num_objects": "1", "bytes": archived, "unfilled_bytes": "0"}
    fake.expect(
        "GET",
        aggregates_path(path),
        response={
            "path": path,
            **({} if file_id is None else {"id": file_id}),
            "files": [],
            "total_files": files,
            "total_directories": directories,
            "total_capacity": capacity,
            "total_external_objects": tiers,
        },
    )


def started(fake, body, delete_id="12", **answer):
    fake.expect("POST", DELETES, body=body, **({"status": 202, "response": {"id": delete_id, "monitor_uri": f"{DELETES}{delete_id}"}} | answer))


def read_back(fake, found):
    fake.expect("GET", f"{DELETES}{found['id']}", response=found)


def sent(fake):
    """The requests the module made, apart from the version, node state and login reads every module makes."""
    return [f"{e.method} {e.path}" for e in fake.log if not e.background]


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method != "GET" and not e.background]


def failed_with(result, message):
    assert result.get("failed") is True, result
    assert result["msg"] == message
    return result


def succeeded(result):
    assert not result.get("failed"), result.get("msg")
    return result


def shape(delete_id, *paths, state="IN_PROGRESS", **fields):
    """A delete in the module's result shape."""
    finished = state != "IN_PROGRESS"
    return {
        "mount_path": PATH,
        "id": delete_id,
        "paths": list(paths),
        "state": state,
        "failure_message": None,
        "start_time": "2026-12-09T10:00:00Z",
        "end_time": "2026-12-09T10:05:00Z" if finished else None,
        "files_deleted": 3,
        "bytes_deleted": 1024,
        **fields,
    }


def a_start_reads(fake, *paths, deletes=(), jobs=()):
    """The reads before a start over paths that all exist on the bridge at /archive: the list, each path's attributes, the
    bridge's deletes and its running jobs, then each path's aggregates."""
    frozen_listed(fake, bridge())
    for path in paths:
        present(fake, path)
    deletes_listed(fake, *deletes)
    jobs_running(fake, *jobs)
    for path in paths:
        aggregates(fake, path)


# Refusals before any request (FR-131, FR-132)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
@pytest.mark.parametrize("consent", [None, False], ids=["left out", "false"])
def test_a_start_without_consent_is_refused_before_any_request(fake_api, run_module, check_mode, consent):
    fake = fake_api(version="7.11.1")
    task = {**TASK, "allow_data_loss": consent} if consent is not None else {key: value for key, value in TASK.items() if key != "allow_data_loss"}

    result = run_module(frozen_delete, task, check_mode=check_mode)

    failed_with(result, CONSENT)
    assert sent(fake) == []


@pytest.mark.parametrize(
    ("paths", "message"),
    [
        ([], "Give 1 to 256 paths to cover, not 0"),
        ([f"/archive/f{n}" for n in range(257)], "Give 1 to 256 paths to cover, not 257"),
        (["archive/a"], "paths 'archive/a' must be an absolute path, such as /data/projects"),
        (["/archive/../a"], "paths '/archive/../a' has an empty, '.' or '..' component"),
        (["/archive//a"], "paths '/archive//a' has an empty, '.' or '..' component"),
        (["/archive/a", "/archive/a/"], "The path /archive/a appears twice"),
        (["/archive/a", "/archive/a/b"], "The path /archive/a/b lies under /archive/a, which is also in the list"),
        (["/archive/a/b", "/archive/a"], "The path /archive/a/b lies under /archive/a, which is also in the list"),
    ],
    ids=["no paths", "257 paths", "relative", "dot dot", "empty component", "twice", "nested", "nested, the outer last"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_paths_qumulo_core_would_refuse_are_refused_before_any_request(fake_api, run_module, paths, message, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_delete, {**TASK, "paths": paths}, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []


def test_a_sibling_whose_name_extends_another_s_is_not_nested(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/ab")
    started(fake, {"files": ["/a", "/ab"]})
    read_back(fake, record("12", "/a", "/ab"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a", "/archive/ab"]}))

    assert result["changed"] is True


@pytest.mark.parametrize(
    ("task", "message"),
    [
        ({"state": "started", "paths": None}, "state=started needs paths, the files and folders to delete"),
        (
            {"state": "started", "delete_id": "12", "mount_path": PATH, "paths": None},
            "delete_id names a delete to cancel or remove, so it applies only to state=canceled and state=absent; give paths to start a delete",
        ),
        ({"state": "canceled", "paths": None}, "state=canceled needs delete_id, with mount_path, or paths"),
        ({"state": "absent", "paths": None}, "state=absent needs delete_id, with mount_path, or paths"),
        (
            {"state": "canceled", "delete_id": "12", "paths": None},
            "delete_id needs mount_path, the Frozen bridge whose delete it is, since each Frozen bridge numbers its own deletes",
        ),
        ({"state": "canceled", "delete_id": "12", "mount_path": PATH}, "parameters are mutually exclusive: delete_id|paths"),
    ],
    ids=[
        "started without paths",
        "delete_id with started",
        "canceled without either",
        "absent without either",
        "delete_id without mount_path",
        "delete_id with paths",
    ],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_task_that_names_no_delete_or_two_ways_is_refused_before_any_request(fake_api, run_module, task, message, check_mode):
    fake = fake_api(version="7.11.1")
    args = {key: value for key, value in {**TASK, **task}.items() if value is not None}

    result = run_module(frozen_delete, args, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []


@pytest.mark.parametrize("state", ["started", "canceled", "absent"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_below_7_11_0_every_state_is_refused_before_any_request_but_the_version_read(fake_api, run_module, state, check_mode):
    fake = fake_api(version="7.10.3")

    result = run_module(frozen_delete, {**TASK, "state": state}, check_mode=check_mode)

    failed_with(result, "managing bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert sent(fake) == []


# Refusals after the Frozen list (FR-132)


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_the_bridge_s_own_path_is_refused_after_the_list_alone(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/"]}, check_mode=check_mode)

    failed_with(result, WHOLE_BRIDGE)
    assert sent(fake) == [f"GET {FROZEN}"]


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_path_over_2008_bytes_from_the_bridge_s_root_is_refused_after_the_list_alone(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    # 2009 bytes without the leading slash: one name of 2005 bytes under a folder of three.
    long = "/archive/dir/" + "x" * 2005

    result = run_module(frozen_delete, {**TASK, "paths": [long]}, check_mode=check_mode)

    failed_with(result, f"The path {long} is too long; a path inside a bridge can be up to 2008 bytes")
    assert sent(fake) == [f"GET {FROZEN}"]


def test_a_path_of_2008_bytes_from_the_bridge_s_root_is_read(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    longest = "/archive/dir/" + "é" * 1002
    frozen_listed(fake, bridge())
    nothing_at(fake, longest)
    deletes_listed(fake)

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": [longest]}))

    assert result["changed"] is False
    assert result["gone"] == [longest]


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_paths_on_two_frozen_bridges_are_refused_after_the_list_alone(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge(), bridge(OTHER, OTHER_UUID))

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a", "/vault/b"]}, check_mode=check_mode)

    failed_with(result, "/archive/a and /vault/b lie on two Frozen bridges; give paths on one")
    assert sent(fake) == [f"GET {FROZEN}"]


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_path_on_no_frozen_bridge_where_something_exists_is_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    folder_at(fake, "/data/projects")

    result = run_module(frozen_delete, {**TASK, "paths": ["/data/projects"]}, check_mode=check_mode)

    failed_with(result, "/data/projects is not on any Frozen bridge")
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_paths_on_no_frozen_bridge_where_nothing_exists_are_gone_as_after_the_bridge_s_delete(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake)
    nothing_at(fake, "/archive/a")
    nothing_at(fake, "/archive/b.txt")

    result = succeeded(run_module(frozen_delete, TASK, check_mode=check_mode, diff=True))

    assert result["changed"] is False
    assert result["delete"] == {}
    assert result["reused"] is False
    assert result["gone"] == ["/archive/a", "/archive/b.txt"]
    assert result["estimate"] is None
    assert result["notes"] == [
        "nothing exists at /archive/a, and no Frozen bridge holds it",
        "nothing exists at /archive/b.txt, and no Frozen bridge holds it",
    ]
    assert result["diff"] == {"before": {"present": []}, "after": {"present": []}}
    assert sent(fake) == [f"GET {FROZEN}", f"GET {attributes_path('/archive/a')}", f"GET {attributes_path('/archive/b.txt')}"]


@pytest.mark.parametrize("mount_path", ["/vault", "/nowhere"], ids=["another Frozen bridge", "no Frozen bridge"])
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_with_mount_path_a_path_on_another_frozen_bridge_is_refused(fake_api, run_module, mount_path, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge(), bridge(OTHER, OTHER_UUID))

    result = run_module(frozen_delete, {**TASK, "mount_path": mount_path}, check_mode=check_mode)

    failed_with(result, f"/archive/a lies on the Frozen bridge at /archive, not at {mount_path}")
    assert sent(fake) == [f"GET {FROZEN}"]


def test_with_a_mount_path_that_names_no_frozen_bridge_a_path_where_nothing_exists_is_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake)
    nothing_at(fake, "/archive/a")

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"], "mount_path": PATH}))

    assert result["changed"] is False
    assert result["gone"] == ["/archive/a"]


def test_with_mount_path_a_path_on_that_bridge_starts_a_delete(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"})
    read_back(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"], "mount_path": "/archive/"}))

    assert result["changed"] is True


# What counts as done (FR-134, FR-135)


@pytest.mark.parametrize("reuse_existing", [True, False])
def test_with_every_path_gone_nothing_is_sent_and_the_gone_paths_are_listed(fake_api, run_module, reuse_existing):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    nothing_at(fake, "/archive/a")
    nothing_at(fake, "/archive/b.txt")
    deletes_listed(fake)

    result = succeeded(run_module(frozen_delete, {**TASK, "reuse_existing": reuse_existing}))

    assert result["changed"] is False
    assert result["delete"] == {}
    assert result["reused"] is False
    assert result["gone"] == ["/archive/a", "/archive/b.txt"]
    assert result["estimate"] is None
    assert writes(fake) == []


def test_some_paths_gone_one_delete_starts_over_the_rest_noting_the_others(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    nothing_at(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    present(fake, "/archive/c")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/b.txt")
    aggregates(fake, "/archive/c")
    started(fake, {"files": ["/b.txt", "/c"]})
    read_back(fake, record("12", "/b.txt", "/c"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a", "/archive/b.txt", "/archive/c"]}))

    assert result["changed"] is True
    assert result["gone"] == ["/archive/a"]
    assert result["delete"]["paths"] == ["/archive/b.txt", "/archive/c"]
    assert result["notes"] == ["/archive/a is not in the delete: nothing exists there"]


def test_one_path_left_is_sent_as_a_subtree(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a", kind="FS_FILE_TYPE_DIRECTORY")
    nothing_at(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a")
    started(fake, {"subtree": "/a"})
    read_back(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["delete"]["paths"] == ["/archive/a"]


def test_several_paths_are_sent_as_files_in_the_task_s_order(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/z", "/archive/a")
    started(fake, {"files": ["/z", "/a"]})
    read_back(fake, record("12", "/z", "/a"))

    succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/z", "/archive/a"]}))


def test_a_running_delete_covering_a_path_is_reused_and_nothing_is_sent(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a/one.txt")
    deletes_listed(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a/one.txt"]}))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["delete"] == shape("12", "/archive/a")
    assert result["gone"] == []
    assert writes(fake) == []


def test_run_again_at_once_the_delete_is_reused_and_a_removed_path_is_also_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    nothing_at(fake, "/archive/b.txt")
    deletes_listed(fake, record("12", "/a", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["delete"]["id"] == "12"
    assert result["gone"] == ["/archive/b.txt"]


def test_a_finished_delete_covering_a_path_made_again_counts_with_a_note(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake, record("12", "/a", state="FINISHED"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["notes"] == [
        (
            "/archive/a exists again after delete 12 FINISHED at 2026-12-09T10:05:00Z; the module does not delete what was made after a "
            "delete over it finished. Set reuse_existing=false, or remove that delete's record with state=absent, to delete it"
        )
    ]
    assert writes(fake) == []


def test_with_reuse_existing_false_a_finished_delete_does_not_count(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", deletes=(record("12", "/a", state="FINISHED"),))
    started(fake, {"subtree": "/a"}, delete_id="14")
    read_back(fake, record("14", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"], "reuse_existing": False}))

    assert result["changed"] is True
    assert result["reused"] is False
    assert result["delete"]["id"] == "14"


def test_with_reuse_existing_false_a_running_delete_still_counts(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"], "reuse_existing": False}))

    assert result["changed"] is False
    assert result["reused"] is True


@pytest.mark.parametrize(("reuse_existing", "reused"), [(True, True), (False, False)])
def test_a_gone_path_a_finished_delete_covers_is_gone_and_reused_only_with_reuse_existing(fake_api, run_module, reuse_existing, reused):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    nothing_at(fake, "/archive/a")
    nothing_at(fake, "/archive/b.txt")
    deletes_listed(fake, record("12", "/a", "/b.txt", state="FINISHED"))

    result = succeeded(run_module(frozen_delete, {**TASK, "reuse_existing": reuse_existing}))

    assert result["changed"] is False
    assert result["gone"] == ["/archive/a", "/archive/b.txt"]
    assert result["reused"] is reused
    assert result["delete"] == (shape("12", "/archive/a", "/archive/b.txt", state="FINISHED") if reused else {})


@pytest.mark.parametrize("state", ["CANCELED", "FAILED"])
def test_a_canceled_or_failed_delete_does_not_count_so_the_rest_is_deleted(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", deletes=(record("12", "/a", state=state, failure_message="stopped"),))
    started(fake, {"subtree": "/a"}, delete_id="14")
    read_back(fake, record("14", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is True
    assert result["delete"]["id"] == "14"


def test_a_delete_over_a_sibling_whose_name_extends_the_path_does_not_cover_it(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a/b", deletes=(record("12", "/a/bc"),))
    started(fake, {"subtree": "/a/b"}, delete_id="14")
    read_back(fake, record("14", "/a/b"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a/b"]}))

    assert result["changed"] is True


def test_of_two_counting_deletes_the_higher_id_compared_as_a_number_is_returned(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake, record("9", "/a"), record("10", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["reused"] is True
    assert result["delete"]["id"] == "10"


# A running freeze or thaw over a path to delete (FR-136)


def overlap(kind, job_id, job_paths, path):
    return (
        f"{kind} job {job_id} is in progress over {job_paths}, which overlap {path}; Qumulo Core starts no Frozen delete over files a "
        "freeze or thaw is working on. Wait for it to finish, or cancel it with qumulo.cluster.frozen_job state=canceled and wait for "
        "it to stop"
    )


@pytest.mark.parametrize(
    ("running", "message"),
    [
        (job("7", subtree="/a"), overlap("Freeze", "7", "/archive/a", "/archive/a")),
        (job("7", kind="THAW", subtree="/"), overlap("Thaw", "7", "/archive", "/archive/a")),
        (job("7", kind="THAW", subtree="/a/deep/file"), overlap("Thaw", "7", "/archive/a/deep/file", "/archive/a")),
        (job("7", subtree=None, files=["/x", "/a/deep"]), overlap("Freeze", "7", "/archive/x, /archive/a/deep", "/archive/a")),
    ],
    ids=["equal", "above", "below", "one of its files below"],
)
@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_running_job_that_overlaps_a_path_to_delete_is_refused(fake_api, run_module, running, message, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake)
    jobs_running(fake, {key: value for key, value in running.items() if value is not None})

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}, check_mode=check_mode)

    failed_with(result, message)
    assert writes(fake) == []


def test_a_path_at_a_running_job_s_exclusion_is_not_refused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", jobs=(job("7", subtree="/", exclude=["/a"]),))
    started(fake, {"subtree": "/a"})
    read_back(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is True


def test_a_path_under_a_running_job_s_exclusion_is_not_refused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a/one.txt", jobs=(job("7", subtree="/", exclude=["/a"]),))
    started(fake, {"subtree": "/a/one.txt"})
    read_back(fake, record("12", "/a/one.txt"))

    succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a/one.txt"]}))


def test_a_job_the_filtered_list_shows_ended_is_not_refused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", jobs=(job("7", subtree="/a", state="FINISHED"),))
    started(fake, {"subtree": "/a"})
    read_back(fake, record("12", "/a"))

    succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))


def test_the_running_job_is_found_on_a_later_page_after_an_empty_filtered_page(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake)
    following = f"{FROZEN}{UUID}/jobs/?state=IN_PROGRESS&limit=100&after=5"
    fake.expect("GET", JOBS_RUNNING, response=page(following=following))
    fake.expect("GET", following, response=page(job("7", subtree="/a")))

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]})

    failed_with(result, overlap("Freeze", "7", "/archive/a", "/archive/a"))


def test_the_deletes_are_read_through_an_empty_middle_page(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    following = f"{DELETES}?limit=100&after=9"
    fake.expect("GET", f"{DELETES}?limit=100", response=page(following=following))
    fake.expect("GET", following, response=page(record("12", "/a")))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["reused"] is True


# The estimate (FR-137)


def test_the_estimate_sums_each_path_s_aggregates_read_with_max_entries_0(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a", kind=DIRECTORY)
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", files="2", directories="1", capacity="300", archived=None)
    aggregates(fake, "/archive/b.txt", files="1", directories="0", capacity="50", archived="4096")
    started(fake, {"files": ["/a", "/b.txt"]})
    read_back(fake, record("12", "/a", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["estimate"] == {"files": 3, "directories": 1, "cluster_bytes": 350, "bucket_bytes": 4096}


def test_a_path_gone_between_its_attributes_and_its_aggregates_counts_as_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    fake.expect("GET", aggregates_path("/archive/a"), status=404, response=NO_SUCH_ENTRY)
    aggregates(fake, "/archive/b.txt")
    started(fake, {"subtree": "/b.txt"})
    read_back(fake, record("12", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["gone"] == ["/archive/a"]
    assert result["estimate"] == {"files": 1, "directories": 0, "cluster_bytes": 10, "bucket_bytes": 0}


def test_every_path_gone_by_its_aggregates_read_sends_nothing(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake)
    jobs_running(fake)
    fake.expect("GET", aggregates_path("/archive/a"), status=404, response=NO_SUCH_ENTRY)

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is False
    assert result["gone"] == ["/archive/a"]
    assert result["estimate"] is None
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_folder_and_a_frozen_file_are_each_read_alone_with_max_entries_0(fake_api, run_module, check_mode):
    """The aggregates read of a file answers its own counts, as a folder's does, only when max-entries is 0."""
    fake = fake_api(version="7.11.0")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a", kind=DIRECTORY)
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", files="2", directories="0", capacity="8192")
    aggregates(fake, "/archive/b.txt", files="1", directories="0", capacity="0", archived="5")
    if not check_mode:
        started(fake, {"files": ["/a", "/b.txt"]})
        read_back(fake, record("12", "/a", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK, check_mode=check_mode))

    assert result["estimate"] == {"files": 3, "directories": 0, "cluster_bytes": 8192, "bucket_bytes": 5}
    assert [request for request in sent(fake) if "/aggregates/" in request] == [
        f"GET {aggregates_path('/archive/a')}",
        f"GET {aggregates_path('/archive/b.txt')}",
    ]


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_file_alone_is_read_with_max_entries_0(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.0")
    frozen_listed(fake, bridge())
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/b.txt", files="1", directories="0", capacity="4096", archived=None)
    if not check_mode:
        started(fake, {"subtree": "/b.txt"})
        read_back(fake, record("12", "/b.txt"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/b.txt"]}, check_mode=check_mode))

    assert result["changed"] is True
    assert result["estimate"] == {"files": 1, "directories": 0, "cluster_bytes": 4096, "bucket_bytes": 0}


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
@pytest.mark.parametrize("kind", [DIRECTORY, FILE], ids=["a folder", "a file"])
def test_an_aggregates_read_answering_not_a_directory_is_refused_and_nothing_is_sent(fake_api, run_module, kind, check_mode):
    fake = fake_api(version="7.11.0")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a", kind=kind)
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    fake.expect("GET", aggregates_path("/archive/a"), status=400, response=NOT_A_DIRECTORY)

    result = run_module(frozen_delete, TASK, check_mode=check_mode)

    failed_with(
        result,
        "/archive/a could not be read as its first read found it: its aggregates read answered fs_not_a_directory_error, so something "
        "at or above it may have changed while this task read it. Nothing was deleted; look at what is at /archive/a now and run the "
        "task again",
    )
    assert writes(fake) == []


# The start and its answers (FR-138)


def test_a_start_is_read_back_by_id_and_returned_with_cluster_paths(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt", deletes=(record("10", "/old", state="FINISHED"),))
    started(fake, {"files": ["/a", "/b.txt"]}, delete_id=12)
    read_back(fake, record(12, "/a", "/b.txt", files_deleted="0", bytes_deleted="0", added_later="not ours"))

    result = succeeded(run_module(frozen_delete, TASK, diff=True))

    assert result["changed"] is True
    assert result["reused"] is False
    assert result["delete"] == shape("12", "/archive/a", "/archive/b.txt", files_deleted=0, bytes_deleted=0)
    assert result["gone"] == []
    assert result["diff"] == {"before": {"present": ["/archive/a", "/archive/b.txt"]}, "after": {"present": []}}
    assert "added_later" not in str(result)
    assert sent(fake)[-2:] == [f"POST {DELETES}", f"GET {DELETES}12"]


def test_a_404_while_the_list_showed_the_bridge_is_sent_again_every_5_seconds_until_it_starts(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=404, response=NOT_FOUND)
    # Before each resend, each path is read again and compared with its first read.
    present(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=404, response=NOT_FOUND)
    present(fake, "/archive/a")
    started(fake, {"subtree": "/a"})
    read_back(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is True
    assert fake_clock.sleeps == [5, 5]
    assert result["notes"] == ["Qumulo Core answered that the bridge was not found, as just after its create, so the start was sent again 2 times"]


def test_a_404_that_lasts_past_retry_timeout_fails_with_qumulo_core_s_message(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=404, response=NOT_FOUND)
    for _attempt in range(2):
        present(fake, "/archive/a")
        started(fake, {"subtree": "/a"}, status=404, response=NOT_FOUND)

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"], "retry_timeout": 10})

    assert result["failed"] is True
    assert "HTTP 404 frozen_api_not_found_error" in result["msg"]
    assert result.get("changed", False) is False


def test_a_400_for_a_path_gone_since_the_reads_is_sent_again_over_the_rest(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt", deletes=(record("10", "/old", state="FINISHED"),))
    gone = {"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"}
    started(fake, {"files": ["/a", "/b.txt"]}, status=400, response=gone)
    nothing_at(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake, record("10", "/old", state="FINISHED"))
    started(fake, {"subtree": "/b.txt"})
    read_back(fake, record("12", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["changed"] is True
    assert result["gone"] == ["/archive/a"]
    assert result["delete"]["paths"] == ["/archive/b.txt"]
    assert result["estimate"] == {"files": 1, "directories": 0, "cluster_bytes": 10, "bucket_bytes": 0}
    assert (
        "Qumulo Core answered the start 400; read again, /archive/a was gone or covered by another delete, so the start was sent once more "
        "over the rest" in result["notes"]
    )


def test_a_400_after_which_every_path_is_gone_reports_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    gone = {"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"}
    started(fake, {"subtree": "/a"}, status=400, response=gone)
    nothing_at(fake, "/archive/a")
    deletes_listed(fake)

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is False
    assert result["gone"] == ["/archive/a"]
    assert result["delete"] == {}
    assert result["estimate"] is None


def test_a_400_after_which_a_running_delete_covers_the_path_reports_it_reused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=400, response={"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"})
    present(fake, "/archive/a")
    deletes_listed(fake, record("13", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["delete"]["id"] == "13"


@pytest.mark.parametrize("second", [False, True], ids=["no path gone", "a second 400"])
def test_a_400_with_no_path_gone_or_a_second_400_is_passed_on(fake_api, run_module, second):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt")
    refused = {"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"}
    started(fake, {"files": ["/a", "/b.txt"]}, status=400, response=refused)
    if second:
        nothing_at(fake, "/archive/a")
        present(fake, "/archive/b.txt")
        deletes_listed(fake)
        started(fake, {"subtree": "/b.txt"}, status=400, response={**refused, "description": "Nothing exists at /archive/b.txt"})
    else:
        present(fake, "/archive/a")
        present(fake, "/archive/b.txt")
        deletes_listed(fake)

    result = run_module(frozen_delete, TASK)

    assert result["failed"] is True
    assert "HTTP 400 frozen_api_bad_request_error" in result["msg"]
    assert result.get("changed", False) is False


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        (409, {"error_class": "frozen_api_conflict_error", "description": "Freeze job 7 has stopped, but requests it already sent to AWS ..."}),
        (403, {"error_class": "api_permission_denied_error", "description": "Missing privilege PRIVILEGE_FS_DELETE_TREE_WRITE"}),
    ],
    ids=["409", "403"],
)
def test_a_409_or_a_403_is_passed_on_without_a_change(fake_api, run_module, status, answer):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=status, response=answer)

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]})

    assert result["failed"] is True
    assert f"HTTP {status} {answer['error_class']}" in result["msg"]
    assert result.get("changed", False) is False
    assert writes(fake) == [f"POST {DELETES}"]


# A lost start (FR-139)


def lost_start(fake, body):
    fake.expect("POST", DELETES, body=body, raises=LOST)


def test_a_lost_start_takes_the_one_new_delete_over_the_same_paths(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt", deletes=(record("10", "/a", "/b.txt", state="CANCELED"),))
    lost_start(fake, {"files": ["/a", "/b.txt"]})
    deletes_listed(fake, record("10", "/a", "/b.txt", state="CANCELED"), record("12", "/b.txt", "/a"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["changed"] is True
    assert result["reused"] is False
    assert result["delete"]["id"] == "12"
    assert RECONCILED in result["notes"]
    assert writes(fake) == [f"POST {DELETES}"]


def test_a_lost_start_with_several_new_deletes_takes_the_newest_with_a_warning(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    lost_start(fake, {"subtree": "/a"})
    deletes_listed(fake, record("12", "/a"), record("13", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["delete"]["id"] == "13"
    assert "Frozen delete 12 also started over the same paths after this task read the deletes; this task reports 13, the newest" in result["warnings"]


def test_a_lost_start_takes_no_delete_over_other_paths_or_below_the_noted_id(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", deletes=(record("10", "/b"),))
    lost_start(fake, {"subtree": "/a"})
    # The first read shows an older delete over the same path and a new one over others; then one over the same path.
    deletes_listed(fake, record("9", "/a", state="FINISHED"), record("10", "/b"), record("11", "/a", "/c"))
    deletes_listed(fake, record("9", "/a", state="FINISHED"), record("10", "/b"), record("11", "/a", "/c"), record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["delete"]["id"] == "12"
    assert fake_clock.sleeps == [5]


def test_a_lost_start_with_no_new_delete_within_retry_timeout_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    lost_start(fake, {"subtree": "/a"})
    for _read in range(3):
        deletes_listed(fake)

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"], "retry_timeout": 10})

    failed_with(result, LOST_START)
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert fake_clock.sleeps == [5, 5]


def test_a_lost_resend_after_a_400_is_read_back_with_the_paths_it_sent(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt")
    refused = {"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"}
    started(fake, {"files": ["/a", "/b.txt"]}, status=400, response=refused)
    nothing_at(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake, record("10", "/x", state="FINISHED"))
    lost_start(fake, {"subtree": "/b.txt"})
    deletes_listed(fake, record("10", "/x", state="FINISHED"), record("11", "/a", "/b.txt"), record("12", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["delete"]["id"] == "12"
    assert result["delete"]["paths"] == ["/archive/b.txt"]


def test_a_failed_read_back_after_the_start_carries_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"})
    fake.expect("GET", f"{DELETES}12", status=403, response={"error_class": "api_permission_denied_error", "description": "Missing privilege"})

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("; this task had already started Frozen delete 12")


# Check mode (FR-143)


def test_check_mode_predicts_the_start_with_its_paths_and_estimate_and_sends_no_write(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    nothing_at(fake, "/archive/gone")
    present(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", files="2", directories="1", capacity="20")
    aggregates(fake, "/archive/b.txt", files="1", capacity="5", archived="64")

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/gone", "/archive/a", "/archive/b.txt"]}, check_mode=True, diff=True))

    assert result["changed"] is True
    assert result["delete"] == {
        "mount_path": PATH,
        "id": None,
        "paths": ["/archive/a", "/archive/b.txt"],
        "state": None,
        "failure_message": None,
        "start_time": None,
        "end_time": None,
        "files_deleted": None,
        "bytes_deleted": None,
    }
    assert result["reused"] is False
    assert result["gone"] == ["/archive/gone"]
    assert result["estimate"] == {"files": 3, "directories": 1, "cluster_bytes": 25, "bucket_bytes": 64}
    assert result["diff"] == {"before": {"present": ["/archive/a", "/archive/b.txt"]}, "after": {"present": []}}
    assert writes(fake) == []


def test_check_mode_with_nothing_to_delete_reports_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}, check_mode=True, diff=True))

    assert result["changed"] is False
    assert result["diff"] == {"before": {"present": []}, "after": {"present": []}}


# Cancel (FR-140, FR-141)


def canceled_with(fake, delete_id, response=None, **answer):
    fake.expect("POST", f"{DELETES}{delete_id}/cancel", **({"response": response} | answer))


CANCEL_ID = {**CONNECTION, "state": "canceled", "mount_path": PATH, "delete_id": "12"}
CANCEL_PATHS = {**CONNECTION, "state": "canceled", "paths": ["/archive/a", "/archive/b.txt"]}


def test_cancel_by_delete_id_cancels_the_running_delete(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a"), record("12", "/b.txt"))
    canceled_with(fake, "12", record("12", "/b.txt", state="CANCELED"))

    result = succeeded(run_module(frozen_delete, CANCEL_ID, diff=True))

    assert result["changed"] is True
    assert result["deletes"] == [shape("12", "/archive/b.txt", state="CANCELED")]
    assert result["diff"] == {"before": {"12": {"state": "IN_PROGRESS"}}, "after": {"12": {"state": "CANCELED"}}}


def test_cancel_by_paths_takes_a_delete_over_part_of_them_and_not_one_over_more(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a/one.txt"), record("12", "/a", "/c"), record("13", "/b.txt"))
    canceled_with(fake, "11", record("11", "/a/one.txt", state="CANCELED"))
    canceled_with(fake, "13", record("13", "/b.txt", state="CANCELED"))

    result = succeeded(run_module(frozen_delete, CANCEL_PATHS))

    assert result["changed"] is True
    assert [found["id"] for found in result["deletes"]] == ["11", "13"]


@pytest.mark.parametrize(
    ("state", "note"),
    [
        ("CANCELED", None),
        ("FINISHED", "Frozen delete 12 is FINISHED, so there is nothing to cancel"),
        ("FAILED", "Frozen delete 12 is FAILED, so there is nothing to cancel"),
    ],
)
def test_cancel_of_an_ended_delete_is_no_change(fake_api, run_module, state, note):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state=state))

    result = succeeded(run_module(frozen_delete, CANCEL_ID))

    assert result["changed"] is False
    assert result.get("notes", []) == ([note] if note else [])
    assert writes(fake) == []


def test_cancel_of_an_id_the_bridge_does_not_list_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a"))

    result = succeeded(run_module(frozen_delete, CANCEL_ID))

    assert result["changed"] is False
    assert result["notes"] == ["the bridge at /archive lists no delete 12"]


def test_cancel_by_paths_that_no_delete_lies_within_is_no_change_naming_them(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/", state="FINISHED"))

    result = succeeded(run_module(frozen_delete, CANCEL_PATHS))

    assert result["changed"] is False
    assert result["deletes"] == []
    assert result["notes"] == ["no Frozen delete of the bridge at /archive lies within /archive/a, /archive/b.txt"]


@pytest.mark.parametrize(
    ("after", "note"),
    [
        ({"response": record("12", "/b.txt", state="FINISHED")}, "Frozen delete 12 is FINISHED, so there is nothing to cancel"),
        ({"response": record("12", "/b.txt", state="FAILED")}, "Frozen delete 12 is FAILED, so there is nothing to cancel"),
        ({"status": 404, "response": NOT_FOUND}, None),
    ],
    ids=["finished", "failed", "removed"],
)
def test_a_cancel_answered_409_is_read_back_by_id(fake_api, run_module, after, note):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt"))
    conflict = {"error_class": "frozen_api_conflict_error", "description": "Delete 12 has already finished, so there is nothing to cancel"}
    canceled_with(fake, "12", conflict, status=409)
    fake.expect("GET", f"{DELETES}12", **after)

    result = succeeded(run_module(frozen_delete, CANCEL_ID))

    assert result["changed"] is False
    assert result.get("notes", []) == ([note] if note else [])


def test_a_cancel_answered_409_for_a_delete_still_running_passes_the_409_on(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt"))
    conflict = {"error_class": "frozen_api_conflict_error", "description": "Delete 12 is busy"}
    canceled_with(fake, "12", conflict, status=409)
    read_back(fake, record("12", "/b.txt"))

    result = run_module(frozen_delete, CANCEL_ID)

    assert result["failed"] is True
    assert "HTTP 409 frozen_api_conflict_error: Delete 12 is busy" in result["msg"]


def test_a_cancel_answered_404_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt"))
    canceled_with(fake, "12", NOT_FOUND, status=404)

    result = succeeded(run_module(frozen_delete, CANCEL_ID))

    assert result["changed"] is False


def test_a_lost_cancel_is_sent_again_and_its_200_is_a_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt"))
    fake.expect("POST", f"{DELETES}12/cancel", raises=LOST)
    canceled_with(fake, "12", record("12", "/b.txt", state="CANCELED"))

    result = succeeded(run_module(frozen_delete, CANCEL_ID))

    assert result["changed"] is True


def test_a_failure_after_an_earlier_cancel_carries_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a"), record("13", "/b.txt"))
    canceled_with(fake, "11", record("11", "/a", state="CANCELED"))
    canceled_with(fake, "13", {"error_class": "api_permission_denied_error", "description": "Missing privilege"}, status=403)

    result = run_module(frozen_delete, CANCEL_PATHS)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("; this task had already canceled Frozen delete 11")


@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_a_mount_path_that_names_no_frozen_bridge_is_no_change(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge(OTHER, OTHER_UUID))

    result = succeeded(run_module(frozen_delete, {**CANCEL_ID, "state": state}))

    assert result["changed"] is False
    assert result["deletes"] == []
    assert result["notes"] == ["no Frozen bridge is at /archive"]


@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_paths_on_no_frozen_bridge_are_no_change(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake)

    result = succeeded(run_module(frozen_delete, {**CANCEL_PATHS, "state": state}))

    assert result["changed"] is False
    assert result["notes"] == ["no Frozen bridge holds /archive/a", "no Frozen bridge holds /archive/b.txt"]
    assert sent(fake) == [f"GET {FROZEN}"]


def test_check_mode_predicts_each_cancel_and_sends_none(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a"), record("13", "/b.txt", state="CANCELED"))

    result = succeeded(run_module(frozen_delete, CANCEL_PATHS, check_mode=True, diff=True))

    assert result["changed"] is True
    assert result["diff"] == {"before": {"11": {"state": "IN_PROGRESS"}}, "after": {"11": {"state": "CANCELED"}}}
    assert writes(fake) == []


# Removal of a record (FR-142)


REMOVE_ID = {**CANCEL_ID, "state": "absent"}
REMOVE_PATHS = {**CANCEL_PATHS, "state": "absent"}
STOPPING = {"error_class": "frozen_api_conflict_error", "description": "Delete 12 has stopped, and the cluster is still ending it; retry shortly"}


def removed(fake, delete_id, **answer):
    fake.expect("DELETE", f"{DELETES}{delete_id}", **({"status": 204, "response": b""} | answer))


@pytest.mark.parametrize("state", ["FINISHED", "CANCELED", "FAILED"])
def test_removal_of_an_ended_delete_s_record_is_a_change(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state=state))
    removed(fake, "12")

    result = succeeded(run_module(frozen_delete, REMOVE_ID, diff=True))

    assert result["changed"] is True
    assert result["deletes"] == [shape("12", "/archive/b.txt", state=state)]
    assert result["diff"]["after"] == {"12": {}}
    assert result["diff"]["before"]["12"]["state"] == state


def test_removal_again_once_the_record_is_gone_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake)

    result = succeeded(run_module(frozen_delete, REMOVE_ID))

    assert result["changed"] is False
    assert result["notes"] == ["the bridge at /archive lists no delete 12"]


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_removal_of_a_running_delete_is_refused_before_any_removal(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a", state="FINISHED"), record("13", "/b.txt"))

    result = run_module(frozen_delete, REMOVE_PATHS, check_mode=check_mode)

    failed_with(result, "Frozen delete 13 is in progress; cancel it first with state=canceled")
    assert writes(fake) == []


def test_the_stopping_409_is_sent_again_every_5_seconds_and_then_removed(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state="CANCELED"))
    removed(fake, "12", status=409, response=STOPPING)
    removed(fake, "12", status=409, response=STOPPING)
    removed(fake, "12")

    result = succeeded(run_module(frozen_delete, REMOVE_ID))

    assert result["changed"] is True
    assert fake_clock.sleeps == [5, 5]


def test_the_stopping_409_past_retry_timeout_fails_carrying_an_earlier_removal(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a", state="FINISHED"), record("12", "/b.txt", state="FAILED"))
    removed(fake, "11")
    for _attempt in range(3):
        removed(fake, "12", status=409, response=STOPPING)

    result = run_module(frozen_delete, {**REMOVE_PATHS, "retry_timeout": 10})

    assert result["failed"] is True
    assert "HTTP 409 frozen_api_conflict_error: Delete 12 has stopped" in result["msg"]
    assert result["msg"].endswith("; this task had already removed the record of Frozen delete 11")
    assert result["changed"] is True


def test_a_409_for_a_finished_delete_s_removal_is_passed_on_at_once(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state="FINISHED"))
    removed(fake, "12", status=409, response={"error_class": "frozen_api_conflict_error", "description": "Delete 12 is still in progress; cancel it first"})

    result = run_module(frozen_delete, REMOVE_ID)

    assert result["failed"] is True
    assert "HTTP 409 frozen_api_conflict_error" in result["msg"]


def test_a_removal_answered_404_reads_as_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state="FINISHED"))
    removed(fake, "12", status=404, response=NOT_FOUND)

    result = succeeded(run_module(frozen_delete, REMOVE_ID))

    assert result["changed"] is False


def test_a_lost_removal_that_the_list_shows_gone_is_changed_and_reconciled(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state="FINISHED"))
    fake.expect("DELETE", f"{DELETES}12", raises=LOST)
    deletes_listed(fake)

    result = succeeded(run_module(frozen_delete, REMOVE_ID))

    assert result["changed"] is True
    assert result["notes"] == [RECONCILED]


def test_a_lost_removal_still_listed_when_retry_timeout_ends_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt", state="FINISHED"))
    fake.expect("DELETE", f"{DELETES}12", raises=LOST)
    for _read in range(3):
        deletes_listed(fake, record("12", "/b.txt", state="FINISHED"))

    result = run_module(frozen_delete, {**REMOVE_ID, "retry_timeout": 10})

    failed_with(
        result,
        "the answer to the removal of Frozen delete 12's record was lost, and the bridge at /archive still lists it after retry_timeout; "
        "the removal may still take effect. Run the task again: it lists first",
    )
    assert result["changed"] is True
    assert result["maybe_applied"] is True


def test_check_mode_predicts_each_removal_and_sends_none(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("11", "/a", state="FINISHED"), record("13", "/b.txt", state="CANCELED"))

    result = succeeded(run_module(frozen_delete, REMOVE_PATHS, check_mode=True, diff=True))

    assert result["changed"] is True
    assert result["diff"]["after"] == {"11": {}, "13": {}}
    assert writes(fake) == []


# The result shape (FR-008, FR-144)


def test_a_response_field_outside_the_lists_never_reaches_a_result_or_a_diff(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake, record("12", "/a", secret_access_key="AKIA-not-for-a-result"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}, diff=True))

    assert "AKIA" not in str(result)
    assert set(result["delete"]) == {"mount_path", "id", "paths", "state", "failure_message", "start_time", "end_time", "files_deleted", "bytes_deleted"}


# What a start leaves out (FR-134, FR-135)


@pytest.mark.parametrize("state", ["FINISHED", "IN_PROGRESS"])
def test_a_start_leaves_out_a_path_a_delete_covers_and_sends_the_rest_noting_it(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake, record("12", "/a", state=state))
    jobs_running(fake)
    aggregates(fake, "/archive/b.txt")
    started(fake, {"subtree": "/b.txt"}, delete_id="14")
    read_back(fake, record("14", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["changed"] is True
    assert result["delete"]["paths"] == ["/archive/b.txt"]
    assert f"/archive/a is not in the delete: delete 12, {state}, covers it" in result["notes"]


def test_a_delete_under_a_path_does_not_cover_the_path(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", deletes=(record("12", "/a/b"),))
    started(fake, {"subtree": "/a"}, delete_id="14")
    read_back(fake, record("14", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is True
    assert result["delete"]["id"] == "14"


# A path replaced while the task read it


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
def test_a_path_replaced_between_the_reads_is_refused_and_nothing_is_sent(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", file_id="101")

    result = run_module(frozen_delete, TASK, check_mode=check_mode)

    failed_with(
        result,
        "/archive/a was replaced while this task read it: its first read found file ID 100, and its last read before the start "
        "found file ID 101. Nothing was deleted; look at what is at /archive/a now and run the task again",
    )
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])
@pytest.mark.parametrize(
    ("first", "files", "directories"), [(FILE, "0", "1"), (DIRECTORY, "1", "0")], ids=["a file replaced by a folder", "a folder replaced by a file"]
)
def test_a_path_replaced_by_another_kind_between_the_reads_is_refused(fake_api, run_module, first, files, directories, check_mode):
    fake = fake_api(version="7.11.0")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a", kind=first)
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", files=files, directories=directories, file_id="101")

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}, check_mode=check_mode)

    failed_with(
        result,
        "/archive/a was replaced while this task read it: its first read found file ID 100, and its last read before the start "
        "found file ID 101. Nothing was deleted; look at what is at /archive/a now and run the task again",
    )
    assert writes(fake) == []


def test_without_a_file_id_in_the_aggregates_the_path_is_read_again_before_the_start(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", file_id=None)
    fake.expect("GET", attributes_path("/archive/a"), response=attributes("/archive/a", kind=FILE, file_id="101"))

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]})

    assert result["failed"] is True
    assert result["msg"].startswith("/archive/a was replaced while this task read it")
    assert writes(fake) == []


def test_without_a_file_id_in_the_aggregates_an_unchanged_path_is_started(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", file_id=None)
    present(fake, "/archive/a")
    started(fake, {"subtree": "/a"})
    read_back(fake, record("12", "/a"))

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is True


def test_a_path_replaced_before_the_read_again_after_a_400_is_refused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt")
    started(
        fake, {"files": ["/a", "/b.txt"]}, status=400, response={"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"}
    )
    nothing_at(fake, "/archive/a")
    fake.expect("GET", attributes_path("/archive/b.txt"), response=attributes("/archive/b.txt", kind=FILE, file_id="101"))

    result = run_module(frozen_delete, TASK)

    assert result["failed"] is True
    assert result["msg"].startswith("/archive/b.txt was replaced while this task read it")
    assert result.get("changed", False) is False
    assert writes(fake) == [f"POST {DELETES}"]


# The answers that are not sent again, and the IDs compared


@pytest.mark.parametrize(
    ("status", "answer"),
    [
        (404, {"error_class": "http_not_found_error", "description": "No such route"}),
        (400, {"error_class": "decode_error", "description": "field 'subtree' not found"}),
    ],
    ids=["404 of another class", "400 of another class"],
)
def test_a_404_or_a_400_of_another_class_is_passed_on_without_a_resend(fake_api, run_module, status, answer):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=status, response=answer)

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]})

    assert result["failed"] is True
    assert f"HTTP {status} {answer['error_class']}" in result["msg"]
    assert result.get("changed", False) is False
    assert writes(fake) == [f"POST {DELETES}"]


def test_the_id_noted_before_a_lost_resend_is_the_highest_of_the_list_read_after_the_400(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt")
    started(
        fake, {"files": ["/a", "/b.txt"]}, status=400, response={"error_class": "frozen_api_bad_request_error", "description": "Nothing exists at /archive/a"}
    )
    nothing_at(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    # Another client's canceled delete over exactly the remaining path, listed before the resend.
    deletes_listed(fake, record("5", "/b.txt", state="CANCELED"))
    lost_start(fake, {"subtree": "/b.txt"})
    for _read in range(3):
        deletes_listed(fake, record("5", "/b.txt", state="CANCELED"))

    result = run_module(frozen_delete, {**TASK, "retry_timeout": 10})

    failed_with(result, LOST_START)
    assert result["maybe_applied"] is True


@pytest.mark.parametrize("given", ["012", " 12 "])
def test_delete_id_is_compared_as_a_number(fake_api, run_module, given):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    deletes_listed(fake, record("12", "/b.txt"))
    canceled_with(fake, "12", record("12", "/b.txt", state="CANCELED"))

    result = succeeded(run_module(frozen_delete, {**CANCEL_ID, "delete_id": given}))

    assert result["changed"] is True


def test_without_consent_a_start_is_refused_before_the_version_read(fake_api, run_module):
    fake = fake_api(version="7.10.3")

    result = run_module(frozen_delete, {key: value for key, value in TASK.items() if key != "allow_data_loss"})

    failed_with(result, CONSENT)
    assert [e for e in fake.log if e.path == "/v1/version"] == []


def test_a_path_replaced_before_a_resend_after_a_404_is_refused_with_one_start_sent(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=404, response=NOT_FOUND)
    fake.expect("GET", attributes_path("/archive/a"), response=attributes("/archive/a", kind=FILE, file_id="101"))

    result = run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]})

    failed_with(
        result,
        "/archive/a was replaced while this task read it: its first read found file ID 100, and its last read before the start "
        "found file ID 101. Nothing was deleted; look at what is at /archive/a now and run the task again",
    )
    assert writes(fake) == [f"POST {DELETES}"]


def test_a_path_gone_before_a_resend_after_a_404_is_dropped_and_the_rest_sent(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a", "/archive/b.txt")
    started(fake, {"files": ["/a", "/b.txt"]}, status=404, response=NOT_FOUND)
    nothing_at(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    started(fake, {"subtree": "/b.txt"})
    read_back(fake, record("12", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["changed"] is True
    assert result["gone"] == ["/archive/a"]
    assert result["delete"]["paths"] == ["/archive/b.txt"]
    assert "read again before the start was sent again, /archive/a was gone" in result["notes"]


def test_every_path_gone_before_a_resend_after_a_404_reports_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    a_start_reads(fake, "/archive/a")
    started(fake, {"subtree": "/a"}, status=404, response=NOT_FOUND)
    nothing_at(fake, "/archive/a")

    result = succeeded(run_module(frozen_delete, {**TASK, "paths": ["/archive/a"]}))

    assert result["changed"] is False
    assert result["gone"] == ["/archive/a"]
    assert result["delete"] == {}
    assert writes(fake) == [f"POST {DELETES}"]


def test_without_a_file_id_in_the_aggregates_a_path_the_attributes_read_finds_gone_is_left_out(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    frozen_listed(fake, bridge())
    present(fake, "/archive/a")
    present(fake, "/archive/b.txt")
    deletes_listed(fake)
    jobs_running(fake)
    aggregates(fake, "/archive/a", file_id=None)
    nothing_at(fake, "/archive/a")
    aggregates(fake, "/archive/b.txt")
    started(fake, {"subtree": "/b.txt"})
    read_back(fake, record("12", "/b.txt"))

    result = succeeded(run_module(frozen_delete, TASK))

    assert result["gone"] == ["/archive/a"]
    assert result["delete"]["paths"] == ["/archive/b.txt"]
