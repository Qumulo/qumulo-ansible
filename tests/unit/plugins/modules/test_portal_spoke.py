# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.portal_spoke, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.10.3 returns."""

from __future__ import annotations

import posixpath
from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils import portal
from ansible_collections.qumulo.cluster.plugins.module_utils.polling import POLL_INTERVAL
from ansible_collections.qumulo.cluster.plugins.modules import portal_spoke
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "edge01.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
HUB_UUID = "7c1e0d4a-2b3c-4d5e-8f90-a1b2c3d4e5f6"
OTHER_UUID = "0b6d2a41-77c1-4b8e-9a51-2f0e6c3d9e02"
HUB_HOST = {"address": "10.0.0.10", "port": 3713}
ROOT = {"spoke_root": "/hub-data", "hub_root": "/data"}
ARGS = {"hub_cluster_uuid": HUB_UUID, "hub_hosts": [{"address": "10.0.0.10"}], "roots": [ROOT]}
SPOKES = "/v2/portal/spokes/"
SPOKE_ROOT_ID = "100"
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))


def spoke(*, hub=HUB_UUID, hosts=(HUB_HOST,), type_="PORTAL_READ_WRITE", state="PENDING", status="INACTIVE", roots=()):
    return {
        "id": 1,
        "type": type_,
        "state": state,
        "status": status,
        "hub_hosts": list(hosts),
        "hub_id": 3,
        "hub_cluster_uuid": hub,
        "hub_cluster_name": "hub01",
        "filesystem_uuid": hub,
        "roots": list(roots),
    }


def root(local=SPOKE_ROOT_ID, remote="200", remote_path="/data/", authorized=False):
    return {"local_root": local, "remote_root": remote, "remote_root_path": remote_path, "authorized": authorized}


def attributes(path, file_id="100", kind="FS_FILE_TYPE_DIRECTORY"):
    """GET /v1/files/{ref}/info/attributes, reduced to what the module reads; directory paths end in a slash."""
    return {"path": path, "id": file_id, "type": kind}


def ref(path):
    return "/v1/files/" + path.replace("/", "%2F") + "/info/attributes"


MISSING = {"error_class": "fs_no_such_entry_error", "description": "no such entry"}


def expect_root_checks(fake, spoke_root="/hub-data", parent="/"):
    """The spoke root must not exist yet, and its parent must be a directory."""
    fake.expect("GET", ref(spoke_root), status=404, response=MISSING)
    fake.expect("GET", ref(parent), response=attributes(parent if parent == "/" else parent + "/", "2"))


def expect_listed(fake, *entries):
    fake.expect("GET", SPOKES, response={"entries": list(entries)})


def expect_root_path(fake, file_id=SPOKE_ROOT_ID, path="/hub-data/"):
    fake.expect("GET", f"/v1/files/{file_id}/info/attributes", response=attributes(path, file_id))


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method != "GET" and not e.background]


ACCEPTED = {"state": "ACCEPTED", "status": "ACTIVE"}


