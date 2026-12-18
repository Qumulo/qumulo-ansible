# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.frozen_job, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.11.1 returns; error
classes and their messages are Qumulo Core's, and so are the refusals the module mirrors, which 7.11.0 spells the same."""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils import bridges
from ansible_collections.qumulo.cluster.plugins.modules import frozen_job
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_local_data import attributes, attributes_path

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))

FROZEN = "/v1/frozen/bridges/"
UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e05"
OTHER_UUID = "2c6a0b1e-6f4e-4d8b-9a51-0f3c2b7d1e06"
PATH = "/archive"
PROJECT = "/archive/projects/2024"
REPORT = "/archive/projects/2024/report.pdf"
JOBS = f"{FROZEN}{UUID}/jobs/"
DELETES = f"{FROZEN}{UUID}/deletes/"
NO_SUCH_ENTRY = {"error_class": "fs_no_such_entry_error", "description": "No such entry"}
NOT_SERVED = {"error_class": "frozen_api_not_found_error", "description": f"No bridge has filesystem UUID {UUID}"}

# The controller's current time, against which an AWS thaw's copies_readable_until is judged.
NOW = datetime(2026, 12, 9, 12, 0, 0, tzinfo=UTC)
READABLE = "2026-12-17T00:00:00Z"
EXPIRED = "2026-12-01T00:00:00Z"

# User story 7: freeze a finished project, then thaw one file of it for a week.
FREEZE = {**CONNECTION, "kind": "FREEZE", "paths": [PROJECT]}
THAW = {**CONNECTION, "kind": "THAW", "paths": [REPORT], "restore_days": 7}
AZURE_THAW = {**CONNECTION, "kind": "THAW", "paths": [REPORT]}

COUNTS = ("files_started", "bytes_started", "files_done", "bytes_done", "files_deleted", "bytes_deleted")
SKIPS = ("symlinks", "busy", "already_frozen", "not_frozen", "key_too_long", "key_holds_archive", "changed_while_archived", "key_holds_online_object")


@pytest.fixture(autouse=True)
def controller_clock(monkeypatch):
    monkeypatch.setattr(bridges, "utc_now", lambda: NOW)


def frozen(**fields):
    """A Frozen bridge on AWS as GET /v1/frozen/bridges/ lists it."""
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


def frozen_on_azure(**fields):
    return frozen(**{"provider": "AZURE", "archive_class": None, "restore_days_max": None, **fields})


def bridges_listed(fake, *found):
    fake.expect("GET", FROZEN, response={"entries": list(found) if found else [frozen()]})


def job(job_id, kind="FREEZE", state="FINISHED", paths=("/projects/2024",), exclude=(), as_files=False, **fields):
    """A freeze or thaw job as GET .../jobs/ lists it, its paths bridge-relative; Qumulo Core leaves out an unset field."""
    found = {
        "id": str(job_id),
        "kind": kind,
        "exclude": list(exclude),
        "state": state,
        "all_files_started": state != "IN_PROGRESS",
        "counts": dict.fromkeys(COUNTS, "1"),
        "skipped": dict.fromkeys(SKIPS, "0"),
        "start_time": "2026-12-01T10:00:00.123456789Z",
        "end_time": None if state == "IN_PROGRESS" else "2026-12-01T11:00:00.5Z",
        **({"files": list(paths)} if as_files or len(paths) > 1 else {"subtree": paths[0]}),
        **({"estimate": {"files": "3", "cluster_bytes": "4096", "bucket_bytes": "0"}} if kind == "FREEZE" else {}),
        **fields,
    }
    return {key: value for key, value in found.items() if value is not None}


def aws_thaw(job_id, state="FINISHED", paths=("/projects/2024/report.pdf",), readable=READABLE, **fields):
    until = readable if state != "IN_PROGRESS" else None
    return job(job_id, "THAW", state, paths, **{"priority": "STANDARD", "restore_days": 7, "copies_readable_until": until, **fields})


def azure_thaw(job_id, state="FINISHED", paths=("/projects/2024/report.pdf",), **fields):
    return job(job_id, "THAW", state, paths, **{"priority": "STANDARD", "tier": "HOT", **fields})


def jobs_listed(fake, *found):
    fake.expect("GET", f"{JOBS}?limit=100", response={"entries": list(found)})


def deletes_listed(fake, *found):
    fake.expect("GET", f"{DELETES}?state=IN_PROGRESS&limit=100", response={"entries": list(found)})


def frozen_delete(delete_id, *paths, **fields):
    return {"id": str(delete_id), **({"subtree": paths[0]} if len(paths) == 1 else {"files": list(paths)}), "state": "IN_PROGRESS", **fields}


def freeze_body(**fields):
    return {"kind": "FREEZE", "subtree": "/projects/2024", **fields}


def thaw_body(**fields):
    return {"kind": "THAW", "subtree": "/projects/2024/report.pdf", "restore_days": 7, **fields}


def started(fake, body, new_id="20", answer=None, deletes=()):
    """The reads and writes of a start after the lists: the running deletes, the POST and the read back by ID."""
    deletes_listed(fake, *deletes)
    fake.expect("POST", JOBS, body=body, status=202, response={"id": new_id, "monitor_uri": f"{JOBS}{new_id}"})
    fake.expect("GET", f"{JOBS}{new_id}", response=answer or job(new_id, body["kind"], "IN_PROGRESS"))


def sent(fake):
    """The requests the module made, apart from the version, node state and login reads every module makes."""
    return [f"{e.method} {e.path}" for e in fake.log if not e.background]


def writes(fake):
    return [e for e in fake.log if e.method != "GET" and not e.background]


def failed_with(result, message):
    assert result.get("failed") is True, result
    assert result["msg"] == message
    return result


def succeeded(result):
    assert not result.get("failed"), result.get("msg")
    return result


BOTH = pytest.mark.parametrize("check_mode", [False, True], ids=["real", "check mode"])


# The support floor (FR-001)


@pytest.mark.parametrize(
    "task",
    [FREEZE, {**CONNECTION, "state": "canceled", "kind": "THAW", "paths": [REPORT]}, {**CONNECTION, "state": "absent", "job_id": "3", "mount_path": PATH}],
    ids=["started", "canceled", "absent"],
)
@BOTH
def test_below_7_11_0_every_state_is_refused_before_any_request_but_the_version_read(fake_api, run_module, task, check_mode):
    fake = fake_api(version="7.10.3")

    result = run_module(frozen_job, task, check_mode=check_mode)

    failed_with(result, "managing bridges requires Qumulo Core 7.11.0 or later; qumulo.example.com runs 7.10.3")
    assert sent(fake) == []


def test_on_7_11_0_a_job_starts(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    bridges_listed(fake)
    jobs_listed(fake)
    started(fake, freeze_body())

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["changed"] is True


# Refusals before any request (FR-081, FR-082)


@pytest.mark.parametrize(
    ("task", "message"),
    [
        ({}, "state is started but all of the following are missing: kind, paths"),
        ({"state": "canceled"}, "state is canceled but any of the following are missing: job_id, paths"),
        ({"state": "absent"}, "state is absent but any of the following are missing: job_id, paths"),
        ({"state": "canceled", "paths": [PROJECT]}, "parameters are required together: kind, paths"),
        ({"state": "canceled", "job_id": "3"}, "missing parameter(s) required by 'job_id': mount_path"),
    ],
    ids=["started without either", "canceled without either", "absent without either", "paths without kind", "job_id without mount_path"],
)
def test_a_task_that_names_no_job_is_refused_by_its_options(fake_api, run_module, task, message):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_job, {**CONNECTION, **task})

    assert result.get("failed") is True, result
    assert message in result["msg"]
    assert sent(fake) == []


@pytest.mark.parametrize(
    ("task", "message"),
    [
        ({**FREEZE, "job_id": "3", "mount_path": PATH}, "job_id applies only to state=canceled and state=absent"),
        (
            {**CONNECTION, "state": "absent", "job_id": "3", "mount_path": PATH, "kind": "THAW", "paths": [REPORT]},
            "give job_id, or kind and paths, to name the jobs; not both",
        ),
        ({**FREEZE, "paths": ["archive/projects"]}, "paths 'archive/projects' must be an absolute path, such as /data/projects"),
        ({**FREEZE, "paths": ["/archive/../etc"]}, "paths '/archive/../etc' has an empty, '.' or '..' component"),
        ({**FREEZE, "exclude": ["/archive//x"]}, "exclude '/archive//x' has an empty, '.' or '..' component"),
        ({**CONNECTION, "state": "canceled", "job_id": "3", "mount_path": "archive"}, "mount_path 'archive' must be an absolute path, such as /data/projects"),
        ({**FREEZE, "paths": [f"{PATH}/f{n}" for n in range(257)]}, "Give 1 to 256 paths to cover, not 257"),
        ({**FREEZE, "exclude": [f"{PROJECT}/f{n}" for n in range(257)]}, "Give at most 256 paths to exclude, not 257"),
        ({**FREEZE, "paths": [PROJECT, f"{PROJECT}/"]}, f"The path {PROJECT} appears twice"),
        ({**FREEZE, "paths": [PROJECT, REPORT]}, f"The path {REPORT} lies under {PROJECT}, which is also in the list"),
        ({**FREEZE, "paths": [REPORT, PROJECT]}, f"The path {REPORT} lies under {PROJECT}, which is also in the list"),
        ({**FREEZE, "paths": [PATH, PROJECT]}, f"The path {PROJECT} lies under {PATH}, which is also in the list"),
        ({**FREEZE, "exclude": [PROJECT]}, f"The excluded path {PROJECT} isn't inside a directory the job covers"),
        ({**FREEZE, "exclude": ["/archive/projects/2023"]}, "The excluded path /archive/projects/2023 isn't inside a directory the job covers"),
        ({**FREEZE, "exclude": [REPORT, REPORT]}, f"The path {REPORT} appears twice"),
        ({**FREEZE, "exclude": [f"{PROJECT}/a", f"{PROJECT}/a/b"]}, f"The path {PROJECT}/a/b lies under {PROJECT}/a, which is also in the list"),
    ],
    ids=[
        "job_id with started",
        "job_id and paths",
        "a relative path",
        "dot dot",
        "an empty component in exclude",
        "a relative mount_path",
        "257 paths",
        "257 exclusions",
        "a path twice",
        "a later path under an earlier one",
        "an earlier path under a later one",
        "a path under the whole bridge",
        "an exclusion equal to a path",
        "an exclusion outside every path",
        "an exclusion twice",
        "nested exclusions",
    ],
)
@BOTH
def test_a_body_qumulo_core_would_refuse_is_refused_before_any_request(fake_api, run_module, task, message, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_job, task, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []


@pytest.mark.parametrize(
    ("task", "message"),
    [
        ({**FREEZE, "paths": []}, "Give 1 to 256 paths to cover, not 0"),
        ({**CONNECTION, "state": "canceled", "kind": "THAW", "paths": []}, "give at least one path, or job_id, to name the jobs"),
        ({**CONNECTION, "state": "absent", "kind": "THAW", "paths": []}, "give at least one path, or job_id, to name the jobs"),
    ],
    ids=["started", "canceled", "absent"],
)
@BOTH
def test_an_empty_paths_list_is_refused_in_every_state_before_any_request(fake_api, run_module, task, message, check_mode):
    fake = fake_api(version="7.11.1")

    result = run_module(frozen_job, task, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == []


# The bridge the paths lie on (FR-081)


@BOTH
def test_a_path_on_no_frozen_bridge_is_refused_after_the_frozen_list(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(mount_path="/vault"))

    result = run_module(frozen_job, FREEZE, check_mode=check_mode)

    failed_with(result, f"{PROJECT} is not on any Frozen bridge")
    assert sent(fake) == [f"GET {FROZEN}"]


@BOTH
def test_paths_on_two_frozen_bridges_are_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(), frozen(mount_path="/vault", filesystem_uuid=OTHER_UUID))

    result = run_module(frozen_job, {**FREEZE, "paths": [PROJECT, "/vault/2019"]}, check_mode=check_mode)

    failed_with(result, f"{PROJECT} and /vault/2019 lie on two Frozen bridges; give paths on one")
    assert sent(fake) == [f"GET {FROZEN}"]


@pytest.mark.parametrize("mount_path", ["/vault", "/nowhere"], ids=["another Frozen bridge", "no Frozen bridge"])
@BOTH
def test_a_path_on_another_bridge_than_mount_path_names_is_refused(fake_api, run_module, mount_path, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(), frozen(mount_path="/vault", filesystem_uuid=OTHER_UUID))

    result = run_module(frozen_job, {**FREEZE, "mount_path": mount_path}, check_mode=check_mode)

    failed_with(result, f"{PROJECT} lies on the Frozen bridge at {PATH}, not at {mount_path}")
    assert sent(fake) == [f"GET {FROZEN}"]


def test_mount_path_naming_the_bridge_the_paths_lie_on_is_taken(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    started(fake, freeze_body())

    result = succeeded(run_module(frozen_job, {**FREEZE, "mount_path": f"{PATH}/"}))

    assert result["job"]["mount_path"] == PATH


# Qumulo Core's body refusals that turn on the bridge, in its words and order (FR-082, FR-094)


AWS_FREEZE = "A freeze always puts files in the bridge's archive class, so it takes no tier, priority or restore_days"
AZURE_FREEZE = "A freeze always targets the Azure Archive tier, so it takes no tier, priority or restore_days"
AWS_TIER = "A thaw on AWS makes a temporary copy of each file, and the object stays in its archive class, so it takes no tier"
AWS_NO_DAYS = "A thaw on AWS needs restore_days: how many days, from 1 to 365, each file's restored copy stays readable"
AWS_DEEP_HIGH = "AWS restores nothing from DEEP_ARCHIVE at HIGH priority; give STANDARD or LOW"
AZURE_DAYS = "A thaw on Azure moves each file back to an online tier, where it stays, so it takes no restore_days"
AZURE_LOW = "Azure has no LOW priority; give STANDARD or HIGH"


@pytest.mark.parametrize(
    ("bridge", "task", "message"),
    [
        (frozen(), {**FREEZE, "tier": "HOT"}, AWS_FREEZE),
        (frozen(), {**FREEZE, "priority": "STANDARD"}, AWS_FREEZE),
        (frozen(), {**FREEZE, "restore_days": 1}, AWS_FREEZE),
        (frozen(), {**THAW, "tier": "COOL"}, AWS_TIER),
        (frozen(), {**THAW, "restore_days": None}, AWS_NO_DAYS),
        (frozen(), {**THAW, "restore_days": 0}, "Give restore_days from 1 to 365, not 0"),
        (frozen(), {**THAW, "restore_days": 366}, "Give restore_days from 1 to 365, not 366"),
        (frozen(archive_class="DEEP_ARCHIVE"), {**THAW, "priority": "HIGH"}, AWS_DEEP_HIGH),
        # Qumulo Core asks for restore_days before it judges the priority.
        (frozen(archive_class="DEEP_ARCHIVE"), {**THAW, "priority": "HIGH", "restore_days": None}, AWS_NO_DAYS),
        (frozen(), {**THAW, "tier": "HOT", "restore_days": None}, AWS_TIER),
        (frozen_on_azure(), {**FREEZE, "tier": "HOT"}, AZURE_FREEZE),
        (frozen_on_azure(), {**AZURE_THAW, "restore_days": 1}, AZURE_DAYS),
        (frozen_on_azure(), {**AZURE_THAW, "priority": "LOW"}, AZURE_LOW),
        (frozen_on_azure(), {**AZURE_THAW, "priority": "LOW", "restore_days": 1}, AZURE_DAYS),
        # The provider comes from the bridge: one with no provider field and no archive class is on Azure.
        (frozen_on_azure(provider=None), {**AZURE_THAW, "priority": "LOW"}, AZURE_LOW),
    ],
    ids=[
        "AWS freeze with tier",
        "AWS freeze with priority",
        "AWS freeze with restore_days",
        "AWS thaw with tier",
        "AWS thaw without restore_days",
        "restore_days 0",
        "restore_days 366",
        "HIGH on DEEP_ARCHIVE",
        "HIGH on DEEP_ARCHIVE without restore_days",
        "tier before restore_days",
        "Azure freeze with tier",
        "Azure thaw with restore_days",
        "Azure thaw at LOW",
        "restore_days before LOW",
        "no provider field",
    ],
)
@pytest.mark.parametrize("version", ["7.11.0", "7.11.1"])
@BOTH
def test_a_setting_the_bridge_s_cloud_or_the_kind_refuses_is_refused_in_qumulo_core_s_words(fake_api, run_module, bridge, task, message, version, check_mode):
    fake = fake_api(version=version)
    bridges_listed(fake, bridge)

    result = run_module(frozen_job, task, check_mode=check_mode)

    failed_with(result, message)
    assert sent(fake) == [f"GET {FROZEN}"]


@pytest.mark.parametrize("option", ["paths", "exclude"])
@BOTH
def test_a_path_over_2008_bytes_inside_the_bridge_is_refused(fake_api, run_module, option, check_mode):
    long_path = f"{PROJECT}/" + "x" * (2008 - len("projects/2024/"))
    too_long = long_path + "y"
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    task = {**FREEZE, "paths": [too_long]} if option == "paths" else {**FREEZE, "exclude": [too_long]}

    result = run_module(frozen_job, task, check_mode=check_mode)

    failed_with(result, f"The path {too_long} is too long; a path inside a bridge can be up to 2008 bytes")
    assert sent(fake) == [f"GET {FROZEN}"]


def test_a_path_of_2008_bytes_inside_the_bridge_is_sent(fake_api, run_module):
    long_path = f"{PROJECT}/" + "x" * (2008 - len("projects/2024/"))
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    started(fake, freeze_body(subtree=long_path[len(PATH) :]))

    succeeded(run_module(frozen_job, {**FREEZE, "paths": [long_path]}))


# What is sent (FR-081, FR-087)


@pytest.mark.parametrize(
    ("task", "body"),
    [
        (FREEZE, freeze_body()),
        ({**FREEZE, "paths": [PATH]}, freeze_body(subtree="/")),
        ({**FREEZE, "paths": [PROJECT, "/archive/projects/2023"]}, {"kind": "FREEZE", "files": ["/projects/2024", "/projects/2023"]}),
        ({**FREEZE, "exclude": [f"{PROJECT}/drafts"]}, freeze_body(exclude=["/projects/2024/drafts"])),
        (THAW, thaw_body()),
        ({**THAW, "priority": "LOW"}, thaw_body(priority="LOW")),
    ],
    ids=["one path as subtree", "the bridge's own path", "several as files", "an exclusion", "an AWS thaw", "an AWS thaw at LOW"],
)
def test_the_start_sends_bridge_relative_paths_and_only_the_settings_given(fake_api, run_module, task, body):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    started(fake, body)

    result = succeeded(run_module(frozen_job, task))

    assert result["changed"] is True
    assert result["reused"] is False


@pytest.mark.parametrize(
    ("task", "body"),
    [
        (AZURE_THAW, {"kind": "THAW", "subtree": "/projects/2024/report.pdf"}),
        ({**AZURE_THAW, "tier": "COOL", "priority": "HIGH"}, {"kind": "THAW", "subtree": "/projects/2024/report.pdf", "tier": "COOL", "priority": "HIGH"}),
        (FREEZE, freeze_body()),
    ],
    ids=["a thaw with Qumulo Core's defaults", "a thaw with tier and priority", "a freeze"],
)
def test_an_azure_bridge_s_job_is_sent_without_aws_settings(fake_api, run_module, task, body):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen_on_azure())
    jobs_listed(fake)
    started(fake, body)

    succeeded(run_module(frozen_job, task))


def test_a_started_job_is_read_back_by_id_and_returned_in_a_fixed_shape(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    answer = job("20", "FREEZE", "IN_PROGRESS", exclude=["/projects/2024/drafts"], secret_access_key="hidden", failure_reason="SOMETHING_NEW")
    started(fake, freeze_body(exclude=["/projects/2024/drafts"]), answer=answer)

    result = succeeded(run_module(frozen_job, {**FREEZE, "exclude": [f"{PROJECT}/drafts"]}, diff=True))

    assert result["changed"] is True
    assert result["reused"] is False
    found = result["job"]
    assert found["id"] == "20"
    assert found["mount_path"] == PATH
    assert found["paths"] == [PROJECT]
    assert found["exclude"] == [f"{PROJECT}/drafts"]
    assert found["estimate"] == {"files": 3, "cluster_bytes": 4096, "bucket_bytes": 0}
    assert found["counts"]["files_done"] == 1
    assert found["failure_reason"] == "OTHER"
    assert set(found) == {
        "mount_path",
        "id",
        "kind",
        "paths",
        "exclude",
        "state",
        "priority",
        "tier",
        "restore_days",
        "all_files_started",
        "estimate",
        "counts",
        "skipped",
        "failure_message",
        "failure_reason",
        "start_time",
        "end_time",
        "copies_readable_until",
    }
    assert "hidden" not in repr(result)
    assert result["diff"]["before"] == {}
    assert result["diff"]["after"]["paths"] == [PROJECT]
    assert result["diff"]["after"]["id"] is None
    assert sent(fake) == [f"GET {FROZEN}", f"GET {JOBS}?limit=100", f"GET {DELETES}?state=IN_PROGRESS&limit=100", f"POST {JOBS}", f"GET {JOBS}20"]


def test_every_page_of_jobs_is_read_past_an_empty_middle_page(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    second, third = f"{JOBS}?limit=100&after=4", f"{JOBS}?limit=100&after=5"
    fake.expect("GET", f"{JOBS}?limit=100", response={"entries": [job("4", "THAW", paths=("/x",))], "paging": {"next": second}})
    fake.expect("GET", second, response={"entries": [], "paging": {"next": third}})
    fake.expect("GET", third, response={"entries": [job("9")], "paging": {"next": ""}})

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["job"]["id"] == "9"


# Check mode (FR-083, FR-091)


def test_check_mode_reads_the_running_deletes_and_each_path_and_predicts_the_job_with_no_id(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    fake.expect("GET", attributes_path(PROJECT), response=attributes(PROJECT))
    fake.expect("GET", attributes_path(f"{PROJECT}/drafts"), status=404, response=NO_SUCH_ENTRY)

    result = succeeded(run_module(frozen_job, {**FREEZE, "exclude": [f"{PROJECT}/drafts"]}, check_mode=True, diff=True))

    assert result["changed"] is True
    assert result["reused"] is False
    assert result["job"]["id"] is None
    assert result["job"]["state"] is None
    assert result["job"]["paths"] == [PROJECT]
    assert result["job"]["kind"] == "FREEZE"
    assert result["diff"] == {"before": {}, "after": result["job"]}
    assert result["notes"] == [f"nothing exists at {PROJECT}/drafts yet, so Qumulo Core will refuse the start unless an earlier task creates it"]
    assert writes(fake) == []


def test_check_mode_with_a_counting_job_reports_it_and_reads_nothing_more(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("3"))

    result = succeeded(run_module(frozen_job, FREEZE, check_mode=True, diff=True))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["diff"]["before"] == result["diff"]["after"] == result["job"]
    assert sent(fake) == [f"GET {FROZEN}", f"GET {JOBS}?limit=100"]


def test_a_real_run_leaves_a_missing_path_to_qumulo_core(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    refusal = {"error_class": "frozen_api_bad_request_error", "description": f"Nothing exists at {PROJECT}"}
    fake.expect("POST", JOBS, body=freeze_body(), status=400, response=refusal)

    result = run_module(frozen_job, FREEZE)

    assert result["failed"] is True
    assert f"HTTP 400 frozen_api_bad_request_error: Nothing exists at {PROJECT}" in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


# When a matching job counts (FR-084, FR-085)


def test_a_matching_finished_freeze_is_returned_as_reused_and_nothing_is_sent(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("3"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["changed"] is False
    assert result["reused"] is True
    assert result["job"]["id"] == "3"
    assert result["job"]["paths"] == [PROJECT]
    assert sent(fake) == [f"GET {FROZEN}", f"GET {JOBS}?limit=100"]


@pytest.mark.parametrize(
    ("listed_job", "task"),
    [
        (job("3", as_files=True), FREEZE),
        (job("3", paths=("/projects/2023", "/projects/2024")), {**FREEZE, "paths": [PROJECT, "/archive/projects/2023"]}),
        (job("3", exclude=["/projects/2024/b", "/projects/2024/a"]), {**FREEZE, "exclude": [f"{PROJECT}/a", f"{PROJECT}/b"]}),
        (aws_thaw("3"), THAW),
        (aws_thaw("3", priority="HIGH"), {**THAW, "priority": "HIGH"}),
        (azure_thaw("3"), AZURE_THAW),
        (azure_thaw("3", tier="COOL"), {**AZURE_THAW, "tier": "COOL"}),
    ],
    ids=[
        "files of one against one path",
        "paths in another order",
        "exclusions in another order",
        "priority read as STANDARD",
        "a HIGH thaw",
        "tier read as HOT",
        "a COOL thaw",
    ],
)
def test_a_job_matches_on_kind_paths_exclusions_and_settings_whatever_their_form(fake_api, run_module, listed_job, task):
    fake = fake_api(version="7.11.1")
    on_azure = "tier" in listed_job
    bridges_listed(fake, frozen_on_azure() if on_azure else frozen())
    jobs_listed(fake, listed_job)

    result = succeeded(run_module(frozen_job, task))

    assert result["reused"] is True
    assert result["changed"] is False


@pytest.mark.parametrize(
    ("listed_job", "task", "body"),
    [
        (job("3", exclude=["/projects/2024/drafts"]), FREEZE, freeze_body()),
        (job("3"), {**FREEZE, "paths": [PROJECT, "/archive/projects/2023"]}, {"kind": "FREEZE", "files": ["/projects/2024", "/projects/2023"]}),
        (aws_thaw("3"), {**THAW, "restore_days": 30}, thaw_body(restore_days=30)),
        (aws_thaw("3"), {**THAW, "priority": "HIGH"}, thaw_body(priority="HIGH")),
        (aws_thaw("3", paths=("/projects/2024",)), THAW, thaw_body()),
    ],
    ids=["another exclusion", "another path set", "other restore_days", "another priority", "a thaw of another path"],
)
def test_a_job_that_differs_in_anything_compared_does_not_match(fake_api, run_module, listed_job, task, body):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, listed_job)
    started(fake, body)

    result = succeeded(run_module(frozen_job, task))

    assert result["reused"] is False
    assert result["changed"] is True


def test_an_azure_thaw_of_another_tier_does_not_match(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen_on_azure())
    jobs_listed(fake, azure_thaw("3", tier="COOL"))
    started(fake, {"kind": "THAW", "subtree": "/projects/2024/report.pdf"})

    result = succeeded(run_module(frozen_job, AZURE_THAW))

    assert result["reused"] is False


def test_reuse_existing_false_starts_a_job_over_a_matching_one(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("3"))
    started(fake, freeze_body())

    result = succeeded(run_module(frozen_job, {**FREEZE, "reuse_existing": False}))

    assert result["changed"] is True
    assert result["reused"] is False
    assert result["job"]["id"] == "20"


@pytest.mark.parametrize(
    ("running", "task"),
    [(job("3", "FREEZE", "IN_PROGRESS"), FREEZE), (aws_thaw("3", "IN_PROGRESS"), THAW)],
    ids=["a freeze", "a thaw"],
)
@BOTH
def test_reuse_existing_false_refuses_a_start_while_an_identical_job_runs(fake_api, run_module, running, task, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, running)

    result = run_module(frozen_job, {**task, "reuse_existing": False}, check_mode=check_mode)

    kind = running["kind"].capitalize()
    failed_with(
        result,
        f"{kind} job 3 over these paths is still in progress, and reuse_existing=false starts a job again only once it has ended. Wait for it to "
        "end, or cancel it with state=canceled",
    )
    assert sent(fake) == [f"GET {FROZEN}", f"GET {JOBS}?limit=100"]


@pytest.mark.parametrize("state", ["CANCELED", "FAILED"])
def test_reuse_existing_false_starts_a_job_over_an_identical_one_that_ended(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("3", "FREEZE", state))
    started(fake, freeze_body())

    result = succeeded(run_module(frozen_job, {**FREEZE, "reuse_existing": False}))

    assert result["job"]["id"] == "20"


# FR-085's table: one row per match, one column per later job of the other kind that covers it. Each case gives the
# bridge's cloud, the match, the later job's state (None for no later job) and the outcome: reused, a start, or FR-086's
# refusal of the later running job.


def freeze_over_project(job_id, state):
    return job(job_id, "FREEZE", state)


def thaw_over_project(cloud, job_id, state, **fields):
    maker = aws_thaw if cloud == "aws" else azure_thaw
    return maker(job_id, state, paths=("/projects/2024",), **fields)


FREEZE_TASK = FREEZE
AWS_THAW_TASK = {**THAW, "paths": [PROJECT]}
AZURE_THAW_TASK = {**AZURE_THAW, "paths": [PROJECT]}

TABLE = []
for column in (None, "FINISHED", "IN_PROGRESS", "CANCELED", "FAILED"):
    # The column a later job decides: a running one refuses through FR-086, a CANCELED or FAILED one decides nothing.
    later_running, later_finished = column == "IN_PROGRESS", column == "FINISHED"
    for cloud in ("aws", "azure"):
        for match_kind in ("FREEZE", "THAW"):
            for match_state in ("IN_PROGRESS", "FINISHED", "CANCELED", "FAILED"):
                if match_kind == "FREEZE" and cloud == "aws" and match_state in ("IN_PROGRESS", "FINISHED"):
                    outcome = "reused"
                elif match_state in ("CANCELED", "FAILED"):
                    outcome = "refused" if later_running else "started"
                elif later_running:
                    outcome = "refused"
                elif match_state == "IN_PROGRESS":
                    outcome = "reused"
                else:
                    outcome = "started" if later_finished else "reused"
                TABLE.append((cloud, match_kind, match_state, column, outcome))


@pytest.mark.parametrize(("cloud", "match_kind", "match_state", "later", "outcome"), TABLE, ids=["-".join(str(part) for part in case) for case in TABLE])
def test_fr_085_table(fake_api, run_module, cloud, match_kind, match_state, later, outcome):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen() if cloud == "aws" else frozen_on_azure())
    if match_kind == "FREEZE":
        match, task, body = freeze_over_project("3", match_state), FREEZE_TASK, freeze_body()
        later_job = thaw_over_project(cloud, "4", later) if later else None
    else:
        match = thaw_over_project(cloud, "3", match_state)
        task = AWS_THAW_TASK if cloud == "aws" else AZURE_THAW_TASK
        body = thaw_body(subtree="/projects/2024") if cloud == "aws" else {"kind": "THAW", "subtree": "/projects/2024"}
        later_job = freeze_over_project("4", later) if later else None
    jobs_listed(fake, *[found for found in (match, later_job) if found])
    if outcome == "started":
        started(fake, body)

    result = run_module(frozen_job, task)

    if outcome == "refused":
        failed_with(
            result,
            f"{later_job['kind'].capitalize()} job 4 is in progress over {PROJECT}; a second job would skip as busy the files it has not finished, and "
            "act on those it has. Wait for it to end, or cancel it with state=canceled",
        )
        assert writes(fake) == []
        return
    succeeded(result)
    assert result["reused"] is (outcome == "reused")
    assert result["job"]["id"] == ("3" if outcome == "reused" else "20")


@pytest.mark.parametrize(
    ("readable", "outcome"),
    [(READABLE, "reused"), (EXPIRED, "started"), (None, "started"), ("2026-12-09T12:00:00Z", "started")],
    ids=["readable", "expired by the controller's clock", "no copies_readable_until", "expiring now"],
)
def test_a_finished_aws_thaw_counts_only_while_its_copies_are_readable(fake_api, run_module, readable, outcome):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("3", readable=readable))
    if outcome == "started":
        started(fake, thaw_body())

    result = succeeded(run_module(frozen_job, THAW))

    assert result["reused"] is (outcome == "reused")


def test_an_aws_thaw_followed_by_a_finished_freeze_over_it_stops_counting_though_its_copies_are_readable(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("3"), job("4", paths=("/projects",)))
    started(fake, thaw_body())

    result = succeeded(run_module(frozen_job, THAW))

    assert result["reused"] is False


@pytest.mark.parametrize(
    "later",
    [
        aws_thaw("4", paths=("/projects/2024/other.pdf",)),
        job("4", paths=("/projects/2024/report",)),
        job("4", paths=("/projects",), exclude=["/projects/2024"]),
        job("4", "FREEZE", "CANCELED", paths=("/projects",)),
    ],
    ids=["a later thaw of a sibling", "a later freeze of a path its own path only starts like", "a later freeze that excludes it", "a later canceled freeze"],
)
def test_an_aws_thaw_keeps_counting_after_a_later_job_that_does_not_cover_it(fake_api, run_module, later):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("3"), later)

    result = succeeded(run_module(frozen_job, THAW))

    assert result["reused"] is True
    assert result["job"]["id"] == "3"


def test_a_thaw_followed_by_a_freeze_of_part_of_its_paths_keeps_counting(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    thaw_two = {**THAW, "paths": [REPORT, "/archive/projects/2024/notes.txt"]}
    jobs_listed(fake, aws_thaw("3", paths=("/projects/2024/report.pdf", "/projects/2024/notes.txt")), job("4", paths=("/projects/2024/report.pdf",)))

    result = succeeded(run_module(frozen_job, thaw_two))

    assert result["reused"] is True


def test_an_azure_thaw_followed_by_a_later_canceled_freeze_keeps_counting(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen_on_azure())
    jobs_listed(fake, azure_thaw("3"), job("4", "FREEZE", "CANCELED", paths=("/projects",)))

    result = succeeded(run_module(frozen_job, AZURE_THAW))

    assert result["reused"] is True


def test_a_later_job_is_the_one_with_the_higher_id_compared_as_a_number(fake_api, run_module):
    # As strings, "10" sorts before "9", so the freeze would read as earlier than the thaw and the thaw would count.
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("9"), job("10", paths=("/projects",)))
    started(fake, thaw_body())

    result = succeeded(run_module(frozen_job, THAW))

    assert result["reused"] is False


def test_of_two_counting_matches_the_higher_id_is_returned(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("9"), job("10", "FREEZE", "IN_PROGRESS"), job("8"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["job"]["id"] == "10"


def test_a_freeze_task_and_a_thaw_task_over_nested_paths_start_jobs_only_on_the_first_run(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    # The first run: the freeze starts, finishes before the thaw task runs, and the thaw starts.
    bridges_listed(fake)
    jobs_listed(fake)
    started(fake, freeze_body(), new_id="1")
    bridges_listed(fake)
    jobs_listed(fake, job("1"))
    started(fake, thaw_body(), new_id="2", answer=aws_thaw("2", "IN_PROGRESS"))
    # The second and third runs: the freeze still counts, since a thaw leaves an AWS object archived and this one covers
    # only one file of it, and the thaw counts while its copies are readable.
    for _run in range(2):
        bridges_listed(fake)
        jobs_listed(fake, job("1"), aws_thaw("2"))
        bridges_listed(fake)
        jobs_listed(fake, job("1"), aws_thaw("2"))

    runs = [(run_module(frozen_job, FREEZE), run_module(frozen_job, THAW)) for _run in range(3)]

    assert [(freeze["changed"], thaw["changed"]) for freeze, thaw in runs] == [(True, True), (False, False), (False, False)]
    assert len(writes(fake)) == 2


# A running job that does not match (FR-086)


@pytest.mark.parametrize(
    ("running", "task", "message_paths"),
    [
        (job("5", "FREEZE", "IN_PROGRESS"), THAW, PROJECT),
        (aws_thaw("5", "IN_PROGRESS"), FREEZE, REPORT),
        (job("5", "FREEZE", "IN_PROGRESS", paths=("/projects",), exclude=["/projects/2024"]), THAW, "/archive/projects"),
        (
            job("5", "FREEZE", "IN_PROGRESS", paths=("/projects/2023", "/projects/2024")),
            {**FREEZE, "paths": [PROJECT, "/archive/projects/2022"]},
            "/archive/projects/2023, /archive/projects/2024",
        ),
    ],
    ids=["a thaw under a running freeze", "a freeze over a running thaw", "the running job's exclusion ignored", "another freeze over part"],
)
@BOTH
def test_a_start_over_paths_a_running_job_overlaps_is_refused_before_any_write(fake_api, run_module, running, task, message_paths, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, running)

    result = run_module(frozen_job, task, check_mode=check_mode)

    kind = running["kind"].capitalize()
    failed_with(
        result,
        f"{kind} job 5 is in progress over {message_paths}; a second job would skip as busy the files it has not finished, and act on those it has. Wait "
        "for it to end, or cancel it with state=canceled",
    )
    assert sent(fake) == [f"GET {FROZEN}", f"GET {JOBS}?limit=100"]


def test_a_running_job_over_a_sibling_path_does_not_refuse_the_start(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("5", "FREEZE", "IN_PROGRESS", paths=("/projects/2024b",)))
    started(fake, freeze_body())

    succeeded(run_module(frozen_job, FREEZE))


# A running Frozen delete (FR-093)


@pytest.mark.parametrize(
    ("delete_paths", "task", "message"),
    [
        (("/projects/2024",), FREEZE, f"Frozen delete 6 is deleting {PROJECT}; wait for it to end"),
        (("/projects",), FREEZE, "Frozen delete 6 is deleting /archive/projects; wait for it to end"),
        (
            ("/old", "/projects/2024/drafts"),
            FREEZE,
            f"Frozen delete 6 is deleting {PROJECT}/drafts; wait for it to end, or leave {PROJECT}/drafts out of the job with exclude",
        ),
    ],
    ids=["equal", "above", "strictly under, with the exclude clause"],
)
@BOTH
def test_a_start_over_a_running_frozen_delete_is_refused_before_any_write(fake_api, run_module, delete_paths, task, message, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake, frozen_delete("6", *delete_paths))

    result = run_module(frozen_job, task, check_mode=check_mode)

    failed_with(result, message)
    assert writes(fake) == []


@pytest.mark.parametrize("deleted", ["/projects/2024/drafts", "/projects/2024/drafts/old"], ids=["at the exclusion", "under the exclusion"])
def test_a_running_delete_at_or_under_an_exclusion_does_not_refuse_the_start(fake_api, run_module, deleted):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    started(fake, freeze_body(exclude=["/projects/2024/drafts"]), deletes=[frozen_delete("6", deleted)])

    succeeded(run_module(frozen_job, {**FREEZE, "exclude": [f"{PROJECT}/drafts"]}))


def test_a_running_delete_found_on_a_later_page_after_an_empty_one_is_refused(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    second = f"{DELETES}?state=IN_PROGRESS&limit=100&after=3"
    fake.expect("GET", f"{DELETES}?state=IN_PROGRESS&limit=100", response={"entries": [], "paging": {"next": second}})
    fake.expect("GET", second, response={"entries": [frozen_delete("6", "/projects/2024")]})

    result = run_module(frozen_job, FREEZE)

    failed_with(result, f"Frozen delete 6 is deleting {PROJECT}; wait for it to end")


def test_a_counting_job_is_returned_as_reused_without_reading_the_deletes(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("3", "FREEZE", "IN_PROGRESS"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["reused"] is True
    assert sent(fake) == [f"GET {FROZEN}", f"GET {JOBS}?limit=100"]


def test_qumulo_core_s_conflict_for_a_delete_started_after_the_reads_reaches_the_task(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    conflict = {"error_class": "frozen_api_conflict_error", "description": f"Delete 6 is deleting {PROJECT}. Wait for it to end."}
    fake.expect("POST", JOBS, body=freeze_body(), status=409, response=conflict)

    result = run_module(frozen_job, FREEZE)

    assert result["failed"] is True
    assert f"HTTP 409 frozen_api_conflict_error: Delete 6 is deleting {PROJECT}. Wait for it to end." in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 1


# A start Qumulo Core answered with nothing started, and a lost answer (FR-087)


def test_a_start_answered_404_just_after_the_bridge_s_create_is_sent_again_every_5_seconds(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    for _attempt in range(2):
        fake.expect("POST", JOBS, body=freeze_body(), status=404, response=NOT_SERVED)
    fake.expect("POST", JOBS, body=freeze_body(), status=202, response={"id": "20"})
    fake.expect("GET", f"{JOBS}20", response=job("20", "FREEZE", "IN_PROGRESS"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["changed"] is True
    assert result["job"]["id"] == "20"
    assert fake_clock.sleeps.count(5) == 2
    assert result["notes"] == ["Qumulo Core did not serve the bridge yet, as just after its create, so the start waited and was sent again 2 times"]


def test_a_start_answered_404_until_retry_timeout_ends_fails_with_qumulo_core_s_message_and_no_change(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    # Sends at 0, 5 and 10 seconds; the next would come after the 12 seconds of retry_timeout.
    for _attempt in range(3):
        fake.expect("POST", JOBS, body=freeze_body(), status=404, response=NOT_SERVED)

    result = run_module(frozen_job, {**FREEZE, "retry_timeout": 12})

    assert result["failed"] is True
    assert f"HTTP 404 frozen_api_not_found_error: No bridge has filesystem UUID {UUID}" in result["msg"]
    assert result.get("changed", False) is False
    assert len(writes(fake)) == 3


def lost_start(fake, listed_before=(), body=None):
    bridges_listed(fake)
    jobs_listed(fake, *listed_before)
    deletes_listed(fake)
    fake.expect("POST", JOBS, body=body or freeze_body(), raises=LOST)


def test_a_lost_start_is_read_back_and_one_new_matching_job_is_this_task_s(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    lost_start(fake, [job("9", "THAW", paths=("/x",)), job("10", "THAW", paths=("/y",))])
    jobs_listed(fake, job("9", "THAW", paths=("/x",)), job("10", "THAW", paths=("/y",)), job("11", "FREEZE", "IN_PROGRESS"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["changed"] is True
    assert result["reused"] is False
    assert result["job"]["id"] == "11"
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert len(writes(fake)) == 1


def test_a_lost_start_after_which_several_new_matching_jobs_are_listed_takes_the_newest_and_warns(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    lost_start(fake)
    jobs_listed(fake, job("11", "FREEZE", "IN_PROGRESS"), job("12", "FREEZE", "IN_PROGRESS"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["job"]["id"] == "12"
    assert result["warnings"] == ["job 11 over these paths was also listed after the start's answer was lost; job 12, the newest, is taken as this task's"]


LOST_NO_JOB = "no new job over these paths was listed; the start may not have reached the cluster. Run the task again: it lists first"


def test_a_lost_start_after_which_no_new_matching_job_appears_fails_as_maybe_applied(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.1")
    lost_start(fake, [job("9", "THAW", paths=("/x",)), job("10", "FREEZE", "CANCELED")])
    # Read back at 0, 5 and 10 seconds of the 10 of retry_timeout. A job with another path set, and the canceled job 10,
    # which is not above the highest ID listed before the start, are not this task's.
    for _read in range(3):
        jobs_listed(fake, job("9", "THAW", paths=("/x",)), job("10", "FREEZE", "CANCELED"), job("11", "FREEZE", "IN_PROGRESS", paths=("/other",)))

    result = run_module(frozen_job, {**FREEZE, "retry_timeout": 10})

    failed_with(result, LOST_NO_JOB)
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert len(writes(fake)) == 1


def test_a_lost_start_s_failed_read_back_fails_as_maybe_applied(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    lost_start(fake)
    fake.expect("GET", f"{JOBS}?limit=100", status=403, response={"error_class": "permission_denied_error", "description": "no"})

    result = run_module(frozen_job, FREEZE)

    assert result["failed"] is True
    assert "reading back failed" in result["msg"]
    assert result["changed"] is True
    assert result["maybe_applied"] is True


def test_a_failed_read_back_after_a_start_carries_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    fake.expect("POST", JOBS, body=freeze_body(), status=202, response={"id": "20"})
    fake.expect("GET", f"{JOBS}20", status=403, response={"error_class": "permission_denied_error", "description": "no"})

    result = run_module(frozen_job, FREEZE)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("; this task had already started job 20")


OTHER_404 = {"error_class": "http_not_found_error", "description": "No such route"}


def test_a_start_answered_another_404_is_not_sent_again(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)
    deletes_listed(fake)
    fake.expect("POST", JOBS, body=freeze_body(), status=404, response=OTHER_404)

    result = run_module(frozen_job, FREEZE)

    assert result["failed"] is True
    assert result["status"] == 404
    assert result["error_class"] == "http_not_found_error"
    assert len(writes(fake)) == 1


# Canceling (FR-088)


CANCEL_BY_ID = {**CONNECTION, "state": "canceled", "mount_path": PATH, "job_id": "5"}
CANCEL_THAW = {**CONNECTION, "state": "canceled", "kind": "THAW", "paths": [REPORT]}


def cancel(fake, job_id, **answer):
    fake.expect("POST", f"{JOBS}{job_id}/cancel", **({"response": aws_thaw(job_id, "CANCELED")} | answer))


def test_canceling_a_running_job_by_id_cancels_it_and_reports_the_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))
    cancel(fake, "5")

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID, diff=True))

    assert result["changed"] is True
    assert [found["state"] for found in result["jobs"]] == ["CANCELED"]
    assert result["diff"] == {"before": {"5": {"state": "IN_PROGRESS"}}, "after": {"5": {"state": "CANCELED"}}}


def test_canceling_again_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "CANCELED"))

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID))

    assert result["changed"] is False
    assert "notes" not in result
    assert writes(fake) == []


@pytest.mark.parametrize("state", ["FINISHED", "FAILED"])
def test_canceling_an_ended_job_is_no_change_with_a_note_naming_its_state(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", state))

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID))

    assert result["changed"] is False
    assert result["notes"] == [f"job 5 is {state}, so there is nothing to cancel"]
    assert writes(fake) == []


@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_a_job_id_the_bridge_does_not_list_is_no_change(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("4", "IN_PROGRESS"))

    result = succeeded(run_module(frozen_job, {**CANCEL_BY_ID, "state": state, "job_id": "99"}))

    assert result["changed"] is False
    assert result["jobs"] == []
    assert result["notes"] == ["the bridge at /archive lists no job 99"]


@pytest.mark.parametrize(("state", "verb"), [("canceled", "cancel"), ("absent", "remove")])
@BOTH
def test_a_job_id_on_a_mount_path_that_holds_no_frozen_bridge_is_no_change(fake_api, run_module, state, verb, check_mode):
    # As after the bridge's delete, which takes its jobs' records with it, so a play that tidies them can run again.
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)

    result = succeeded(run_module(frozen_job, {**CANCEL_BY_ID, "state": state, "mount_path": "/vault"}, check_mode=check_mode))

    assert result["changed"] is False
    assert result["jobs"] == []
    assert result["notes"] == [f"no Frozen bridge is at /vault, so there is no job to {verb}"]
    assert sent(fake) == [f"GET {FROZEN}"]


def test_a_cancel_answered_404_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))
    cancel(fake, "5", status=404, response={"error_class": "frozen_api_not_found_error", "description": "no job 5"})

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID))

    assert result["changed"] is False
    assert result["notes"] == ["the bridge at /archive lists no job 5"]


@pytest.mark.parametrize(
    ("read_back", "outcome"),
    [
        ({"response": aws_thaw("5", "FINISHED")}, "job 5 is FINISHED, so there is nothing to cancel"),
        ({"response": aws_thaw("5", "FAILED")}, "job 5 is FAILED, so there is nothing to cancel"),
        ({"status": 404, "response": {"error_class": "frozen_api_not_found_error", "description": "no job 5"}}, "the bridge at /archive lists no job 5"),
        ({"response": aws_thaw("5", "IN_PROGRESS")}, None),
    ],
    ids=["finished meanwhile", "failed meanwhile", "removed meanwhile", "still running"],
)
def test_a_cancel_answered_409_is_read_back_by_id(fake_api, run_module, read_back, outcome):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))
    refusal = {"error_class": "frozen_api_conflict_error", "description": "Job 5 has already finished, so there is nothing to cancel"}
    cancel(fake, "5", status=409, response=refusal)
    fake.expect("GET", f"{JOBS}5", **read_back)

    result = run_module(frozen_job, CANCEL_BY_ID)

    if outcome is None:
        assert result["failed"] is True
        assert "HTTP 409 frozen_api_conflict_error: Job 5 has already finished" in result["msg"]
        return
    succeeded(result)
    assert result["changed"] is False
    assert result["notes"] == [outcome]


def test_a_real_run_s_diff_and_jobs_show_only_the_cancels_that_landed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"), aws_thaw("6", "IN_PROGRESS"), aws_thaw("7", "IN_PROGRESS"))
    cancel(fake, "5")
    refusal = {"error_class": "frozen_api_conflict_error", "description": "Job 6 has already finished, so there is nothing to cancel"}
    cancel(fake, "6", status=409, response=refusal)
    fake.expect("GET", f"{JOBS}6", response=aws_thaw("6", "FINISHED"))
    cancel(fake, "7", status=404, response={"error_class": "frozen_api_not_found_error", "description": "no job 7"})

    result = succeeded(run_module(frozen_job, CANCEL_THAW, diff=True))

    assert result["changed"] is True
    assert result["notes"] == ["job 6 is FINISHED, so there is nothing to cancel", "the bridge at /archive lists no job 7"]
    assert result["diff"] == {"before": {"5": {"state": "IN_PROGRESS"}}, "after": {"5": {"state": "CANCELED"}}}
    assert [(found["id"], found["state"]) for found in result["jobs"]] == [("5", "CANCELED"), ("6", "FINISHED"), ("7", "IN_PROGRESS")]


def test_a_real_run_s_diff_shows_no_cancel_when_none_landed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))
    cancel(fake, "5", status=404, response={"error_class": "frozen_api_not_found_error", "description": "no job 5"})

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID, diff=True))

    assert result["changed"] is False
    assert result["diff"] == {"before": {}, "after": {}}


def test_a_lost_cancel_is_sent_again_and_its_200_for_the_canceled_job_is_a_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))
    cancel(fake, "5", raises=LOST)
    cancel(fake, "5")

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID))

    assert result["changed"] is True
    assert len(writes(fake)) == 2