def test_absent_spoke_is_created_and_its_root_proposed(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    expect_root_checks(fake)
    fake.expect("POST", SPOKES, body={"type": "PORTAL_READ_WRITE", "hub_hosts": [HUB_HOST]}, response=spoke())
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": "/hub-data", "hub_root_path": "/data"}, response=spoke(roots=[root()]))
    expect_listed(fake, spoke(roots=[root(remote_path=None)]))
    expect_root_path(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["portal"] == {
        "hub_cluster_uuid": HUB_UUID,
        "spoke_cluster_uuid": CLUSTER_ID,
        "hub_hosts": [HUB_HOST],
        "spoke_hosts": None,
        "type": "read_write",
        "state": "PENDING",
        "status": "INACTIVE",
        "roots": [{"spoke_root": "/hub-data", "hub_root": None, "authorized": False}],
    }


def test_read_only_type_is_sent_on_create(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    fake.expect("POST", SPOKES, body={"type": "PORTAL_READ_ONLY", "hub_hosts": [HUB_HOST]}, response=spoke(type_="PORTAL_READ_ONLY"))
    expect_listed(fake, spoke(type_="PORTAL_READ_ONLY"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [], "type": "read_only"})

    assert result["changed"] is True, result.get("msg")
    assert result["portal"]["type"] == "read_only"


def test_matching_spoke_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert result["portal"] == {
        "hub_cluster_uuid": HUB_UUID,
        "spoke_cluster_uuid": CLUSTER_ID,
        "hub_hosts": [HUB_HOST],
        "spoke_hosts": None,
        "type": "read_write",
        "state": "ACCEPTED",
        "status": "ACTIVE",
        "roots": [{"spoke_root": "/hub-data", "hub_root": "/data", "authorized": True}],
    }
    assert writes(fake) == []


def test_hub_uuid_matches_whatever_its_case(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "hub_cluster_uuid": HUB_UUID.upper(), "roots": []})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_hub_uuid_is_reported_in_lower_case(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(hub=HUB_UUID.upper(), **ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["hub_cluster_uuid"] == HUB_UUID


def test_spoke_to_another_hub_is_not_this_portal(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(hub=OTHER_UUID, **ACCEPTED))
    fake.expect("POST", SPOKES, response=spoke())
    expect_listed(fake, spoke(hub=OTHER_UUID, **ACCEPTED), spoke())

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["changed"] is True, result.get("msg")
    assert result["portal"]["hub_cluster_uuid"] == HUB_UUID


def test_same_hub_hosts_in_another_order_send_no_patch(fake_api, run_module):
    """QUIRK-005: a PATCH that repeats the stored hosts would still rewrite the record and re-check connectivity."""
    second = {"address": "10.0.0.11", "port": 3713}
    fake = fake_api()
    expect_listed(fake, spoke(hosts=[HUB_HOST, second], **ACCEPTED))

    hosts = [{"address": "10.0.0.11"}, {"address": "10.0.0.10", "port": 3713}]
    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "hub_hosts": hosts, "roots": []})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_differing_hub_hosts_are_patched_alone(fake_api, run_module):
    moved = {"address": "10.0.0.20", "port": 3713}
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("PATCH", "/v2/portal/spokes/1", body={"hub_hosts": [moved]}, response=spoke(hosts=[moved], **ACCEPTED))
    expect_listed(fake, spoke(hosts=[moved], **ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "hub_hosts": [{"address": "10.0.0.20"}], "roots": []}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["before"]["hub_hosts"] == [HUB_HOST]
    assert result["diff"]["after"]["hub_hosts"] == [moved]


def test_unset_hub_hosts_keep_the_stored_ones(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["hub_hosts"] == [HUB_HOST]


def test_new_root_is_proposed_on_an_existing_spoke(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    expect_root_checks(fake, "/cache/hub-data", "/cache")
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": "/cache/hub-data", "hub_root_path": "/data"})
    expect_listed(fake, spoke(**ACCEPTED, roots=[root()]))
    expect_root_path(fake, path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": "/cache/hub-data/", "hub_root": "/data/"}]})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["POST /v2/portal/spokes/1/roots/"]


def test_adding_a_root_proposes_only_the_new_one(fake_api, run_module):
    """G-PORTAL-ONESHOT: proposing a root that exists already would fail, and cannot be retried."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)
    expect_root_checks(fake, "/cache/hub-data", "/cache")
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": "/cache/hub-data", "hub_root_path": "/data"})
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True), root(local="101", authorized=True)]))
    expect_root_path(fake, file_id="101", path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [ROOT, {"spoke_root": "/cache/hub-data", "hub_root": "/data"}]})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["POST /v2/portal/spokes/1/roots/"]


def test_root_whose_hub_path_is_not_reported_yet_counts_as_matching(fake_api, run_module):
    """Until the hub reports it, the spoke shows remote_root_path null: the spoke root alone matches."""
    fake = fake_api()
    expect_listed(fake, spoke(roots=[root(remote_path=None)]))
    expect_root_path(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def spoke_7_10_0_3(**overrides):
    """A spoke as Qumulo Core 7.10.0.3 documents it: no hub_cluster_name or filesystem_uuid, and no remote_root_path in a root."""
    record = {key: value for key, value in spoke(**overrides).items() if key not in ("hub_cluster_name", "filesystem_uuid")}
    record["roots"] = [{key: value for key, value in entry.items() if key != "remote_root_path"} for entry in record["roots"]]
    return record


def test_on_7_10_0_3_a_root_has_hub_root_null_and_a_second_run_changes_nothing(fake_api, run_module):
    """Spec 027 User Story 1 scenario 5: the spoke of Qumulo Core 7.10.0.3 never reports a root's hub path."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake)
    expect_root_checks(fake)
    fake.expect("POST", SPOKES, body={"type": "PORTAL_READ_WRITE", "hub_hosts": [HUB_HOST]}, response=spoke_7_10_0_3())
    fake.expect("POST", f"{SPOKES}1/roots/", body={"spoke_root_path": "/hub-data", "hub_root_path": "/data"}, response={})
    expect_listed(fake, spoke_7_10_0_3(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)
    expect_listed(fake, spoke_7_10_0_3(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)

    first = run_module(portal_spoke, {**CONNECTION, **ARGS})
    second = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert first["changed"] is True, first.get("msg")
    assert second["changed"] is False, second.get("msg")
    assert writes(fake) == ["POST /v2/portal/spokes/", "POST /v2/portal/spokes/1/roots/"]
    for result in (first, second):
        assert result["portal"]["roots"] == [{"spoke_root": "/hub-data", "hub_root": None, "authorized": True}]
        assert "expected" not in result


def test_root_mapped_to_another_hub_root_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(remote_path="/archive/")]))
    expect_root_path(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["msg"] == (
        "spoke root /hub-data already maps to hub root /archive, not /data; a root cannot change in place, so delete the spoke portal and propose it again"
    )
    assert writes(fake) == []


def test_existing_spoke_root_fails_before_any_write(fake_api, run_module):
    """G-PORTAL-ONESHOT: the server creates the spoke root, and a propose that fails is not safe to retry."""
    fake = fake_api()
    expect_listed(fake)
    fake.expect("GET", ref("/hub-data"), response=attributes("/hub-data/"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["msg"] == "spoke root /hub-data already exists on this cluster; the server creates it, so choose a path that does not exist"
    assert writes(fake) == []


def test_missing_parent_of_a_spoke_root_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    fake.expect("GET", ref("/cache/hub-data"), status=404, response=MISSING)
    fake.expect("GET", ref("/cache"), status=404, response=MISSING)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": "/cache/hub-data", "hub_root": "/data"}]})

    assert result["failed"] is True
    assert result["msg"] == "the parent of spoke root /cache/hub-data, /cache, is not a directory on this cluster"
    assert writes(fake) == []


def test_parent_that_is_a_file_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    fake.expect("GET", ref("/cache/hub-data"), status=404, response=MISSING)
    fake.expect("GET", ref("/cache"), response=attributes("/cache", kind="FS_FILE_TYPE_FILE"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": "/cache/hub-data", "hub_root": "/data"}]})

    assert result["failed"] is True
    assert result["msg"] == "the parent of spoke root /cache/hub-data, /cache, is not a directory on this cluster"
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("spoke_root", "hub_root", "msg"),
    [
        ("hub-data", "/data", "roots[].spoke_root must be an absolute path, not 'hub-data'"),
        ("/hub-data", "data", "roots[].hub_root must be an absolute path, not 'data'"),
        ("/", "/data", "roots[].spoke_root cannot be /: the server creates the spoke root"),
    ],
)
def test_relative_or_root_paths_fail_before_any_request(fake_api, run_module, spoke_root, hub_root, msg):
    fake = fake_api()

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": spoke_root, "hub_root": hub_root}]})

    assert result["failed"] is True
    assert result["msg"] == msg
    assert fake.log == []


def test_hub_hosts_reaching_another_cluster_withdraw_the_proposal_and_fail(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    fake.expect("POST", SPOKES, response=spoke(hub=OTHER_UUID))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["failed"] is True
    assert result["msg"] == (f"hub_hosts reach cluster {OTHER_UUID}, not hub_cluster_uuid {HUB_UUID}; the spoke portal this task proposed was withdrawn")
    assert writes(fake) == ["POST /v2/portal/spokes/", "DELETE /v2/portal/spokes/1"]


NO_HUB_ROOT = {"error_class": "fs_no_such_entry_error", "description": "/data not found on hub"}


def test_root_refused_after_the_create_reports_the_change_and_names_the_spoke(fake_api, run_module):
    """The proposed spoke holds a hub slot, PENDING, until it is accepted or deleted."""
    fake = fake_api()
    expect_listed(fake)
    expect_root_checks(fake)
    fake.expect("POST", SPOKES, response=spoke())
    fake.expect("POST", "/v2/portal/spokes/1/roots/", status=404, response=NO_HUB_ROOT)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"] == (
        "POST /v2/portal/spokes/1/roots/ failed: HTTP 404 fs_no_such_entry_error: /data not found on hub; "
        f"this task had already proposed the spoke portal to hub {HUB_UUID} (spoke id 1)"
    )


def test_root_refused_after_a_hub_hosts_patch_reports_the_change(fake_api, run_module):
    moved = {"address": "10.0.0.20", "port": 3713}
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    expect_root_checks(fake)
    fake.expect("PATCH", "/v2/portal/spokes/1", body={"hub_hosts": [moved]})
    fake.expect("POST", "/v2/portal/spokes/1/roots/", status=404, response=NO_HUB_ROOT)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "hub_hosts": [{"address": "10.0.0.20"}]})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("; this task had already changed hub_hosts")


def test_create_refused_reports_no_change(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    fake.expect("POST", SPOKES, status=400, response={"error_class": "portal_multi_paired_cluster_error", "description": "already paired"})

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["failed"] is True
    assert result.get("changed", False) is False
    assert writes(fake) == ["POST /v2/portal/spokes/"]


def test_create_without_hub_hosts_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID})

    assert result["failed"] is True
    assert result["msg"] == f"hub_hosts is needed to create the spoke portal to hub {HUB_UUID}"
    assert writes(fake) == []


def test_check_mode_reports_the_create_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    expect_root_checks(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS}, check_mode=True, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["before"] == {}
    assert result["diff"]["after"]["roots"] == [{"spoke_root": "/hub-data", "hub_root": "/data", "authorized": False}]
    assert writes(fake) == []


def test_check_mode_reports_a_new_root_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    expect_root_checks(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == []


def test_differing_type_on_an_existing_spoke_is_noted_not_patched(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [], "type": "read_only"})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["type"] == "read_write"
    assert result["notes"] == ["the hub decides the type of this portal, read_write; change it to read_only with qumulo.cluster.portal_hub"]
    assert writes(fake) == []


@pytest.mark.parametrize("wire, kind, status", [("PORTAL_PAUSED", "paused", "ACTIVE"), ("PORTAL_SUSPENDED", "suspended", "INACTIVE")])
def test_a_paused_or_suspended_spoke_keeps_its_type_with_a_note_naming_portal_hub(fake_api, run_module, wire, kind, status):
    """The hub pauses or suspends a portal from Qumulo Core 7.11.0 on, and a spoke cannot change its type.

    The task's type defaults to read_write, and the portal_pair role passes read_write for a portal it declares paused or
    suspended, so a note telling the user to change the portal to read_write would undo a pause the task declares.
    """
    fake = fake_api(version="7.11.0")
    expect_listed(fake, spoke(type_=wire, state="ACCEPTED", status=status, roots=[root(authorized=True)]))
    expect_root_path(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["type"] == kind
    assert result["notes"] == [f"the portal's type is {kind}, which the hub sets; qumulo.cluster.portal_hub changes it, and this module leaves it as it is"]
    assert writes(fake) == []


def test_a_root_whose_directory_on_the_spoke_is_gone_reports_spoke_root_null(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    fake.expect("GET", f"/v1/files/{SPOKE_ROOT_ID}/info/attributes", status=404, response=MISSING)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["roots"] == [{"spoke_root": None, "hub_root": "/data", "authorized": True}]
    assert writes(fake) == []


def test_two_spokes_to_one_hub_fail(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(), {**spoke(), "id": 2})

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["msg"] == f"this cluster has 2 spoke portals to hub {HUB_UUID} (ids 1, 2); delete all but one"
    assert writes(fake) == []


def test_lost_create_is_reconciled_by_reading_back(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    fake.expect("POST", SPOKES, raises=LOST)
    expect_listed(fake, spoke())

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]


def test_lost_create_with_a_root_reads_back_the_root_as_not_proposed(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)
    expect_root_checks(fake)
    fake.expect("POST", SPOKES, raises=LOST)
    expect_listed(fake, spoke())

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert (result["changed"], result["maybe_applied"]) == (True, True)
    assert "reading back did not confirm it: the spoke portal to hub" in result["msg"]
    assert result["msg"].endswith("did not converge on roots; not sent after the lost write: propose spoke root /hub-data; run the task again")
    assert writes(fake) == ["POST /v2/portal/spokes/"]


def test_a_lost_withdrawal_of_a_spoke_portal_to_another_hub_names_no_root_proposal(fake_api, run_module):
    """The task refuses a spoke whose hub_hosts reach another hub, so it was never going to propose its roots."""
    fake = fake_api()
    expect_listed(fake)
    expect_root_checks(fake)
    fake.expect("POST", SPOKES, response=spoke(hub=OTHER_UUID))
    fake.expect("DELETE", "/v2/portal/spokes/1", raises=LOST)
    expect_listed(fake, spoke(hub=OTHER_UUID))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].startswith("DELETE /v2/portal/spokes/1: the connection was lost after the request was sent; ")
    assert "not sent after the lost write" not in result["msg"]
    assert writes(fake) == ["POST /v2/portal/spokes/", "DELETE /v2/portal/spokes/1"]


# A root's proposal cannot be retried safely (G-PORTAL-ONESHOT), so a lost write stops the proposals after it, and the
# failure names them (#617).
def test_a_lost_hub_hosts_patch_names_the_root_not_proposed_after_it(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)
    expect_root_checks(fake, "/cache/hub-data", "/cache")
    fake.expect("PATCH", "/v2/portal/spokes/1", body={"hub_hosts": [{"address": "10.0.0.20", "port": 3713}]}, raises=LOST)
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "hub_hosts": [{"address": "10.0.0.20"}], "roots": [NEW_ROOT]})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on hub_hosts, roots; not sent after the lost write: propose spoke root /cache/hub-data; run the task again")
    assert writes(fake) == ["PATCH /v2/portal/spokes/1"]


def test_a_lost_root_proposal_names_the_roots_not_proposed_after_it(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    expect_root_checks(fake, "/cache/hub-data", "/cache")
    expect_root_checks(fake, "/cache/other", "/cache")
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": "/cache/hub-data", "hub_root_path": "/data"}, raises=LOST)
    expect_listed(fake, spoke(**ACCEPTED))

    result = run_module(
        portal_spoke,
        {
            **CONNECTION,
            "hub_cluster_uuid": HUB_UUID,
            "roots": [NEW_ROOT, {"spoke_root": "/cache/other", "hub_root": "/archive"}],
        },
    )

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on roots; not sent after the lost write: propose spoke root /cache/other; run the task again")
    assert writes(fake) == ["POST /v2/portal/spokes/1/roots/"]


def test_absent_deletes_and_waits_until_gone(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, type_="PORTAL_READ_ONLY"))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", response=spoke(state="DELETING", status="ACTIVE", type_="PORTAL_READ_ONLY"))
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error", "description": "Spoke 1 not found"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["portal"] == {}
    assert result["diff"]["before"]["state"] == "ACCEPTED"
    assert fake_clock.sleeps == [5.0]


def test_absent_polls_past_a_gateways_404_and_times_out_quoting_it(fake_api, run_module, fake_clock):
    # Issues #623 and #624: a 404 without Qumulo Core's error class is not the portal gone, and the wait's message quotes it.
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, type_="PORTAL_READ_ONLY"))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    for _poll in range(3):
        fake.expect("GET", "/v2/portal/spokes/1", status=404, response=b"<html>not found</html>")

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"].startswith("the spoke portal to hub ")
    assert " is not ready (GET /v2/portal/spokes/1 failed: HTTP 404 with no error class (" in result["msg"]
    assert result["msg"].endswith("; check api_host)) after 10s")


def test_absent_whose_cluster_stops_answering_after_the_delete_fails_as_not_answering(fake_api, run_module, fake_clock):
    """Not on the DELETING read made before the cluster stopped answering."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, type_="PORTAL_READ_ONLY"))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", response=spoke(state="DELETING", status="ACTIVE", type_="PORTAL_READ_ONLY"))
    for _poll in range(2):
        fake.expect("GET", "/v2/portal/spokes/1", raises=LOST)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 10})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} is not answering (")
    assert result["msg"].endswith("Connection reset by peer) after 10s")


def test_absent_without_wait_returns_after_the_delete(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait": False})

    assert result["changed"] is True, result.get("msg")


@pytest.mark.parametrize(("readback", "status"), [(spoke(state="DELETING", status="ACTIVE"), 200), ({"error_class": "fs_portal_not_found_error"}, 404)])
def test_lost_delete_without_wait_is_reconciled_by_one_read(fake_api, run_module, fake_clock, readback, status):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("DELETE", "/v2/portal/spokes/1", raises=LOST)
    fake.expect("GET", "/v2/portal/spokes/1", status=status, response=readback)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait": False})

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert fake_clock.sleeps == []


def test_lost_delete_whose_read_is_refused_fails_as_maybe_applied_with_the_reads_status(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("DELETE", "/v2/portal/spokes/1", raises=LOST)
    fake.expect("GET", "/v2/portal/spokes/1", status=403, response={"error_class": "permission_denied_error", "description": "test"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait": False})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert "reading back failed: GET" in result["msg"]
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")


def test_absent_on_missing_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(hub=OTHER_UUID))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_absent_in_check_mode_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == []


BLOCKED = {"error_class": "blocked_by_portal_transition_error", "description": "portal is quiescing"}


def test_absent_retries_while_a_portal_transition_blocks_the_delete(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, spoke(state="QUIESCING", status="ACTIVE"))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=409, response=BLOCKED)
    fake.expect("DELETE", "/v2/portal/spokes/1", status=409, response=BLOCKED)
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert fake_clock.sleeps == [5.0, 5.0]


def test_absent_blocked_past_the_timeout_fails_with_the_reason(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(state="QUIESCING", status="ACTIVE"))
    for _attempt in range(3):
        fake.expect("DELETE", "/v2/portal/spokes/1", status=409, response=BLOCKED)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} could not be deleted within 10s: ")
    assert "blocked_by_portal_transition_error" in result["msg"]
    assert result["changed"] is False
    assert (result["status"], result["error_class"]) == (409, "blocked_by_portal_transition_error")


def test_absent_that_never_finishes_fails_with_the_last_state(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    for _attempt in range(3):
        fake.expect("GET", "/v2/portal/spokes/1", response=spoke(state="DELETING", status="ACTIVE"))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 7})

    assert result["failed"] is True
    assert result["msg"] == f"the spoke portal to hub {HUB_UUID} is still DELETING (status ACTIVE) after 7s"
    assert result["changed"] is True
    assert fake_clock.sleeps == [5.0, 2.0]


def test_absent_on_a_disconnected_spoke_fails_without_allow_data_loss(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED"))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"}, check_mode=True)

    assert result["failed"] is True
    assert result["msg"] == (
        f"the spoke portal to hub {HUB_UUID} is DISCONNECTED, so deleting it discards spoke writes the hub has not received; "
        "set allow_data_loss=true to force the delete"
    )
    assert writes(fake) == []


def test_absent_on_a_disconnected_spoke_forces_with_allow_data_loss(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED"))
    fake.expect("DELETE", "/v2/portal/spokes/1?force=true", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "allow_data_loss": True})

    assert result["changed"] is True, result.get("msg")


@pytest.mark.parametrize("wait", [True, False])
def test_absent_on_a_disconnected_spoke_whose_type_reads_null_fails_naming_the_portal(fake_api, run_module, wait):
    """A delete without force reads the type of a DISCONNECTED portal before the module describes it (#653)."""
    fake = fake_api()
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED", type_=None))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait": wait})

    assert result["failed"] is True
    assert result["msg"] == f"the spoke portal to hub {HUB_UUID} reads its type as null, so the collection cannot judge it"
    assert writes(fake) == []


# Qumulo Core 7.10.0.3 has no DISCONNECTED status: a spoke that cannot reach its hub reads its own portal DEGRADED, and a
# delete without force then answers HTTP 503, since it needs the hub. With allow_data_loss, below 7.10.3, the module
# forces the delete of a DEGRADED spoke portal, as portal_hub forces a DEGRADED hub portal there (#475). A reachable
# spoke in trouble reads DEGRADED too; the consent then forces its delete as well, and portal_pair's next step deletes
# whatever is left of the hub's record.
@pytest.mark.parametrize("state", ["ACCEPTED", "DELETING"])
def test_on_7_10_0_3_absent_on_a_degraded_spoke_forces_with_allow_data_loss(fake_api, run_module, state):
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, spoke_7_10_0_3(state=state, status="DEGRADED"))
    fake.expect("DELETE", "/v2/portal/spokes/1?force=true", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "allow_data_loss": True})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v2/portal/spokes/1?force=true"]