def test_canceling_by_kind_and_paths_matches_a_thaw_whose_settings_the_task_leaves_out(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS", priority="HIGH", restore_days=30), job("6", "FREEZE", "IN_PROGRESS", paths=("/projects/2024/report.pdf",)))
    cancel(fake, "5")

    result = succeeded(run_module(frozen_job, CANCEL_THAW))

    assert result["changed"] is True
    assert [found["id"] for found in result["jobs"]] == ["5"]


@pytest.mark.parametrize(
    ("exclude", "removed_ids"),
    [(None, ["5", "6"]), ([], ["6"]), ([f"{PROJECT}/keep"], ["5"])],
    ids=["exclude not given", "exclude given empty", "exclude given"],
)
def test_a_removal_by_kind_and_paths_compares_exclusions_only_when_the_task_gives_them(fake_api, run_module, exclude, removed_ids):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("5", exclude=["/projects/2024/keep"]), job("6"))
    for job_id in removed_ids:
        removed(fake, job_id)
    task = {**CONNECTION, "state": "absent", "kind": "FREEZE", "paths": [PROJECT], **({} if exclude is None else {"exclude": exclude})}

    result = succeeded(run_module(frozen_job, task))

    assert [found["id"] for found in result["jobs"]] == removed_ids


def test_a_start_without_exclude_excludes_nothing_and_matches_a_job_with_no_exclusions(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("5", exclude=["/projects/2024/keep"]), job("6"))

    result = succeeded(run_module(frozen_job, FREEZE))

    assert result["reused"] is True
    assert result["job"]["id"] == "6"