@pytest.mark.parametrize(
    ("version", "options"), [("7.10.0.3", {}), ("7.10.3", {"allow_data_loss": True})], ids=["7.10.0.3-without-the-flag", "7.10.3-with-the-flag"]
)
def test_a_degraded_spoke_is_deleted_without_force_without_the_flag_or_from_7_10_3(fake_api, run_module, version, options):
    """Without allow_data_loss nothing changes; from 7.10.3 on DEGRADED is a spoke that reaches its hub."""
    fake = fake_api(version=version)
    record = spoke(state="ACCEPTED", status="DEGRADED")
    expect_listed(fake, spoke_7_10_0_3(state="ACCEPTED", status="DEGRADED") if version == "7.10.0.3" else record)
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", **options})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v2/portal/spokes/1"]


@pytest.mark.parametrize("unanswered", [{"status": 503, "response": None}, {"raises": LOST}], ids=["503", "connection-reset"])
def test_unreachable_cluster_while_waiting_is_waited_out(fake_api, run_module, fake_clock, unanswered):
    """Deleting a portal can make the cluster unavailable for a short while; the wait carries on."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", **unanswered)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "retry_timeout": 0})

    assert result["changed"] is True, result.get("msg")


# A spoke root's directory cannot be deleted or renamed, but renaming a directory above it moves the root, keeping its own
# name: the spoke then reports it under the new path (specs/005-portal-pairing, research R14). A task that still lists the
# old path names a root the portal lacks. Proposing it would give the hub root a second root, which the hub authorizes at
# once and the collection cannot remove, so the module refuses it unless the task lists the moved root too.
MOVED = {"spoke_root": "/cache/hub-data", "hub_root": "/data"}
MOVED_ROOT_REFUSAL = (
    "spoke root /cache/hub-data is new, and this portal's spoke root /cache-old/hub-data maps to hub root /data too: if it is "
    "/cache/hub-data, moved when a directory above it was renamed, list /cache-old/hub-data in its place, or list both to "
    "keep both"
)
RENAME_BACK = ", or rename the directory back"
MISSING_PARENT = "the parent of spoke root /cache/hub-data, /cache, is not a directory on this cluster"


def expect_missing_parent(fake):
    fake.expect("GET", ref("/cache/hub-data"), status=404, response=MISSING)
    fake.expect("GET", ref("/cache"), status=404, response=MISSING)


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_a_listed_root_beside_a_moved_root_is_refused_once_its_parent_is_made_again(fake_api, run_module, check_mode):
    """The fake answers only the parent read, so the refusal is made without reading the listed path itself."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake, path="/cache-old/hub-data/")
    fake.expect("GET", ref("/cache"), response=attributes("/cache/", "2"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [MOVED]}, check_mode=check_mode)

    assert result["failed"] is True
    assert result["msg"] == MOVED_ROOT_REFUSAL
    assert writes(fake) == []


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_a_listed_root_whose_parent_moved_away_is_refused_naming_the_moved_root(fake_api, run_module, check_mode):
    """While the old parent is missing, renaming the directory back is a third way on."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake, path="/cache-old/hub-data/")
    fake.expect("GET", ref("/cache"), status=404, response=MISSING)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [MOVED]}, check_mode=check_mode)

    assert result["failed"] is True
    assert result["msg"] == MOVED_ROOT_REFUSAL + RENAME_BACK
    assert writes(fake) == []


def test_a_listed_root_whose_parent_is_a_file_is_refused_without_the_rename_back(fake_api, run_module):
    """A rename back needs the old parent's path free, which a file there takes."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake, path="/cache-old/hub-data/")
    fake.expect("GET", ref("/cache"), response=attributes("/cache", "2", kind="FS_FILE_TYPE_FILE"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [MOVED]})

    assert result["failed"] is True
    assert result["msg"] == MOVED_ROOT_REFUSAL
    assert writes(fake) == []


def test_a_file_above_the_old_parent_leaves_out_the_rename_back(fake_api, run_module):
    """A path through a file answers 404 like a missing one, but its error class says the path is taken."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake, path="/top-moved/mid/hub-data/")
    fake.expect("GET", ref("/top/mid"), status=404, response={"error_class": "fs_not_a_directory_error", "description": "not a directory"})

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": "/top/mid/hub-data", "hub_root": "/data"}]})

    assert result["failed"] is True
    assert result["msg"] == (
        "spoke root /top/mid/hub-data is new, and this portal's spoke root /top-moved/mid/hub-data maps to hub root /data "
        "too: if it is /top/mid/hub-data, moved when a directory above it was renamed, list /top-moved/mid/hub-data in its "
        "place, or list both to keep both"
    )


def test_every_unlisted_twin_is_named(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True), root(local="102", authorized=True)]))
    expect_root_path(fake, path="/cache-old/hub-data/")
    expect_root_path(fake, file_id="102", path="/cache-older/hub-data/")
    fake.expect("GET", ref("/cache"), response=attributes("/cache/", "2"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [MOVED]})

    assert result["failed"] is True
    assert result["msg"] == (
        "spoke root /cache/hub-data is new, and this portal's spoke roots /cache-old/hub-data and /cache-older/hub-data map "
        "to hub root /data too: if one is /cache/hub-data, moved when a directory above it was renamed, list it in its "
        "place, or list them all to keep them"
    )


def test_a_task_that_lists_one_twin_is_told_to_list_them_all(fake_api, run_module):
    """The task lists the new root and one twin, and the portal has another twin the task leaves out."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True), root(local="102", authorized=True)]))
    expect_root_path(fake, path="/cache-old/hub-data/")
    expect_root_path(fake, file_id="102", path="/cache-older/hub-data/")
    fake.expect("GET", ref("/cache"), response=attributes("/cache/", "2"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": "/cache-old/hub-data", "hub_root": "/data"}, MOVED]})

    assert result["failed"] is True
    assert result["msg"] == (
        "spoke root /cache/hub-data is new, and this portal's spoke root /cache-older/hub-data maps to hub root /data too: "
        "if it is /cache/hub-data, moved when a directory above it was renamed, list /cache-older/hub-data in its place, or "
        "list them all to keep them"
    )


def test_a_task_that_lists_both_roots_proposes_the_new_one(fake_api, run_module):
    """Listing the moved root beside the new one asks for both, as the refusal says."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake, path="/cache-old/hub-data/")
    expect_root_checks(fake, "/cache/hub-data", "/cache")
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": "/cache/hub-data", "hub_root_path": "/data"})
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True), root(local="101", authorized=True)]))
    expect_root_path(fake, file_id="101", path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": "/cache-old/hub-data", "hub_root": "/data"}, MOVED]})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["POST /v2/portal/spokes/1/roots/"]
    assert "notes" not in result


@pytest.mark.parametrize(
    ("listed", "other", "remote_path"),
    [
        ("/cache/hub-data", "/cache-old/hub-data/", "/archive/"),
        ("/cache/hub-data", "/cache-old/data-b/", "/data/"),
        ("/cache/hub-data", "/cache-old/hub-data/", None),
        ("/cache/hub-data", "/hub-data/", "/data/"),
        ("/hub-data", "/cache/hub-data/", "/data/"),
    ],
    ids=["another-hub-root", "another-name", "hub-root-not-reported", "other-directly-under-root", "listed-directly-under-root"],
)
def test_a_root_that_cannot_be_the_listed_one_moved_does_not_refuse_it(fake_api, run_module, listed, other, remote_path):
    """A root of another hub root; one whose name differs (a move keeps the name, since only a directory above it can be
    renamed); one whose hub root the spoke has not reported, as before the hub reports it and always on Qumulo Core
    7.10.0.3; and a pair of which one lies directly under /, since the directory a move renames is never /."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True, remote_path=remote_path)]))
    expect_root_path(fake, path=other)
    expect_root_checks(fake, listed, posixpath.dirname(listed))
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": listed, "hub_root_path": "/data"})
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True, remote_path=remote_path), root(local="101", authorized=True)]))
    expect_root_path(fake, file_id="101", path=listed + "/")

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [{"spoke_root": listed, "hub_root": "/data"}]})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["POST /v2/portal/spokes/1/roots/"]
    assert "notes" not in result