def test_canceling_by_kind_and_paths_compares_the_settings_the_task_gives(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS", priority="HIGH"), aws_thaw("6", "IN_PROGRESS"))
    cancel(fake, "6")

    result = succeeded(run_module(frozen_job, {**CANCEL_THAW, "priority": "STANDARD"}))

    assert [found["id"] for found in result["jobs"]] == ["6"]


@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_kind_and_paths_that_match_no_job_are_no_change_with_a_note(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, job("6", "FREEZE", "IN_PROGRESS", paths=("/projects/2024/report.pdf",)))

    result = succeeded(run_module(frozen_job, {**CANCEL_THAW, "state": state}))

    assert result["changed"] is False
    assert result["jobs"] == []
    assert result["notes"] == [f"the bridge at /archive lists no THAW job over {REPORT}"]


def test_check_mode_predicts_the_cancel_and_sends_nothing(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID, check_mode=True, diff=True))

    assert result["changed"] is True
    assert result["diff"] == {"before": {"5": {"state": "IN_PROGRESS"}}, "after": {"5": {"state": "CANCELED"}}}
    assert writes(fake) == []


def test_a_failure_after_an_earlier_cancel_carries_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"), aws_thaw("6", "IN_PROGRESS"))
    cancel(fake, "5")
    cancel(fake, "6", status=403, response={"error_class": "permission_denied_error", "description": "no"})

    result = run_module(frozen_job, CANCEL_THAW)

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("; this task had already canceled job 5")