@pytest.mark.parametrize(
    ("other", "remote_path"),
    [("/cache-old/hub-data/", "/archive/"), ("/cache-old/data-b/", "/data/"), ("/cache-old/hub-data/", None)],
    ids=["another-hub-root", "another-name", "hub-root-not-reported"],
)
def test_a_root_that_cannot_be_the_listed_one_moved_leaves_the_parent_refusal_plain(fake_api, run_module, other, remote_path):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True, remote_path=remote_path)]))
    expect_root_path(fake, path=other)
    expect_missing_parent(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [MOVED]})

    assert result["failed"] is True
    assert result["msg"] == MISSING_PARENT


def test_a_listed_root_beside_a_root_whose_directory_is_gone_gets_the_plain_refusal(fake_api, run_module):
    """No API call was seen to remove a root's directory (research R14), so a root without a path is not named."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    fake.expect("GET", f"/v1/files/{SPOKE_ROOT_ID}/info/attributes", status=404, response=MISSING)
    expect_missing_parent(fake)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": [MOVED]})

    assert result["failed"] is True
    assert result["msg"] == MISSING_PARENT


# Once a pause settles, each side reads the portal DISCONNECTED for a few seconds (specs/005-portal-pairing, research
# R13), and a suspended one can too while it settles; the pause drained the spoke, so the delete waits that out.
HELD = [("PORTAL_PAUSED", "paused", "pause"), ("PORTAL_SUSPENDED", "suspended", "suspension")]


@pytest.mark.parametrize(("wire", "kind", "change"), HELD)
def test_absent_on_a_paused_or_suspended_spoke_that_reads_disconnected_waits_it_out(fake_api, run_module, fake_clock, wire, kind, change):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED", type_=wire))
    fake.expect("GET", "/v2/portal/spokes/1", response=spoke(state="ACCEPTED", status="INACTIVE", type_=wire))
    fake.expect("DELETE", "/v2/portal/spokes/1", status=202)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response={"error_class": "fs_portal_not_found_error"})

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == ["DELETE /v2/portal/spokes/1"]
    assert fake_clock.sleeps == [5.0]


@pytest.mark.parametrize(("wire", "kind", "change"), HELD)
def test_absent_on_a_paused_or_suspended_spoke_still_disconnected_after_the_grace_refuses_without_saying_writes_are_lost(
    fake_api, run_module, fake_clock, wire, kind, change
):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED", type_=wire))
    for _attempt in range(int(portal.UNREACHABLE_GRACE // POLL_INTERVAL)):
        fake.expect("GET", "/v2/portal/spokes/1", response=spoke(state="ACCEPTED", status="DISCONNECTED", type_=wire))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the spoke portal to hub {HUB_UUID} is {kind} and still DISCONNECTED after {portal.UNREACHABLE_GRACE}s, so the hub may be lost; the {change} "
        "drained the spoke into the hub, so a forced delete loses no spoke writes; set allow_data_loss=true to force the delete"
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * int(portal.UNREACHABLE_GRACE // POLL_INTERVAL)


# The grace counts answered reads: a poll the spoke cluster does not answer ends it, and it starts again at the next
# answered read that is still unreachable, so the refusal comes a whole grace after that read (#617).
def test_absent_on_a_paused_spoke_is_refused_a_whole_grace_after_the_cluster_answers_again(fake_api, run_module, fake_clock):
    polls = int(portal.UNREACHABLE_GRACE // POLL_INTERVAL)
    held = spoke(state="ACCEPTED", status="DISCONNECTED", type_="PORTAL_PAUSED")
    fake = fake_api(version="7.11.0")
    expect_listed(fake, held)
    for _attempt in range(polls):
        fake.expect("GET", "/v2/portal/spokes/1", raises=LOST)
    for _attempt in range(polls + 1):
        fake.expect("GET", "/v2/portal/spokes/1", response=held)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"})

    assert result["failed"] is True
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} is paused and still DISCONNECTED after {portal.UNREACHABLE_GRACE}s, ")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (2 * polls + 1)


def test_absent_on_a_paused_spoke_whose_cluster_stops_answering_fails_as_not_answering_at_wait_timeout(fake_api, run_module, fake_clock):
    """No refusal on the read made before the cluster stopped answering."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED", type_="PORTAL_PAUSED"))
    for _attempt in range(4):
        fake.expect("GET", "/v2/portal/spokes/1", raises=LOST)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 20})

    assert (result["failed"], result["changed"]) == (True, False)
    # The parentheses quote the last failure the wait polled past, as every wait that read nothing says.
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} is not answering (")
    assert result["msg"].endswith("Connection reset by peer) after 20s")
    assert writes(fake) == []


# A delete's wait that runs to wait_timeout names the whole wait: though the grace restarted at each answer, and when
# wait_timeout is shorter than the grace.
def test_absent_on_a_paused_spoke_whose_cluster_answers_every_other_poll_names_the_whole_wait_at_wait_timeout(fake_api, run_module, fake_clock):
    held = spoke(state="ACCEPTED", status="DISCONNECTED", type_="PORTAL_PAUSED")
    fake = fake_api(version="7.11.0")
    expect_listed(fake, held)
    for _attempt in range(12):
        fake.expect("GET", "/v2/portal/spokes/1", raises=LOST)
        fake.expect("GET", "/v2/portal/spokes/1", response=held)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 120})

    assert (result["failed"], result.get("changed", False)) == (True, False)
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} is paused and still DISCONNECTED after 120s, so the hub may be lost; ")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * 24