@pytest.mark.parametrize(("state", "write"), [("canceled", "cancel"), ("absent", "removal")])
def test_a_cancel_or_a_removal_answered_another_404_fails_with_its_status(fake_api, run_module, state, write):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS" if state == "canceled" else "CANCELED"))
    if write == "cancel":
        cancel(fake, "5", status=404, response=OTHER_404)
    else:
        fake.expect("DELETE", f"{JOBS}5", status=404, response=OTHER_404)

    result = run_module(frozen_job, {**CANCEL_BY_ID, "state": state})

    assert result["failed"] is True
    assert result["status"] == 404
    assert result["error_class"] == "http_not_found_error"
    assert len(writes(fake)) == 1


@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_job_id_is_compared_as_a_number(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS" if state == "canceled" else "CANCELED"))
    if state == "canceled":
        cancel(fake, "5")
    else:
        fake.expect("DELETE", f"{JOBS}5", status=204)

    result = succeeded(run_module(frozen_job, {**CANCEL_BY_ID, "state": state, "job_id": "05"}))

    assert result["changed"] is True
    assert [found["id"] for found in result["jobs"]] == ["5"]


# A cancel or a removal by kind and paths acts only on the jobs over exactly the task's paths, and compares the
# exclusions and the thaw settings only where the task gives them. Each case lists jobs the task must leave alone,
# and scripts only the write it expects, so the fake fails on any other.
NAMED = [
    (frozen(), [aws_thaw("4", paths=("/projects/2024/report.pdf", "/projects/2024/notes.txt")), aws_thaw("5")], THAW, "5"),
    (frozen(), [aws_thaw("4", paths=("/projects/2024",)), aws_thaw("5")], {**THAW, "paths": [REPORT, "/archive/projects/2024/notes.txt"]}, None),
    (frozen(), [aws_thaw("4", paths=("/projects/2024/other.pdf",)), aws_thaw("5")], THAW, "5"),
    (frozen(), [aws_thaw("4", restore_days=30), aws_thaw("5")], THAW, "5"),
    (frozen_on_azure(), [azure_thaw("4", tier="COOL"), azure_thaw("5")], {**AZURE_THAW, "tier": "HOT"}, "5"),
    (frozen(), [aws_thaw("4", exclude=["/projects/2024/report.pdf/x"]), aws_thaw("5")], {**THAW, "exclude": []}, "5"),
    (frozen(), [aws_thaw("4", exclude=["/projects/2024/report.pdf/x"]), aws_thaw("5")], {**THAW, "exclude": [f"{REPORT}/x"]}, "4"),
]


@pytest.mark.parametrize(
    ("bridge", "listed", "task", "acted"), NAMED, ids=["a superset", "a subset", "another path", "restore_days", "tier", "no exclusions", "an exclusion"]
)
@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_a_cancel_or_a_removal_by_kind_and_paths_acts_only_on_the_jobs_it_names(fake_api, run_module, bridge, listed, task, acted, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, bridge)
    jobs_state = "IN_PROGRESS" if state == "canceled" else "FINISHED"
    jobs_listed(fake, *[{**found, "state": jobs_state, "copies_readable_until": None} for found in listed])
    if acted and state == "canceled":
        fake.expect("POST", f"{JOBS}{acted}/cancel", response={**listed[0], "id": acted, "state": "CANCELED"})
    elif acted:
        fake.expect("DELETE", f"{JOBS}{acted}", status=204)
    result = succeeded(run_module(frozen_job, {**task, "state": state}))

    assert [found["id"] for found in result["jobs"]] == ([acted] if acted else [])


# Removing a job's record (FR-089)


REMOVE_BY_ID = {**CONNECTION, "state": "absent", "mount_path": PATH, "job_id": "5"}
REMOVE_THAW = {**CONNECTION, "state": "absent", "kind": "THAW", "paths": [REPORT]}
DRAINING = {
    "error_class": "frozen_api_conflict_error",
    "description": "Job 6 has stopped, but requests it already sent to AWS haven't all returned, or an upload it must finish is still running, "
    "which for a large file can take hours; retry later",
}


def removed(fake, job_id, **answer):
    fake.expect("DELETE", f"{JOBS}{job_id}", **({"status": 204} | answer))


@pytest.mark.parametrize("state", ["FINISHED", "CANCELED", "FAILED"])
def test_removing_an_ended_job_s_record_deletes_it_and_reports_the_change(fake_api, run_module, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", state))
    removed(fake, "5")

    result = succeeded(run_module(frozen_job, REMOVE_BY_ID, diff=True))

    assert result["changed"] is True
    assert [found["id"] for found in result["jobs"]] == ["5"]
    assert result["diff"]["after"] == {"5": {}}
    assert result["diff"]["before"]["5"]["state"] == state


def test_removing_a_record_that_is_gone_is_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake)

    result = succeeded(run_module(frozen_job, REMOVE_BY_ID))

    assert result["changed"] is False
    assert result["notes"] == ["the bridge at /archive lists no job 5"]


@BOTH
def test_removing_a_running_job_is_refused(fake_api, run_module, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS"))

    result = run_module(frozen_job, REMOVE_BY_ID, check_mode=check_mode)

    failed_with(result, "job 5 is in progress; cancel it first with state=canceled")
    assert writes(fake) == []


def test_paths_matching_an_ended_and_a_running_job_remove_nothing(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("4", "CANCELED"), aws_thaw("5", "IN_PROGRESS", priority="HIGH"))

    result = run_module(frozen_job, REMOVE_THAW)

    failed_with(result, "job 5 is in progress; cancel it first with state=canceled")
    assert writes(fake) == []


def test_a_removal_answered_404_reads_as_gone(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "CANCELED"))
    removed(fake, "5", status=404, response={"error_class": "frozen_api_not_found_error", "description": "no job 5"})

    result = succeeded(run_module(frozen_job, REMOVE_BY_ID, diff=True))

    # Another client removed the record between the list and the removal: this task removed nothing.
    assert result["changed"] is False
    assert result["notes"] == ["the bridge at /archive lists no job 5"]
    assert result["jobs"] == []
    assert result["diff"] == {"before": {}, "after": {}}


def test_a_real_run_s_removal_diff_and_jobs_hold_only_the_removals_that_landed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "CANCELED"), aws_thaw("6", "FINISHED"))
    removed(fake, "5", status=404, response={"error_class": "frozen_api_not_found_error", "description": "no job 5"})
    removed(fake, "6")

    result = succeeded(run_module(frozen_job, REMOVE_THAW, diff=True))

    assert result["changed"] is True
    assert [found["id"] for found in result["jobs"]] == ["6"]
    assert list(result["diff"]["before"]) == ["6"]
    assert result["diff"]["after"] == {"6": {}}


def test_the_draining_conflict_after_an_earlier_removal_reaches_the_task_carrying_changed(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "FINISHED"), aws_thaw("6", "CANCELED"))
    removed(fake, "5")
    removed(fake, "6", status=409, response=DRAINING)

    result = run_module(frozen_job, REMOVE_THAW)

    assert result["failed"] is True
    assert DRAINING["description"] in result["msg"]
    assert result["changed"] is True


def test_the_draining_conflict_alone_fails_with_no_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("6", "CANCELED"))
    removed(fake, "6", status=409, response=DRAINING)

    result = run_module(frozen_job, REMOVE_THAW)

    assert result["failed"] is True
    assert DRAINING["description"] in result["msg"]
    assert result.get("changed", False) is False


def test_a_lost_removal_is_read_back_and_a_gone_record_is_a_reconciled_change(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "CANCELED"))
    removed(fake, "5", raises=LOST)
    jobs_listed(fake, aws_thaw("5", "CANCELED"))
    jobs_listed(fake)

    result = succeeded(run_module(frozen_job, REMOVE_BY_ID))

    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert len(writes(fake)) == 1


def test_a_lost_removal_still_listed_when_retry_timeout_ends_fails_as_maybe_applied(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "CANCELED"))
    removed(fake, "5", raises=LOST)
    for _read in range(3):
        jobs_listed(fake, aws_thaw("5", "CANCELED"))

    result = run_module(frozen_job, {**REMOVE_BY_ID, "retry_timeout": 10})

    assert result["failed"] is True
    assert result["msg"].endswith("; reading back shows the bridge at /archive still lists job 5")
    assert result["changed"] is True
    assert result["maybe_applied"] is True
    assert len(writes(fake)) == 1