def test_absent_on_a_paused_spoke_whose_wait_timeout_runs_out_within_the_grace_names_the_whole_wait(fake_api, run_module, fake_clock):
    held = spoke(state="ACCEPTED", status="DISCONNECTED", type_="PORTAL_PAUSED")
    fake = fake_api(version="7.11.0")
    expect_listed(fake, held)
    for _attempt in range(4):
        fake.expect("GET", "/v2/portal/spokes/1", response=held)

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent", "wait_timeout": 20})

    assert (result["failed"], result.get("changed", False)) == (True, False)
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} is paused and still DISCONNECTED after 20s, so the hub may be lost; ")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * 4


def test_absent_on_a_paused_spoke_that_reads_disconnected_in_check_mode_refuses_at_once(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, spoke(state="ACCEPTED", status="DISCONNECTED", type_="PORTAL_PAUSED"))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "state": "absent"}, check_mode=True)

    assert result["failed"] is True
    assert result["msg"].startswith(f"the spoke portal to hub {HUB_UUID} is paused and DISCONNECTED, so the hub may be lost; ")
    assert fake_clock.sleeps == []


# The read-back after a write against a spoke portal another writer changed (#482)

MOVED_HUB_HOST = {"address": "10.0.0.20", "port": 3713}
NEW_ROOT = {"spoke_root": "/cache/hub-data", "hub_root": "/data"}