def test_check_mode_predicts_the_removal_and_sends_nothing(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake)
    jobs_listed(fake, aws_thaw("5", "CANCELED"))

    result = succeeded(run_module(frozen_job, REMOVE_BY_ID, check_mode=True, diff=True))

    assert result["changed"] is True
    assert result["diff"]["after"] == {"5": {}}
    assert writes(fake) == []


@pytest.mark.parametrize(("state", "verb"), [("canceled", "cancel"), ("absent", "remove")])
@BOTH
def test_paths_on_no_frozen_bridge_are_no_change_for_a_cancel_or_a_removal(fake_api, run_module, state, verb, check_mode):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(mount_path="/vault"))

    result = succeeded(run_module(frozen_job, {**CANCEL_THAW, "state": state}, check_mode=check_mode))

    assert result["changed"] is False
    assert result["jobs"] == []
    assert result["notes"] == [f"no Frozen bridge holds {REPORT}, so there is no job to {verb}"]
    assert sent(fake) == [f"GET {FROZEN}"]


MIXED = "/archiv/projects/2024/notes.txt"


@pytest.mark.parametrize(
    "paths",
    [[MIXED, REPORT, "/vault/x"], [REPORT, "/vault/x", MIXED], [REPORT, MIXED]],
    ids=["the stray path first", "the stray path last", "one bridge and a stray path"],
)
@pytest.mark.parametrize("mount_path", [None, "/vault"], ids=["no mount_path", "mount_path"])
@pytest.mark.parametrize("state", ["canceled", "absent"])
def test_a_cancel_or_a_removal_whose_paths_lie_partly_on_no_frozen_bridge_is_refused_whatever_their_order(fake_api, run_module, paths, mount_path, state):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(), frozen(mount_path="/vault", filesystem_uuid=OTHER_UUID))
    task = {**CANCEL_THAW, "state": state, "paths": paths, **({} if mount_path is None else {"mount_path": mount_path})}

    result = run_module(frozen_job, task)

    failed_with(result, f"{MIXED} is not on any Frozen bridge")
    assert sent(fake) == [f"GET {FROZEN}"]