def expect_new_root_proposed(fake):
    expect_root_checks(fake, "/cache/hub-data", "/cache")
    fake.expect("POST", "/v2/portal/spokes/1/roots/", body={"spoke_root_path": "/cache/hub-data", "hub_root_path": "/data"})


def test_the_read_back_ignores_another_writers_change_to_hub_hosts_the_task_leaves_unset(fake_api, run_module):
    """Another client moves hub_hosts between the root's proposal and the read-back; the task names only a new root."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)
    expect_new_root_proposed(fake)
    expect_listed(fake, spoke(**ACCEPTED, hosts=[MOVED_HUB_HOST], roots=[root(authorized=True), root(local="101")]))
    expect_root_path(fake, file_id="101", path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "roots": [NEW_ROOT]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["portal"]["hub_hosts"] == [MOVED_HUB_HOST]


@pytest.mark.parametrize(
    "changed",
    [
        {"roots": [root(local="101")]},
        {"type_": "PORTAL_READ_ONLY"},
    ],
    ids=["root", "type"],
)
def test_the_read_back_ignores_another_writers_root_or_type_beside_the_task_s_hub_hosts(fake_api, run_module, changed):
    """The task sets hub_hosts alone. Between the PATCH and the read-back another client proposes a root on the spoke, or the
    hub drains the portal to read_only."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("PATCH", "/v2/portal/spokes/1", body={"hub_hosts": [MOVED_HUB_HOST]})
    expect_listed(fake, spoke(**ACCEPTED, hosts=[MOVED_HUB_HOST], **changed))
    if "roots" in changed:
        expect_root_path(fake, file_id="101", path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "hub_hosts": [{"address": "10.0.0.20"}]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_a_lost_patch_is_reconciled_when_another_writer_proposed_a_root(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("PATCH", "/v2/portal/spokes/1", body={"hub_hosts": [MOVED_HUB_HOST]}, raises=LOST)
    expect_listed(fake, spoke(**ACCEPTED, hosts=[MOVED_HUB_HOST], roots=[root(local="101")]))
    expect_root_path(fake, file_id="101", path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "hub_hosts": [{"address": "10.0.0.20"}]})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]


def test_a_patch_the_read_back_does_not_show_fails_on_hub_hosts_alone(fake_api, run_module):
    """The read-back shows the old hub_hosts, and another client's root and type; expected and observed name hub_hosts alone."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("PATCH", "/v2/portal/spokes/1", body={"hub_hosts": [MOVED_HUB_HOST]})
    expect_listed(fake, spoke(**ACCEPTED, type_="PORTAL_READ_ONLY", roots=[root(local="101")]))
    expect_root_path(fake, file_id="101", path="/cache/hub-data/")

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "hub_hosts": [{"address": "10.0.0.20"}]})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"] == f"the spoke portal to hub {HUB_UUID} did not converge on hub_hosts"
    assert (result["expected"], result["observed"]) == ({"hub_hosts": [MOVED_HUB_HOST]}, {"hub_hosts": [HUB_HOST]})


def test_a_proposed_root_the_read_back_does_not_show_fails_naming_the_task_s_roots_alone(fake_api, run_module):
    """The spoke already has an authorized root the task does not name; expected holds only the root the task proposed."""
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))
    expect_root_path(fake)
    expect_new_root_proposed(fake)
    expect_listed(fake, spoke(**ACCEPTED, roots=[root(authorized=True)]))

    result = run_module(portal_spoke, {**CONNECTION, "hub_cluster_uuid": HUB_UUID, "roots": [NEW_ROOT]})

    assert result["failed"] is True
    assert result["msg"] == f"the spoke portal to hub {HUB_UUID} did not converge on roots"
    assert result["expected"] == {"roots": [{**NEW_ROOT, "authorized": False}]}


def test_a_created_spoke_is_compared_on_its_type(fake_api, run_module):
    """A create sends the type; a read-back that shows another type fails on it, though an existing portal's type is not compared."""
    fake = fake_api()
    expect_listed(fake)
    fake.expect("POST", SPOKES, body={"type": "PORTAL_READ_WRITE", "hub_hosts": [HUB_HOST]}, response=spoke())
    expect_listed(fake, spoke(type_="PORTAL_READ_ONLY"))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "roots": []})

    assert result["failed"] is True
    assert result["msg"] == f"the spoke portal to hub {HUB_UUID} did not converge on type"
    assert (result["expected"], result["observed"]) == ({"type": "read_write"}, {"type": "read_only"})


# A PATCH answered 404 reads the spoke again, so another client's delete says so (#489).
SPOKE_GONE = {"error_class": "fs_portal_not_found_error", "description": "Spoke 1 not found"}
MOVED_HOSTS = {"hub_hosts": [{"address": "10.0.0.20", "port": 3713}]}


def test_a_patch_answered_404_whose_reread_finds_the_spoke_deleted_fails_as_deleted(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("PATCH", "/v2/portal/spokes/1", body=MOVED_HOSTS, status=404, response=SPOKE_GONE)
    fake.expect("GET", "/v2/portal/spokes/1", status=404, response=SPOKE_GONE)

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "hub_hosts": [{"address": "10.0.0.20"}], "roots": []})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the spoke portal to hub {HUB_UUID} was deleted by another client after this task read it, so the task's write to it was not "
        "applied; re-run the task (HTTP 404 fs_portal_not_found_error: Spoke 1 not found)"
    )
    assert (result["status"], result["error_class"]) == (404, "fs_portal_not_found_error")
    assert not result.get("changed")


def test_a_patch_answered_404_whose_reread_finds_the_spoke_fails_with_the_404(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, spoke(**ACCEPTED))
    fake.expect("PATCH", "/v2/portal/spokes/1", body=MOVED_HOSTS, status=404, response=SPOKE_GONE)
    fake.expect("GET", "/v2/portal/spokes/1", response=spoke(**ACCEPTED))

    result = run_module(portal_spoke, {**CONNECTION, **ARGS, "hub_hosts": [{"address": "10.0.0.20"}], "roots": []})

    assert result["failed"] is True
    assert result["msg"].startswith("PATCH /v2/portal/spokes/1 failed: HTTP 404 fs_portal_not_found_error")