@pytest.mark.parametrize("paths", [[REPORT, "/vault/x"], ["/vault/x", REPORT]], ids=["/archive first", "/vault first"])
def test_paths_on_two_frozen_bridges_are_refused_whatever_their_order_against_mount_path(fake_api, run_module, paths):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(), frozen(mount_path="/vault", filesystem_uuid=OTHER_UUID))

    result = run_module(frozen_job, {**CANCEL_THAW, "paths": paths, "mount_path": "/vault"})

    failed_with(result, f"{REPORT} lies on the Frozen bridge at {PATH}, not at /vault")


def test_paths_on_two_frozen_bridges_are_refused_for_a_cancel_too(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(), frozen(mount_path="/vault", filesystem_uuid=OTHER_UUID))

    result = run_module(frozen_job, {**CANCEL_THAW, "paths": [REPORT, "/vault/2019"]})

    failed_with(result, f"{REPORT} and /vault/2019 lie on two Frozen bridges; give paths on one")


def test_a_response_field_outside_the_fixed_lists_never_reaches_a_result_or_a_diff(fake_api, run_module):
    fake = fake_api(version="7.11.1")
    bridges_listed(fake, frozen(secret_access_key="hidden"))
    jobs_listed(fake, aws_thaw("5", "IN_PROGRESS", secret_access_key="hidden"))
    cancel(fake, "5", response={**aws_thaw("5", "CANCELED"), "secret_access_key": "hidden"})

    result = succeeded(run_module(frozen_job, CANCEL_BY_ID, diff=True))

    assert "hidden" not in repr(result)
