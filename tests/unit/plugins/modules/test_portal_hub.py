# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.portal_hub, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.10.3 returns."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils import portal
from ansible_collections.qumulo.cluster.plugins.module_utils.polling import POLL_INTERVAL
from ansible_collections.qumulo.cluster.plugins.modules import portal_hub
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "hub01.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
SPOKE_UUID = "625d63a2-9663-4b0e-9d45-ec119a5a9a49"
SPOKE_HOST = {"address": "10.0.1.20", "port": 3713}
ARGS = {"spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.20"}], "authorized_roots": ["/data"]}
HUBS = "/v2/portal/hubs/"
HUB = "/v2/portal/hubs/3"
DATA_ID = "200"
ARCHIVE_ID = "201"
LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))
GONE = {"error_class": "fs_portal_not_found_error", "description": "Hub 3 not found"}
# The grace a portal that reads unreachable gets, and the polls the module makes in it, one every POLL_INTERVAL.
GRACE = portal.UNREACHABLE_GRACE
POLLS = int(GRACE // POLL_INTERVAL)


def hub(*, spoke=SPOKE_UUID, hosts=(), type_="PORTAL_READ_WRITE", state="PENDING", status="INACTIVE", pending=(), authorized=()):
    return {
        "id": 3,
        "type": type_,
        "state": state,
        "status": status,
        "spoke_hosts": list(hosts),
        "spoke_cluster_uuid": spoke,
        "spoke_cluster_name": "edge01",
        "filesystem_uuid": CLUSTER_ID,
        "pending_roots": list(pending),
        "authorized_roots": list(authorized),
    }


ACCEPTED = {"state": "ACCEPTED", "status": "ACTIVE", "hosts": [SPOKE_HOST]}


def expect_listed(fake, *entries):
    fake.expect("GET", HUBS, response={"entries": list(entries)})


def expect_root_path(fake, file_id=DATA_ID, path="/data/"):
    fake.expect("GET", f"/v1/files/{file_id}/info/attributes", response={"path": path, "id": file_id, "type": "FS_FILE_TYPE_DIRECTORY"})


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method != "GET" and not e.background]


def test_pending_proposal_is_accepted_with_its_spoke_hosts_and_root(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect(
        "POST", f"{HUB}/accept", body={"spoke_hosts": [SPOKE_HOST], "authorized_roots": [DATA_ID]}, response=hub(state="ACCEPTED", status="DISCONNECTED")
    )
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status="DISCONNECTED", hosts=[SPOKE_HOST], authorized=[DATA_ID]))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS}, diff=True)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["portal"] == {
        "hub_cluster_uuid": CLUSTER_ID,
        "spoke_cluster_uuid": SPOKE_UUID,
        "hub_hosts": None,
        "spoke_hosts": [SPOKE_HOST],
        "type": "read_write",
        "state": "ACCEPTED",
        "status": "ACTIVE",
        "roots": [{"spoke_root": None, "hub_root": "/data", "authorized": True}],
    }
    assert (result["diff"]["before"]["state"], result["diff"]["after"]["state"]) == ("PENDING", "ACCEPTED")
    assert fake_clock.sleeps == [5.0]


def test_accept_authorizes_only_the_listed_roots(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID, ARCHIVE_ID]))
    expect_root_path(fake)
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    fake.expect("POST", f"{HUB}/accept", body={"spoke_hosts": [SPOKE_HOST], "authorized_roots": [DATA_ID]})
    fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[ARCHIVE_ID], authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["changed"] is True, result.get("msg")
    assert result["portal"]["roots"] == [
        {"spoke_root": None, "hub_root": "/archive", "authorized": False},
        {"spoke_root": None, "hub_root": "/data", "authorized": True},
    ]


def test_accept_then_sets_a_differing_type(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", response=hub(state="ACCEPTED", status="DISCONNECTED"))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, response=hub(state="ACCEPTED", status="DISCONNECTED", type_="PORTAL_READ_ONLY"))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY", authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"POST {HUB}/accept", f"PATCH {HUB}"]


def test_type_refused_after_the_accept_reports_the_change(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept")
    fake.expect("PATCH", HUB, status=400, response={"error_class": "http_bad_request_error", "description": "type not allowed"})

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"].endswith("; this task had already accepted the portal")


def test_accepted_matching_hub_is_unchanged_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, authorized=[DATA_ID]))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_write"})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"] == {
        "hub_cluster_uuid": CLUSTER_ID,
        "spoke_cluster_uuid": SPOKE_UUID,
        "hub_hosts": None,
        "spoke_hosts": [SPOKE_HOST],
        "type": "read_write",
        "state": "ACCEPTED",
        "status": "ACTIVE",
        "roots": [{"spoke_root": None, "hub_root": "/data", "authorized": True}],
    }
    assert writes(fake) == []


def test_same_spoke_hosts_in_another_order_send_no_patch(fake_api, run_module):
    """QUIRK-005: a PATCH that repeats the stored hosts would still rewrite the record and re-check connectivity."""
    second = {"address": "10.0.1.21", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "hosts": [SPOKE_HOST, second]}))

    hosts = [{"address": "10.0.1.21"}, {"address": "10.0.1.20", "port": 3713}]
    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": hosts})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_root_whose_directory_is_gone_is_compared_without_failing(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, authorized=[DATA_ID, ARCHIVE_ID]))
    expect_root_path(fake)
    fake.expect("GET", f"/v1/files/{ARCHIVE_ID}/info/attributes", status=404, response={"error_class": "fs_no_such_entry_error"})

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["roots"] == [
        {"spoke_root": None, "hub_root": None, "authorized": True},
        {"spoke_root": None, "hub_root": "/data", "authorized": True},
    ]


def test_spoke_uuid_matches_whatever_its_case(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID.upper()})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_spoke_uuid_is_reported_in_lower_case(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, spoke=SPOKE_UUID.upper()))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["spoke_cluster_uuid"] == SPOKE_UUID


def test_differing_type_drains_and_waits_until_accepted_as_read_only(fake_api, run_module, fake_clock):
    """The hub shows the old type for a while after the PATCH, then QUIESCING until the spoke's writes reach it."""
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, response=hub(**{**ACCEPTED, "state": "QUIESCING"}))
    fake.expect("GET", HUB, response=hub(**ACCEPTED))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "QUIESCING", "status": "INACTIVE"}))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "QUIESCING", "status": "ACTIVE"}, type_="PORTAL_READ_ONLY"))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "status": "INACTIVE"}, type_="PORTAL_READ_ONLY"))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"})

    assert result["changed"] is True, result.get("msg")
    assert result["portal"]["type"] == "read_only"
    assert fake_clock.sleeps == [5.0, 5.0, 5.0, 5.0]


@pytest.mark.parametrize("unsettled", [{"state": "QUIESCING"}, {"status": "DISCONNECTED"}], ids=["transition", "not-active"])
def test_unchanged_hub_still_settling_is_waited_out(fake_api, run_module, fake_clock, unsettled):
    """A re-run during a drain finds nothing to change, and waits for the drain as the first run did."""
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, **unsettled}, type_="PORTAL_READ_ONLY"))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, **unsettled}, type_="PORTAL_READ_ONLY"))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"})

    assert result["changed"] is False, result.get("msg")
    assert (result["portal"]["state"], result["portal"]["status"]) == ("ACCEPTED", "ACTIVE")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0]


def test_unchanged_hub_settling_without_wait_is_read_once(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "QUIESCING"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait": False})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["state"] == "QUIESCING"
    assert fake_clock.sleeps == []


def test_unchanged_hub_that_never_settles_fails_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DISCONNECTED"}))
    for _attempt in range(3):
        fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "status": "DISCONNECTED"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": 10})

    assert result["failed"] is True
    assert result["changed"] is False
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type read_write) after 10s; waited for ACCEPTED "
        "and ACTIVE, or INACTIVE once suspended"
    )


def test_differing_spoke_hosts_and_type_are_patched_together(fake_api, run_module):
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"spoke_hosts": [moved], "type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "hosts": [moved]}, type_="PORTAL_READ_ONLY"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "type": "read_only"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"PATCH {HUB}"]


def test_pending_root_is_authorized_on_an_accepted_hub(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}")
    fake.expect("GET", HUB, response=hub(**ACCEPTED, authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "authorized_roots": ["/data/"]}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["before"]["roots"] == [{"spoke_root": None, "hub_root": "/data", "authorized": False}]
    assert result["diff"]["after"]["roots"] == [{"spoke_root": None, "hub_root": "/data", "authorized": True}]
    assert writes(fake) == [f"POST {HUB}/roots/{DATA_ID}"]


def test_only_the_pending_root_is_authorized_beside_an_authorized_one(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[ARCHIVE_ID], authorized=[DATA_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{ARCHIVE_ID}")
    fake.expect("GET", HUB, response=hub(**ACCEPTED, authorized=[DATA_ID, ARCHIVE_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "authorized_roots": ["/data", "/archive"]})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"POST {HUB}/roots/{ARCHIVE_ID}"]


def test_root_not_proposed_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "authorized_roots": ["/data", "/archive"]})

    assert result["failed"] is True
    assert result["msg"] == (f"hub root /archive is not proposed by spoke {SPOKE_UUID}; propose it with qumulo.cluster.portal_spoke on the spoke first")
    assert writes(fake) == []


MISMATCH_REMEDY = (
    "if the spoke root meant for /archive was proposed with another hub root, either list that hub root in place of "
    "/archive, or, since a root cannot change in place, delete the spoke portal and propose it again with /archive; "
    "otherwise propose /archive with qumulo.cluster.portal_spoke on the spoke first"
)


def test_root_not_proposed_while_the_spoke_proposed_another_names_both_and_the_remedy(fake_api, run_module):
    """On 7.10.3 the spoke reports a root's hub path only once the hub has, so portal_spoke may not have refused it."""
    fake = fake_api(version="7.10.3")
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "authorized_roots": ["/archive"]})

    assert result["failed"] is True
    assert (
        result["msg"] == f"hub root /archive is not proposed by spoke {SPOKE_UUID}; the spoke proposed /data, which this task does not list; " + MISMATCH_REMEDY
    )
    assert writes(fake) == []


def test_on_7_10_0_3_a_root_not_proposed_while_the_spoke_proposed_another_names_the_release(fake_api, run_module):
    """Issue #424: on 7.10.0.3 portal_spoke passes a wrong inventory hub_root, and this step is where it shows."""
    fake = fake_api(version="7.10.0.3")
    record = {key: value for key, value in hub(**ACCEPTED, authorized=[DATA_ID]).items() if key != "filesystem_uuid"}
    expect_listed(fake, record)
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "authorized_roots": ["/archive"]})

    assert result["failed"] is True
    assert result["msg"] == (
        f"hub root /archive is not proposed by spoke {SPOKE_UUID}; the spoke proposed /data, which this task does not list; "
        "a spoke on Qumulo Core 7.10.0.3 does not report the hub root each spoke root was proposed with, so "
        "qumulo.cluster.portal_spoke cannot tell when its listed hub_root differs; " + MISMATCH_REMEDY
    )
    assert writes(fake) == []


DRAIN_REFUSAL = "a change of type to read_only requires Qumulo Core 7.10.3 or later; hub01.example.com runs 7.10.0.3"


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
def test_on_7_10_0_3_a_change_to_read_only_fails_with_the_gate_before_any_write(fake_api, run_module, check_mode):
    """Issue #453: Qumulo Core 7.10.0.3 answers the PATCH with HTTP 400 "A portal cannot be made read-only"."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, hub(**ACCEPTED))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"}, check_mode=check_mode)

    assert result["failed"] is True
    assert not result.get("changed")
    assert result["msg"] == DRAIN_REFUSAL
    assert writes(fake) == []


def test_on_7_10_0_3_accepting_as_read_only_fails_before_the_accept(fake_api, run_module):
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert result["failed"] is True
    assert result["msg"] == DRAIN_REFUSAL
    assert writes(fake) == []


def test_on_7_10_0_3_a_read_only_portal_asked_read_only_is_unchanged(fake_api, run_module):
    """The refusal is of the change alone: a portal already read-only needs no PATCH."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, hub(**ACCEPTED, type_="PORTAL_READ_ONLY"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_relative_root_fails_before_any_request(fake_api, run_module):
    fake = fake_api()

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "authorized_roots": ["data"]})

    assert result["failed"] is True
    assert result["msg"] == "authorized_roots[] must be an absolute path, not 'data'"
    assert fake.log == []


def test_accept_without_spoke_hosts_fails_before_any_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub())

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID})

    assert result["failed"] is True
    assert result["msg"] == f"spoke_hosts is needed to accept the hub portal for spoke {SPOKE_UUID}"
    assert writes(fake) == []


def test_missing_proposal_fails_and_names_portal_spoke(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(spoke=CLUSTER_ID))

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["msg"] == f"spoke {SPOKE_UUID} has proposed no portal to this hub; run qumulo.cluster.portal_spoke on the spoke first"
    assert writes(fake) == []


def test_missing_proposal_in_check_mode_is_predicted_with_a_note(fake_api, run_module):
    """In a check-mode run of the pairing, the spoke's proposal is predicted too, so the hub predicts the accept."""
    fake = fake_api()
    expect_listed(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == [f"spoke {SPOKE_UUID} has proposed no portal to this hub yet; qumulo.cluster.portal_spoke on the spoke proposes it"]
    assert result["portal"]["roots"] == [{"spoke_root": None, "hub_root": "/data", "authorized": True}]


def test_check_mode_reports_the_accept_and_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS}, check_mode=True, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["after"]["state"] == "ACCEPTED"
    assert writes(fake) == []


def test_hub_being_deleted_fails(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "DELETING"}))

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["msg"] == f"the hub portal for spoke {SPOKE_UUID} is being deleted; wait until it is gone, then propose it again from the spoke"
    assert writes(fake) == []


def test_two_hubs_for_one_spoke_fail(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(), {**hub(), "id": 4})

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["failed"] is True
    assert result["msg"] == f"this cluster has 2 hub portals for spoke {SPOKE_UUID} (ids 3, 4); delete all but one"


def test_suspending_on_7_10_3_fails_as_a_state_that_release_lacks(fake_api, run_module):
    fake = fake_api(version="7.10.3")
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "SUSPENDING"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"})

    assert result["failed"] is True
    assert result["msg"] == f"the hub portal for spoke {SPOKE_UUID} reports state SUSPENDING, which Qumulo Core 7.10.3 does not have"


def test_suspending_on_7_11_is_waited_out(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "SUSPENDING"}))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"})

    assert result["changed"] is True, result.get("msg")


def test_without_wait_returns_the_portal_read_just_after_the_write(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "QUIESCING"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only", "wait": False})

    assert result["changed"] is True, result.get("msg")
    assert result["portal"]["state"] == "QUIESCING"
    assert fake_clock.sleeps == []


# Without wait the read after the write is one read until retry_timeout, as the client retries any request: not a poll
# until wait_timeout, and its failure names no goal of a wait (#617).
@pytest.mark.parametrize("lost", [False, True], ids=["answered", "lost"])
def test_without_wait_a_read_after_the_write_that_goes_unanswered_fails_at_retry_timeout(fake_api, run_module, fake_clock, lost):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, raises=LOST if lost else None)
    for _attempt in range(3):
        fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only", "wait": False, "retry_timeout": 3})

    assert (result["failed"], result["changed"]) == (True, True)
    assert f"the hub portal for spoke {SPOKE_UUID} is not answering (https://hub01.example.com" in result["msg"]
    assert result["msg"].endswith("8000 unreachable: [Errno 104] Connection reset by peer) after 3s")
    assert "waited for" not in result["msg"]
    assert result.get("maybe_applied") is (True if lost else None)
    assert fake_clock.sleeps == [1.0, 2.0]


# An accept or a change of type makes the hub briefly unavailable (spec 005), and a gateway in front of a restarting node
# answers for it, so the read waits through those answers as a wait's poll does, until retry_timeout.
@pytest.mark.parametrize(
    ("status", "response"),
    [(500, {"error_class": "internal_error", "description": "the portal is restarting"}), (404, b"<html>not found</html>"), (200, b"<html>ok</html>")],
    ids=["5xx", "gateway-404", "not-json"],
)
def test_without_wait_the_read_after_an_accept_waits_through_an_answer_that_is_not_the_portal(fake_api, run_module, fake_clock, status, response):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", body={"spoke_hosts": [SPOKE_HOST], "authorized_roots": [DATA_ID]})
    fake.expect("GET", HUB, status=status, response=response)
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status="DISCONNECTED", hosts=[SPOKE_HOST], authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "wait": False})

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is True
    assert result["portal"]["state"] == "ACCEPTED"
    assert fake_clock.sleeps == [1.0]


def test_wait_past_the_timeout_names_the_last_state(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    for _attempt in range(3):
        fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "QUIESCING", "status": "DISCONNECTED"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only", "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is QUIESCING (status DISCONNECTED, type read_write) after 10s; waited for ACCEPTED and ACTIVE as read_only"
    )
    assert result["changed"] is True


# Inside a wait, the path of a root first seen there, as one another client proposes, is read as a poll is: once, with
# no client retry, and a read that goes unanswered, or that a gateway answers, counts as a poll that read nothing.
@pytest.mark.parametrize(
    "unanswered",
    [{"raises": LOST}, {"status": 502, "response": b"<html>bad gateway</html>"}, {"status": 404, "response": b"<html>not found</html>"}],
    ids=["lost", "gateway-502", "gateway-404"],
)
def test_a_wait_reads_the_path_of_a_root_first_seen_there_as_a_poll(fake_api, run_module, fake_clock, unanswered):
    fake = fake_api()
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=accepted(state="QUIESCING", pending=[ARCHIVE_ID]))
    fake.expect("GET", f"/v1/files/{ARCHIVE_ID}/info/attributes", **unanswered)
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", pending=[ARCHIVE_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert not result.get("failed"), result.get("msg")
    assert result["portal"]["roots"] == [
        {"spoke_root": None, "hub_root": "/archive", "authorized": False},
        {"spoke_root": None, "hub_root": "/data", "authorized": True},
    ]
    assert fake_clock.sleeps == [5.0]


def test_a_wait_whose_last_poll_cannot_read_a_new_root_s_path_fails_as_not_answering(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    for _attempt in range(3):
        fake.expect("GET", HUB, response=accepted(state="QUIESCING", pending=[ARCHIVE_ID]))
        fake.expect("GET", f"/v1/files/{ARCHIVE_ID}/info/attributes", raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only", "wait_timeout": 10})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is not answering (")
    assert result["msg"].endswith("Connection reset by peer) after 10s; waited for ACCEPTED and ACTIVE as read_only")
    assert fake_clock.sleeps == [5.0, 5.0]


def test_lost_accept_is_reconciled_by_reading_back(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, response=hub(**ACCEPTED, authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]


# With wait=false the read back after a lost write is a single read, which must still show what the task declared
# before the write counts as landed (#506).
def test_lost_accept_without_wait_is_reconciled_when_the_read_shows_it(fake_api, run_module, fake_clock):
    """Just after an accept the hub reads the portal DISCONNECTED; a read without wait does not wait for ACTIVE."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status="DISCONNECTED", hosts=[SPOKE_HOST], authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "wait": False})

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert fake_clock.sleeps == []


def test_lost_accept_without_wait_that_the_read_does_not_show_may_not_have_been_applied(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, response=hub(pending=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "wait": False})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].startswith(f"POST {HUB}/accept: the connection was lost after the request was sent; the change may or may not")
    assert f"; reading back did not confirm it: the hub portal for spoke {SPOKE_UUID} did not converge on roots, spoke_hosts, state" in result["msg"]
    assert result["expected"] == {
        "roots": [{"spoke_root": None, "hub_root": "/data", "authorized": True}],
        "spoke_hosts": [SPOKE_HOST],
        "state": "ACCEPTED",
    }
    assert result["observed"] == {
        "roots": [{"spoke_root": None, "hub_root": "/data", "authorized": False}],
        "spoke_hosts": [],
        "state": "PENDING",
    }
    assert "notes" not in result
    assert fake_clock.sleeps == []


def test_lost_authorization_without_wait_that_the_read_does_not_show_may_not_have_been_applied(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}", raises=LOST)
    fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "wait": False})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert "did not converge on roots" in result["msg"]


def test_lost_spoke_hosts_patch_without_wait_that_the_read_does_not_show_may_not_have_been_applied(fake_api, run_module):
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"spoke_hosts": [moved]}, raises=LOST)
    fake.expect("GET", HUB, response=hub(**ACCEPTED))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "wait": False})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert "did not converge on spoke_hosts" in result["msg"]
    assert (result["expected"], result["observed"]) == ({"spoke_hosts": [moved]}, {"spoke_hosts": [SPOKE_HOST]})


@pytest.mark.parametrize(
    ("state", "type_"),
    [("QUIESCING", "PORTAL_READ_WRITE"), ("ACCEPTED", "PORTAL_READ_ONLY")],
    ids=["drain-under-way", "drained"],
)
def test_lost_type_patch_without_wait_is_reconciled_when_the_read_shows_the_drain(fake_api, run_module, state, type_):
    """A portal on its way to the declared type shows the PATCH landed, though it reads its old type until the drain ends."""
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, raises=LOST)
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": state}, type_=type_))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only", "wait": False})

    assert result["changed"] is True, result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["portal"]["state"] == state


def test_lost_type_patch_without_wait_that_the_read_does_not_show_may_not_have_been_applied(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, raises=LOST)
    fake.expect("GET", HUB, response=hub(**ACCEPTED))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only", "wait": False})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert "did not converge on type" in result["msg"]
    assert (result["expected"], result["observed"]) == ({"type": "read_only"}, {"type": "read_write"})


@pytest.mark.parametrize(
    ("named", "wire", "state", "moving_to"),
    [
        ("read_only", "PORTAL_READ_ONLY", "PAUSING", "paused"),
        ("read_only", "PORTAL_READ_ONLY", "SUSPENDING", "suspended"),
        ("read_write", "PORTAL_READ_WRITE", "QUIESCING", "read_only"),
    ],
    ids=["pausing", "suspending", "quiescing"],
)
def test_lost_type_patch_without_wait_whose_read_shows_another_change_under_way_may_not_have_been_applied(fake_api, run_module, named, wire, state, moving_to):
    """Another client's change under way: a pause or a suspension from read_write reads read_only until it settles (R13),
    and a drain reads its old type, so the type the read shows says nothing of where the portal is going."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, hub(**ACCEPTED, type_="PORTAL_PAUSED"))
    fake.expect("PATCH", HUB, body={"type": wire}, raises=LOST)
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": state}, type_=wire))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": named, "wait": False})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(f"did not converge on type: it is {state}, on its way to {moving_to}")
    assert (result["expected"], result["observed"]) == ({"type": named}, {"type": named, "state": state})
    assert "notes" not in result


# A lost accept or root authorization that one read shows took, with the portal still in the state the task planned its
# later writes for, lets the run send those writes, which were never sent, as local_group does. Otherwise the lost write
# stops them, the read after it is compared at once, with or without wait, since waiting cannot bring what an unsent
# write would have set, and the failure names the writes not sent (#617).
# A run that accepts a portal and pauses or suspends it reads it DISCONNECTED while the new link comes up, and is not
# refused, so the read after a lost accept that shows the portal so carries on to the pause or the suspension.
@pytest.mark.parametrize(
    ("kind", "status"), [("read_only", "ACTIVE"), ("paused", "ACTIVE"), ("suspended", "INACTIVE")], ids=["read_only", "paused", "suspended"]
)
@pytest.mark.parametrize("wait", [True, False], ids=["wait", "no-wait"])
def test_a_lost_accept_that_the_read_shows_sends_the_type_patch_after_it(fake_api, run_module, fake_clock, wait, kind, status):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status="DISCONNECTED", hosts=[SPOKE_HOST], authorized=[DATA_ID]))
    fake.expect("PATCH", HUB, body={"type": portal.wire_type(kind)})
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status=status, hosts=[SPOKE_HOST], type_=portal.wire_type(kind), authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind, "wait": wait})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert result["portal"]["type"] == kind
    assert writes(fake) == [f"POST {HUB}/accept", f"PATCH {HUB}"]
    assert fake_clock.sleeps == []


@pytest.mark.parametrize("wait", [True, False], ids=["wait", "no-wait"])
def test_a_lost_accept_that_the_read_does_not_show_names_the_type_patch_not_sent_after_it(fake_api, run_module, fake_clock, wait):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    for _read in range(2):
        fake.expect("GET", HUB, response=hub(pending=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only", "wait": wait})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(
        f"; reading back did not confirm it: the hub portal for spoke {SPOKE_UUID} did not converge on roots, spoke_hosts, state, type; "
        "not sent after the lost write: set type; run the task again"
    )
    assert writes(fake) == [f"POST {HUB}/accept"]
    assert fake_clock.sleeps == []


@pytest.mark.parametrize("wait", [True, False], ids=["wait", "no-wait"])
def test_a_lost_accept_whose_read_fails_names_the_type_patch_not_sent_after_it(fake_api, run_module, fake_clock, wait):
    """The read that decides whether to carry on retries as any request does, here not at all, and its failure fails the task."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only", "wait": wait, "retry_timeout": 0})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].startswith(f"POST {HUB}/accept: the connection was lost after the request was sent; ")
    assert "; reading back failed: " in result["msg"]
    assert result["msg"].endswith("; not sent after the lost write: set type; run the task again")
    assert writes(fake) == [f"POST {HUB}/accept"]


# An accept makes the hub briefly unavailable (spec 005), so the read that decides whether to carry on waits through
# what the read without wait does, until retry_timeout.
@pytest.mark.parametrize(
    ("status", "response"),
    [(500, {"error_class": "internal_error", "description": "the portal is restarting"}), (404, b"<html>not found</html>"), (200, b"<html>ok</html>")],
    ids=["5xx", "gateway-404", "not-json"],
)
def test_a_lost_accept_whose_read_is_first_answered_by_another_than_the_portal_carries_on(fake_api, run_module, fake_clock, status, response):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, status=status, response=response)
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status="DISCONNECTED", hosts=[SPOKE_HOST], authorized=[DATA_ID]))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY", authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert writes(fake) == [f"POST {HUB}/accept", f"PATCH {HUB}"]
    assert fake_clock.sleeps == [1.0]


def test_a_lost_root_authorization_that_the_read_shows_sends_the_writes_after_it(fake_api, run_module, fake_clock):
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[ARCHIVE_ID, DATA_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{ARCHIVE_ID}", raises=LOST)
    fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[DATA_ID], authorized=[ARCHIVE_ID]))
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}")
    fake.expect("PATCH", HUB, body={"spoke_hosts": [moved]})
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "hosts": [moved]}, authorized=[ARCHIVE_ID, DATA_ID]))

    result = run_module(
        portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "authorized_roots": ["/archive", "/data"]}
    )

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert writes(fake) == [f"POST {HUB}/roots/{ARCHIVE_ID}", f"POST {HUB}/roots/{DATA_ID}", f"PATCH {HUB}"]
    assert fake_clock.sleeps == []


@pytest.mark.parametrize("unanswered", [False, True], ids=["answered", "first-poll-unanswered"])
@pytest.mark.parametrize(
    "read",
    [hub(**ACCEPTED, pending=[ARCHIVE_ID, DATA_ID]), hub(**{**ACCEPTED, "state": "QUIESCING"}, pending=[DATA_ID], authorized=[ARCHIVE_ID])],
    ids=["not-authorized", "another-change-under-way"],
)
def test_a_lost_root_authorization_that_the_read_does_not_show_names_the_writes_not_sent_after_it(fake_api, run_module, fake_clock, read, unanswered):
    """A portal another client set draining since the task's first read is not the one the task planned its writes for.
    The wait polls past a poll that reads nothing, and compares the first answered read."""
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[ARCHIVE_ID, DATA_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{ARCHIVE_ID}", raises=LOST)
    fake.expect("GET", HUB, response=read)
    if unanswered:
        fake.expect("GET", HUB, raises=LOST)
    fake.expect("GET", HUB, response=read)

    result = run_module(
        portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "authorized_roots": ["/archive", "/data"]}
    )

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(
        "did not converge on roots, spoke_hosts; not sent after the lost write: authorize hub root /data, set spoke_hosts; run the task again"
    )
    assert writes(fake) == [f"POST {HUB}/roots/{ARCHIVE_ID}"]
    assert result["expected"]["spoke_hosts"] == [moved]
    assert fake_clock.sleeps == ([5.0] if unanswered else [])


def test_a_lost_accept_whose_read_finds_the_portal_gone_names_the_type_patch_not_sent(fake_api, run_module, fake_clock):
    """The spoke deleted the portal meanwhile."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    for _read in range(2):
        fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(
        f"; reading back did not confirm it: the hub portal for spoke {SPOKE_UUID} is missing after the write; not sent after the lost write: set type; "
        "run the task again"
    )
    assert writes(fake) == [f"POST {HUB}/accept"]


# Every PATCH follows a diff (QUIRK-005): one sent after a lost write leaves out what the read after that write shows
# another client already set, and is not sent when that leaves nothing.
MOVED = {"address": "10.0.1.30", "port": 3713}


@pytest.mark.parametrize(
    ("args", "read", "patch"),
    [
        ({}, hub(**{**ACCEPTED, "hosts": [MOVED]}, authorized=[ARCHIVE_ID]), None),
        ({"type": "read_only"}, hub(**{**ACCEPTED, "hosts": [MOVED]}, authorized=[ARCHIVE_ID]), {"type": "PORTAL_READ_ONLY"}),
    ],
    ids=["nothing-left", "type-left"],
)
def test_a_lost_root_authorization_whose_read_shows_a_planned_change_leaves_it_out_of_the_patch(fake_api, run_module, fake_clock, args, read, patch):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[ARCHIVE_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    fake.expect("POST", f"{HUB}/roots/{ARCHIVE_ID}", raises=LOST)
    fake.expect("GET", HUB, response=read)
    if patch:
        fake.expect("PATCH", HUB, body=patch)
    fake.expect("GET", HUB, response={**read, "type": patch["type"] if patch else read["type"]})

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "authorized_roots": ["/archive"]}
    result = run_module(portal_hub, {**task, **args})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert writes(fake) == [f"POST {HUB}/roots/{ARCHIVE_ID}", *([f"PATCH {HUB}"] if patch else [])]
    assert fake_clock.sleeps == []


def test_a_lost_accept_whose_read_shows_the_type_set_sends_no_patch_and_is_waited_for(fake_api, run_module, fake_clock):
    """A read that shows every write the task planned, as when another client made the change not sent, is waited on as
    after any write."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    fake.expect("GET", HUB, response=hub(state="ACCEPTED", status="DISCONNECTED", hosts=[SPOKE_HOST], type_="PORTAL_READ_ONLY", authorized=[DATA_ID]))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY", authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert writes(fake) == [f"POST {HUB}/accept"]
    assert fake_clock.sleeps == []


# A lost root authorization in a task that pauses or suspends carries on when the read leaves nothing to refuse: the
# portal reads ACTIVE, so the PATCH is sent, or already has the type, so none is.
@pytest.mark.parametrize(("kind", "settled"), [("paused", "ACTIVE"), ("suspended", "INACTIVE")])
@pytest.mark.parametrize("already", [False, True], ids=["active", "already-set-and-disconnected"])
def test_a_lost_root_authorization_in_a_pause_whose_read_leaves_nothing_to_refuse_carries_on(fake_api, run_module, fake_clock, kind, settled, already):
    wire = portal.wire_type(kind)
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(authorized=[], pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}", raises=LOST)
    fake.expect("GET", HUB, response=accepted(type_=wire, status="DISCONNECTED") if already else accepted())
    if not already:
        fake.expect("PATCH", HUB, body={"type": wire})
    fake.expect("GET", HUB, response=accepted(type_=wire, status=settled))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert not result.get("failed"), result.get("msg")
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert writes(fake) == [f"POST {HUB}/roots/{DATA_ID}", *([] if already else [f"PATCH {HUB}"])]
    assert fake_clock.sleeps == []


# After a carry-on, the writes the read-back names as not sent follow the PATCH's diff: one the run left out is not named.
@pytest.mark.parametrize(("args", "patch"), [({}, None), ({"type": "read_only"}, "set type")], ids=["nothing-left", "type-left"])
def test_a_second_lost_root_authorization_names_only_what_is_left_of_the_patch(fake_api, run_module, fake_clock, args, patch):
    moved_read = hub(**{**ACCEPTED, "hosts": [MOVED]}, pending=[DATA_ID], authorized=[ARCHIVE_ID])
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[ARCHIVE_ID, DATA_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{ARCHIVE_ID}", raises=LOST)
    fake.expect("GET", HUB, response=moved_read)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}", raises=LOST)
    for _read in range(2):
        fake.expect("GET", HUB, response=moved_read)
    if not patch:
        fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "hosts": [MOVED]}, authorized=[ARCHIVE_ID, DATA_ID]))

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "authorized_roots": ["/archive", "/data"]}
    result = run_module(portal_hub, {**task, **args})

    assert writes(fake) == [f"POST {HUB}/roots/{ARCHIVE_ID}", f"POST {HUB}/roots/{DATA_ID}"]
    if patch:
        assert (result["failed"], result["maybe_applied"]) == (True, True)
        assert result["msg"].endswith(f"did not converge on roots, type; not sent after the lost write: {patch}; run the task again")
    else:
        assert not result.get("failed"), result.get("msg")
        assert "maybe_applied" not in result
        # With nothing left to send after the second lost write there is no read to decide on carrying on, so the wait
        # reads the portal three times.
        assert fake_clock.sleeps == [5.0, 5.0]


@pytest.mark.parametrize("kind", ["paused", "suspended"])
def test_a_lost_root_authorization_whose_read_shows_the_portal_disconnected_sends_no_pause_after_it(fake_api, run_module, fake_clock, kind):
    """The module refuses a pause or a suspension of an accepted portal that reads DISCONNECTED before sending it, so a
    read after a lost write that shows the portal so stops that PATCH too."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(authorized=[], pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}", raises=LOST)
    for _read in range(2):
        fake.expect("GET", HUB, response=accepted(status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("did not converge on type; not sent after the lost write: set type; run the task again")
    assert writes(fake) == [f"POST {HUB}/roots/{DATA_ID}"]
    assert fake_clock.sleeps == []


@pytest.mark.parametrize(
    ("read", "drift"),
    [
        (hub(**ACCEPTED, pending=[DATA_ID]), "roots, type"),
        (hub(**{**ACCEPTED, "hosts": [{"address": "10.0.1.99", "port": 3713}]}, authorized=[DATA_ID]), "spoke_hosts, type"),
    ],
    ids=["without-the-root", "other-spoke-hosts"],
)
def test_a_lost_accept_whose_read_shows_another_client_s_accept_names_the_type_patch_not_sent(fake_api, run_module, fake_clock, read, drift):
    """An ACCEPTED read without the roots or the spoke_hosts this accept sent shows another client's accept, not this one."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    for _read in range(2):
        fake.expect("GET", HUB, response=read)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith(f"did not converge on {drift}; not sent after the lost write: set type; run the task again")
    assert writes(fake) == [f"POST {HUB}/accept"]
    assert fake_clock.sleeps == []


def test_a_lost_accept_whose_read_shows_the_type_another_client_set_is_waited_for(fake_api, run_module, fake_clock):
    """A portal another client set draining takes no PATCH, so the run sends none; the read shows every write the task
    planned, the unsent PATCH's type too, so the wait goes on as after any write."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    for _read in range(2):
        fake.expect("GET", HUB, response=hub(state="QUIESCING", hosts=[SPOKE_HOST], authorized=[DATA_ID]))
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY", authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is True
    assert result["notes"] == ["write reconciled after a lost connection"]
    assert writes(fake) == [f"POST {HUB}/accept"]
    assert fake_clock.sleeps == [5.0]


def test_a_lost_accept_whose_read_shows_the_unsent_type_names_no_unsent_write_when_the_wait_times_out(fake_api, run_module, fake_clock):
    """Once a read shows what the unsent PATCH would have set, nothing is left unsent, so the wait's failure names none."""
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", raises=LOST)
    for _attempt in range(4):
        fake.expect("GET", HUB, response=hub(state="QUIESCING", hosts=[SPOKE_HOST], authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only", "wait_timeout": 10})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("after 10s; waited for ACCEPTED and ACTIVE as read_only")


# The timeout names what the last read did not show, beside the state and status it waited for (#506).
def test_a_wait_past_the_timeout_for_a_root_names_the_root(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}")
    for _attempt in range(3):
        fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "wait_timeout": 10})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status ACTIVE, type read_write) after 10s; waited for hub root "
        "/data authorized, and for ACCEPTED and ACTIVE, or INACTIVE once suspended"
    )


def test_a_wait_past_the_timeout_for_spoke_hosts_and_a_type_names_both(fake_api, run_module, fake_clock):
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"spoke_hosts": [moved], "type": "PORTAL_READ_ONLY"})
    for _attempt in range(3):
        fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "QUIESCING"}))

    result = run_module(
        portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "type": "read_only", "wait_timeout": 10}
    )

    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is QUIESCING (status ACTIVE, type read_write) after 10s; waited for spoke_hosts "
        "10.0.1.30:3713, and for ACCEPTED and ACTIVE as read_only"
    )


def test_absent_deletes_and_waits_until_gone(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, type_="PORTAL_READ_ONLY"))
    fake.expect("DELETE", HUB, status=202, response=hub(**{**ACCEPTED, "state": "DELETING"}))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "DELETING"}))
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert result["portal"] == {}
    assert fake_clock.sleeps == [5.0]


def test_absent_on_a_hub_already_deleting_waits_without_another_delete(fake_api, run_module):
    """Deleting the spoke portal removes the hub portal too; the hub then only has to be waited out."""
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "DELETING"}))
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == []


def test_absent_on_missing_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is False, result.get("msg")


def test_absent_in_check_mode_sends_no_write(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == []


STALE = (
    f"the hub portal for spoke {SPOKE_UUID} is DISCONNECTED, so a delete without force never finishes, and a forced one discards "
    "spoke writes the hub has not received (G-PORTAL-STALE); set allow_data_loss=true to force the delete"
)


def test_absent_on_a_disconnected_hub_fails_without_allow_data_loss(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DISCONNECTED"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["failed"] is True
    assert result["msg"] == STALE
    assert writes(fake) == []


def test_absent_on_a_disconnected_hub_forces_with_allow_data_loss(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DISCONNECTED"}))
    fake.expect("DELETE", f"{HUB}?force=true", status=202)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "allow_data_loss": True})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"DELETE {HUB}?force=true"]


NULL_TYPE = f"the hub portal for spoke {SPOKE_UUID} reads its type as null, so the collection cannot judge it"


@pytest.mark.parametrize("wait", [True, False])
def test_absent_on_a_disconnected_hub_whose_type_reads_null_fails_naming_the_portal(fake_api, run_module, wait):
    """A delete without force reads the type of a DISCONNECTED portal before the module describes it (#653)."""
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DISCONNECTED"}, type_=None))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "wait": wait})

    assert result["failed"] is True
    assert result["msg"] == NULL_TYPE
    assert writes(fake) == []


def test_absent_on_a_deleting_disconnected_hub_waits_then_refuses_without_allow_data_loss(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "DELETING", "status": "DISCONNECTED"}))
    for _attempt in range(2):
        fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "DELETING", "status": "DISCONNECTED"}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"] == STALE
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0, 5.0]


def test_absent_on_a_deleting_disconnected_hub_that_goes_is_unchanged(fake_api, run_module):
    """After the spoke's delete, the hub portal may read DISCONNECTED for the few seconds it is DELETING."""
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "DELETING", "status": "DISCONNECTED"}))
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"] == {}
    assert writes(fake) == []


def test_absent_on_a_stuck_delete_of_a_disconnected_hub_forces_it(fake_api, run_module):
    """A delete without force of a DISCONNECTED hub portal is accepted and then stays DELETING."""
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "DELETING", "status": "DISCONNECTED"}))
    fake.expect("DELETE", f"{HUB}?force=true", status=202)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "allow_data_loss": True})

    assert result["changed"] is True, result.get("msg")


# Qumulo Core 7.10.0.3 has no DISCONNECTED status: its hub reads a spoke it cannot reach DEGRADED, as it reads a
# reachable spoke in trouble, and for a few seconds after a forced delete of a reachable spoke portal (issue #456).
def degraded_stale(read):
    """The refusal of a DEGRADED hub portal on Qumulo Core 7.10.0.3; read says how the portal was last read."""
    return (
        f"the hub portal for spoke {SPOKE_UUID} {read}, and the hub runs Qumulo Core 7.10.0.3, below 7.10.3, where the "
        "collection takes DEGRADED as a spoke the hub cannot reach (Qumulo Core 7.10.0.3 has no DISCONNECTED status and reads "
        "a lost spoke and a reachable spoke in trouble alike as DEGRADED), so whether the spoke is lost is not known; if it "
        "is, a delete without force never finishes, and a forced one discards spoke writes the hub has not received "
        "(G-PORTAL-STALE); set allow_data_loss=true to force the delete"
    )


def degraded(state="ACCEPTED"):
    return hub(**{**ACCEPTED, "state": state, "status": "DEGRADED"})


@pytest.mark.parametrize("state", ["ACCEPTED", "DELETING"])
def test_on_7_10_0_3_absent_on_a_degraded_hub_forces_with_allow_data_loss(fake_api, run_module, state):
    """A DELETING one is what a delete without force of a lost spoke's portal leaves."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded(state))
    fake.expect("DELETE", f"{HUB}?force=true", status=202)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "allow_data_loss": True})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"DELETE {HUB}?force=true"]


@pytest.mark.parametrize("state", ["ACCEPTED", "DELETING"])
def test_on_7_10_0_3_absent_on_a_degraded_hub_waits_then_refuses_without_allow_data_loss(fake_api, run_module, fake_clock, state):
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded(state))
    for _attempt in range(2):
        fake.expect("GET", HUB, response=degraded(state))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"] == degraded_stale("is still DEGRADED after 10s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0, 5.0]


def test_on_7_10_0_3_an_accepted_degraded_hub_is_waited_for_the_grace_at_most(fake_api, run_module, fake_clock):
    """The few seconds after a forced delete of a reachable spoke portal end well within the grace; a lost spoke's record stays."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=degraded())

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["failed"] is True
    assert result["msg"] == degraded_stale(f"is still DEGRADED after {GRACE}s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * POLLS


def test_on_7_10_0_3_the_wait_on_a_degraded_hub_ends_at_the_grace_itself(fake_api, run_module, fake_clock, monkeypatch):
    """The last pause is cut to the grace, so the refusal comes at the grace and not at the next poll after it."""
    monkeypatch.setattr(portal, "UNREACHABLE_GRACE", 12)
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())
    for _attempt in range(3):
        fake.expect("GET", HUB, response=degraded())

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["msg"] == degraded_stale("is still DEGRADED after 12s")
    assert fake_clock.sleeps == [5.0, 5.0, 2.0]


def test_on_7_10_0_3_a_deleting_degraded_hub_is_waited_for_the_whole_wait_timeout(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())
    fake.expect("GET", HUB, response=degraded("DELETING"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=degraded("DELETING"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "wait_timeout": GRACE + 10})

    assert result["failed"] is True
    assert result["msg"] == degraded_stale(f"is still DEGRADED after {GRACE + 10}s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 2)


@pytest.mark.parametrize("args", [{"wait": False}, {}], ids=["no-wait", "check"])
def test_on_7_10_0_3_absent_on_a_degraded_hub_refuses_at_once_when_it_does_not_wait(fake_api, run_module, fake_clock, args):
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", **args}, check_mode=not args)

    assert result["failed"] is True
    assert result["msg"] == degraded_stale("is DEGRADED")
    assert writes(fake) == []
    assert fake_clock.sleeps == []


def test_on_7_10_0_3_a_degraded_hub_that_goes_after_its_spoke_delete_is_unchanged(fake_api, run_module):
    """After a forced delete of a reachable spoke portal, the hub portal reads ACCEPTED and DEGRADED for a few seconds."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"] == {}
    assert writes(fake) == []


def test_on_7_10_0_3_a_degraded_hub_that_goes_deleting_and_then_goes_is_unchanged(fake_api, run_module):
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())
    fake.expect("GET", HUB, response=degraded("DELETING"))
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_on_7_10_0_3_a_degraded_hub_that_reads_active_again_is_deleted_without_force(fake_api, run_module):
    """A spoke whose trouble passes is one the hub reaches: its delete needs no force and no allow_data_loss."""
    fake = fake_api(version="7.10.0.3")
    expect_listed(fake, degraded())
    fake.expect("GET", HUB, response=hub(**ACCEPTED))
    fake.expect("DELETE", HUB, status=202, response=hub(**{**ACCEPTED, "state": "DELETING"}))
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"DELETE {HUB}"]


def test_on_7_10_3_a_degraded_hub_is_deleted_without_force(fake_api, run_module):
    """From 7.10.3 on, DISCONNECTED says the hub cannot reach the spoke, and DEGRADED does not."""
    fake = fake_api(version="7.10.3")
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DEGRADED"}))
    fake.expect("DELETE", HUB, status=202, response=hub(**{**ACCEPTED, "state": "DELETING", "status": "DEGRADED"}))
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"DELETE {HUB}"]


# Paused and suspended are types the task sets, from Qumulo Core 7.11.0 on (specs/005-portal-pairing, Paused and
# suspended portals), so these portals are read from a 7.11.0 hub. Each settles at its own status: a paused portal ACTIVE
# once each side stops reading it INACTIVE or DISCONNECTED, a suspended one INACTIVE for good (research R13).
# (option, wire type, settled status, the state of the change under way)
PAUSE_TYPES = [
    pytest.param("paused", "PORTAL_PAUSED", "ACTIVE", "PAUSING", id="paused"),
    pytest.param("suspended", "PORTAL_SUSPENDED", "INACTIVE", "SUSPENDING", id="suspended"),
]


def accepted(**fields):
    return hub(**{**ACCEPTED, "authorized": [DATA_ID], **fields})


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_named_paused_or_suspended_type_is_set_and_waited_through_to_its_settled_status(fake_api, run_module, fake_clock, kind, wire, status, transition):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire}, response=accepted(type_="PORTAL_READ_ONLY", state=transition))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", state=transition, status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_=wire, status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_=wire, status=status))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert (result["portal"]["state"], result["portal"]["type"], result["portal"]["status"]) == ("ACCEPTED", kind, status)
    assert (result["diff"]["before"]["type"], result["diff"]["after"]["type"]) == ("read_write", kind)
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0, 5.0]


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_named_paused_or_suspended_type_in_check_mode_reports_the_change_and_writes_nothing(fake_api, run_module, fake_clock, kind, wire, status, transition):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind}, check_mode=True, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert (result["diff"]["before"]["type"], result["diff"]["after"]["type"]) == ("read_write", kind)
    assert writes(fake) == []
    assert fake_clock.sleeps == []


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_portal_already_paused_or_suspended_as_named_is_left_as_it_is(fake_api, run_module, fake_clock, kind, wire, status, transition):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_=wire, status=status))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []
    assert fake_clock.sleeps == []


@pytest.mark.parametrize("named", ["read_write", "read_only"])
@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_named_read_write_or_read_only_type_ends_a_pause_or_suspension(fake_api, run_module, fake_clock, kind, wire, status, transition, named):
    """Someone paused the portal by hand, and the task declares another type: the task's type wins, as for any drift."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_=wire, status=status))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": portal.wire_type(named)}, response=accepted(type_=portal.wire_type(named)))
    fake.expect("GET", HUB, response=accepted(type_=portal.wire_type(named)))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": named}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert (result["portal"]["type"], result["portal"]["status"]) == (named, "ACTIVE")
    assert (result["diff"]["before"]["type"], result["diff"]["after"]["type"]) == (kind, named)
    assert writes(fake) == [f"PATCH {HUB}"]


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_accept_then_sets_a_paused_or_suspended_type_in_the_same_run(fake_api, run_module, fake_clock, kind, wire, status, transition):
    """Neither type can be proposed, so a portal the task declares paused or suspended is accepted as the spoke proposed it first."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect(
        "POST", f"{HUB}/accept", body={"spoke_hosts": [SPOKE_HOST], "authorized_roots": [DATA_ID]}, response=hub(state="ACCEPTED", status="DISCONNECTED")
    )
    fake.expect("PATCH", HUB, body={"type": wire}, response=accepted(type_="PORTAL_READ_ONLY", state=transition))
    fake.expect("GET", HUB, response=accepted(type_=wire, status=status))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert result["changed"] is True, result.get("msg")
    assert (result["portal"]["state"], result["portal"]["type"], result["portal"]["status"]) == ("ACCEPTED", kind, status)
    assert writes(fake) == [f"POST {HUB}/accept", f"PATCH {HUB}"]


# A pause or a suspension sent just after the accept reads DISCONNECTED, or INACTIVE, until the fresh link is up: 14 to
# 20 seconds on a 7.11.0 container pair (R13), longer on a slower link. So after the task's own accept, the grace starts
# only once the portal has read ACTIVE.
def accept_then(fake, wire, transition):
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept", response=hub(state="ACCEPTED", status="DISCONNECTED"))
    fake.expect("PATCH", HUB, body={"type": wire}, response=accepted(type_="PORTAL_READ_ONLY", state=transition, status="DISCONNECTED"))


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_pause_or_suspension_sent_just_after_the_accept_is_waited_for_until_the_link_is_up(fake_api, run_module, fake_clock, kind, wire, status, transition):
    fake = fake_api(version="7.11.0")
    accept_then(fake, wire, transition)
    for read in ["DISCONNECTED"] * POLLS + ["INACTIVE", "DISCONNECTED", "ACTIVE", "DISCONNECTED"]:
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", state=transition, status=read))
    fake.expect("GET", HUB, response=accepted(type_=wire, status=status))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["type"]) == (True, kind)
    assert fake_clock.sleeps == [5.0] * (POLLS + 4)


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_pause_or_suspension_sent_after_the_accept_is_refused_the_grace_after_the_link_was_up(
    fake_api, run_module, fake_clock, kind, wire, status, transition
):
    change = {"paused": "pause", "suspended": "suspension"}[kind]
    fake = fake_api(version="7.11.0")
    accept_then(fake, wire, transition)
    for read in ["DISCONNECTED", "ACTIVE"] + ["DISCONNECTED"] * (POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", state=transition, status=read))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == pending_refusal(kind, change, f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * (POLLS + 2)


@pytest.mark.parametrize("check_mode", [False, True], ids=["run", "check"])
@pytest.mark.parametrize("version", ["7.10.3", "7.10.0.3"])
@pytest.mark.parametrize("kind", ["paused", "suspended"])
@pytest.mark.parametrize("listed", [True, False], ids=["accepted", "not-proposed"])
def test_a_named_paused_or_suspended_type_below_7_11_0_is_refused_before_any_write(fake_api, run_module, kind, version, check_mode, listed):
    """Qumulo Core 7.10.3 answers either type "not enabled" (research R13), and 7.10.0.3 has neither."""
    fake = fake_api(version=version)
    if listed:
        expect_listed(fake, accepted())
        expect_root_path(fake)
    else:
        expect_listed(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind}, check_mode=check_mode)

    assert result["failed"] is True
    assert result["msg"] == f"type {kind} requires Qumulo Core 7.11.0 or later; hub01.example.com runs {version}"
    assert result.get("changed") is False
    assert writes(fake) == []


@pytest.mark.parametrize("named", [False, True], ids=["unnamed", "named"])
@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_pause_or_suspension_under_way_is_waited_through_without_a_write(fake_api, run_module, fake_clock, kind, wire, status, transition, named):
    """The portal reads read_only until it settles, so a task naming the type it is moving to has nothing to send."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state=transition))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", state=transition))
    fake.expect("GET", HUB, response=accepted(type_=wire, status=status))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, **({"type": kind} if named else {})})

    assert result["changed"] is False, result.get("msg")
    assert (result["portal"]["state"], result["portal"]["type"], result["portal"]["status"]) == ("ACCEPTED", kind, status)
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0]


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_named_type_waits_for_a_pause_or_suspension_under_way_to_settle_then_sets_it(fake_api, run_module, fake_clock, kind, wire, status, transition):
    """No pair tried a PATCH during the transition (research R13), so the module sends it once the portal is ACCEPTED. It
    waits before it reads the portal's roots."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state=transition))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", state=transition))
    fake.expect("GET", HUB, response=accepted(type_=wire, status=status))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_WRITE"}, response=accepted())
    fake.expect("GET", HUB, response=accepted())

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_write"}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert (result["portal"]["type"], result["portal"]["status"]) == ("read_write", "ACTIVE")
    assert result["diff"]["before"]["type"] == kind
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0, 5.0]


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_named_type_on_a_pause_or_suspension_under_way_without_wait_is_refused(fake_api, run_module, kind, wire, status, transition):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state=transition))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_write", "wait": False})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is {transition}, on its way to {kind}, and its type can change to read_write only "
        "once it is ACCEPTED; run with wait=true, or again once it is ACCEPTED"
    )
    assert result.get("changed") is False
    assert writes(fake) == []


@pytest.mark.parametrize(("kind", "wire", "status", "transition"), PAUSE_TYPES)
def test_a_named_type_on_a_pause_or_suspension_under_way_in_check_mode_reports_the_change_without_waiting(
    fake_api, run_module, fake_clock, kind, wire, status, transition
):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state=transition))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_write"}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert result["portal"]["type"] == "read_write"
    assert writes(fake) == []
    assert fake_clock.sleeps == []


@pytest.mark.parametrize(("wire", "status"), [("PORTAL_PAUSED", "ACTIVE"), ("PORTAL_SUSPENDED", "INACTIVE")], ids=["paused", "suspended"])
def test_a_task_naming_no_type_authorizes_a_root_on_a_paused_or_suspended_portal_and_keeps_its_type(fake_api, run_module, fake_clock, wire, status):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_=wire, status=status, pending=[ARCHIVE_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{ARCHIVE_ID}")
    fake.expect("GET", HUB, response=accepted(type_=wire, status=status, authorized=[DATA_ID, ARCHIVE_ID]))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "authorized_roots": ["/data", "/archive"]})

    assert result["changed"] is True, result.get("msg")
    assert (result["portal"]["type"], result["portal"]["status"]) == (wire.removeprefix("PORTAL_").lower(), status)
    assert writes(fake) == [f"POST {HUB}/roots/{ARCHIVE_ID}"]
    assert fake_clock.sleeps == []


def test_an_unchanged_suspended_portal_reading_inactive_is_settled(fake_api, run_module, fake_clock):
    """A suspended portal reads INACTIVE for good."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_SUSPENDED", status="INACTIVE"))
    expect_root_path(fake)

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["changed"] is False, result.get("msg")
    assert fake_clock.sleeps == []


@pytest.mark.parametrize("status", ["INACTIVE", "DISCONNECTED"])
def test_an_unchanged_paused_portal_is_waited_for_until_it_reads_active(fake_api, run_module, fake_clock, status):
    """Each side reads a paused portal INACTIVE or DISCONNECTED for a few seconds as the pause settles (research R13)."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status=status))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status=status))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert result["changed"] is False, result.get("msg")
    assert result["portal"]["status"] == "ACTIVE"
    assert fake_clock.sleeps == [5.0]


def test_a_named_suspended_type_that_never_reads_inactive_fails_naming_it(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_SUSPENDED"}, response=accepted(type_="PORTAL_READ_ONLY", state="SUSPENDING"))
    for _attempt in range(3):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_SUSPENDED", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "suspended", "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type suspended) after 10s; waited for ACCEPTED and INACTIVE as suspended"
    )


@pytest.mark.parametrize(("wire", "status"), [("PORTAL_PAUSED", "ACTIVE"), ("PORTAL_SUSPENDED", "INACTIVE")], ids=["paused", "suspended"])
def test_a_paused_or_suspended_portal_is_deleted_without_force_or_allow_data_loss(fake_api, run_module, wire, status):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_=wire, status=status))
    expect_root_path(fake)
    fake.expect("DELETE", HUB, status=202)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"DELETE {HUB}"]


# The wait after a write against a hub portal another writer changed (#482)


def test_the_wait_ignores_a_root_the_spoke_proposed_after_the_read(fake_api, run_module, fake_clock):
    """The spoke proposes /archive between the authorization and the read-back; the task names only /data."""
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}")
    fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[ARCHIVE_ID], authorized=[DATA_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert fake_clock.sleeps == []


def test_the_wait_ignores_another_writers_change_to_spoke_hosts_the_task_leaves_unset(fake_api, run_module, fake_clock):
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}")
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "hosts": [moved]}, authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "authorized_roots": ["/data"]})

    assert not result.get("failed"), result.get("msg")
    assert result["portal"]["spoke_hosts"] == [moved]
    assert fake_clock.sleeps == []


def test_an_unchanged_hub_s_wait_ignores_a_root_the_spoke_proposed_meanwhile(fake_api, run_module, fake_clock):
    """A re-run during a drain waits for it; the spoke proposes /archive during the wait."""
    fake = fake_api()
    expect_listed(fake, hub(**{**ACCEPTED, "state": "QUIESCING"}, type_="PORTAL_READ_ONLY", authorized=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=hub(**ACCEPTED, type_="PORTAL_READ_ONLY", pending=[ARCHIVE_ID], authorized=[DATA_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []
    assert fake_clock.sleeps == []


# Once a pause settles, each side reads the portal DISCONNECTED for a few seconds (specs/005-portal-pairing, research
# R13); the pause drained the spoke, so the delete waits that out.
HELD = [("PORTAL_PAUSED", "paused", "pause"), ("PORTAL_SUSPENDED", "suspended", "suspension")]


@pytest.mark.parametrize(("wire", "kind", "change"), HELD)
def test_absent_on_a_paused_or_suspended_hub_that_reads_disconnected_waits_it_out(fake_api, run_module, fake_clock, wire, kind, change):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DISCONNECTED"}, type_=wire))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "status": "INACTIVE"}, type_=wire))
    fake.expect("DELETE", HUB, status=202)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"DELETE {HUB}"]
    assert fake_clock.sleeps == [5.0]


@pytest.mark.parametrize(("wire", "kind", "change"), HELD)
def test_absent_on_a_paused_or_suspended_hub_still_disconnected_after_the_grace_refuses_without_saying_writes_are_lost(
    fake_api, run_module, fake_clock, wire, kind, change
):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, hub(**{**ACCEPTED, "status": "DISCONNECTED"}, type_=wire))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "status": "DISCONNECTED"}, type_=wire))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent"})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is {kind} and still DISCONNECTED after {GRACE}s, so the spoke may be lost; the {change} "
        "drained the spoke into the hub, so a forced delete loses no spoke writes; set allow_data_loss=true to force the delete"
    )
    # The wait before a delete, or before any write, never returns drained, though its last read is settled.
    assert "drained" not in result
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * POLLS


# Before a write, and before a delete, the grace counts answered reads: a poll the hub does not answer ends it, and it
# starts again at the next answered read that is still unreachable, so the refusal comes a whole grace after that read;
# a hub that answers no poll until wait_timeout fails as not answering, not on the read before (#617).
FETCH_GRACES = [
    pytest.param(hub(**{**ACCEPTED, "status": "DISCONNECTED"}, type_="PORTAL_PAUSED"), {"state": "absent"}, "is paused and still", id="delete"),
    pytest.param(hub(**{**ACCEPTED, "status": "DISCONNECTED"}, authorized=[DATA_ID]), {**ARGS, "type": "paused"}, "is still", id="pause"),
    pytest.param(
        hub(**{**ACCEPTED, "state": "PAUSING", "status": "DISCONNECTED"}, authorized=[DATA_ID]),
        {**ARGS, "type": "paused"},
        "is PAUSING and still",
        id="pending",
    ),
]


@pytest.mark.parametrize(("record", "args", "read"), FETCH_GRACES)
def test_the_grace_before_a_write_or_a_delete_is_refused_a_whole_grace_after_the_hub_answers_again(fake_api, run_module, fake_clock, record, args, read):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, record)
    fake.expect("GET", HUB, response=record)
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, raises=LOST)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=record)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, **args})

    assert (result["failed"], result.get("changed", False)) == (True, False)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} {read} DISCONNECTED after {GRACE}s, ")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (2 * POLLS + 2)


@pytest.mark.parametrize(("record", "args", "read"), FETCH_GRACES)
def test_the_grace_before_a_write_or_a_delete_whose_hub_stops_answering_fails_as_not_answering(fake_api, run_module, fake_clock, record, args, read):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, record)
    for _attempt in range(4):
        fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, **args, "wait_timeout": 20})

    assert (result["failed"], result.get("changed", False)) == (True, False)
    # The parentheses quote the last failure the wait polled past, as every wait that read nothing says.
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is not answering (")
    assert result["msg"].endswith("Connection reset by peer) after 20s")
    assert writes(fake) == []


# A delete's wait that runs to wait_timeout names the whole wait, though the grace restarted at each answer (#617).
@pytest.mark.parametrize(
    ("version", "record", "read"),
    [
        ("7.11.0", hub(**{**ACCEPTED, "status": "DISCONNECTED"}, type_="PORTAL_PAUSED"), "is paused and still DISCONNECTED after 120s, "),
        ("7.11.0", hub(**{**ACCEPTED, "state": "DELETING", "status": "DISCONNECTED"}, type_="PORTAL_PAUSED"), "is paused and still DISCONNECTED after 120s, "),
        ("7.10.0.3", degraded("DELETING"), "is still DEGRADED after 120s, "),  # the hub's version, below 7.10.3
    ],
    ids=["paused", "paused-deleting", "degraded-deleting"],
)
def test_a_delete_s_wait_whose_hub_answers_every_other_poll_names_the_whole_wait_at_wait_timeout(fake_api, run_module, fake_clock, version, record, read):
    fake = fake_api(version=version)
    expect_listed(fake, record)
    for _attempt in range(12):
        fake.expect("GET", HUB, raises=LOST)
        fake.expect("GET", HUB, response=record)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "wait_timeout": 120})

    assert (result["failed"], result.get("changed", False)) == (True, False)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} {read}")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * 24


# A wait_timeout that runs out within the grace before a write ends the wait with a timeout, as the waits after it do: a
# healthy pair's few seconds of DISCONNECTED can outlast a short wait_timeout, so it is no sign the hub cannot reach the
# spoke (#617). (record, the read the timeout names, the wait's goal)
SHORT_WAITS = [
    pytest.param(
        accepted(status="DISCONNECTED"), "ACCEPTED (status DISCONNECTED, type read_write)", "a status other than DISCONNECTED before a pause", id="pause"
    ),
    pytest.param(
        accepted(state="PAUSING", status="DISCONNECTED"),
        "PAUSING (status DISCONNECTED, type read_write)",
        "the pause under way to read ACTIVE or end",
        id="pending",
    ),
]


@pytest.mark.parametrize("timeout", [20, GRACE], ids=["shorter", "equal"])
@pytest.mark.parametrize(("record", "read", "goal"), SHORT_WAITS)
def test_a_wait_timeout_within_the_grace_before_a_write_ends_with_a_timeout(fake_api, run_module, fake_clock, record, read, goal, timeout):
    """One equal to the grace too: wait_timeout counts from the start of the task, and the grace from a later read."""
    polls = int(timeout // POLL_INTERVAL)
    fake = fake_api(version="7.11.0")
    expect_listed(fake, record)
    for _attempt in range(polls):
        fake.expect("GET", HUB, response=record)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "paused", "wait_timeout": timeout})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is {read} after {timeout}s; waited for {goal}; wait_timeout ran out within the {GRACE}s grace "
        "the module gives a spoke the hub cannot reach"
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * polls


def test_a_wait_timeout_before_a_write_with_no_grace_running_ends_with_a_plain_timeout(fake_api, run_module, fake_clock):
    """A poll that read nothing ended the grace, and the INACTIVE reads since start none, so the timeout names no grace."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="SUSPENDING", status="DISCONNECTED"))
    fake.expect("GET", HUB, raises=LOST)
    for _attempt in range(5):
        fake.expect("GET", HUB, response=accepted(state="SUSPENDING", status="INACTIVE"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "suspended", "wait_timeout": 30})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is SUSPENDING (status INACTIVE, type read_write) after 30s; "
        "waited for the suspension under way to read ACTIVE or end"
    )
    assert fake_clock.sleeps == [5.0] * 6


@pytest.mark.parametrize(("record", "read", "goal"), SHORT_WAITS)
def test_a_wait_timeout_past_the_grace_before_a_write_ends_with_the_refusal(fake_api, run_module, fake_clock, record, read, goal):
    """wait_timeout counts from the start of the task and the grace from the first DISCONNECTED read, so on a real
    cluster only a wait_timeout longer than the grace lets the grace run out first."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, record)
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=record)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "paused", "wait_timeout": GRACE + 10})

    assert (result["failed"], result["changed"]) == (True, False)
    assert f"still DISCONNECTED after {GRACE}s, so the hub cannot reach the spoke: " in result["msg"]
    assert fake_clock.sleeps == [5.0] * POLLS


# With the link down, a pause or a suspension sent to an accepted portal reaches no spoke: on a 7.11.0 pair whose spoke
# could not reach the hub, the hub read PAUSING, or SUSPENDING, and DISCONNECTED for 4 minutes, and the change went on
# only once the link was back (specs/005-portal-pairing, research R13). So the module refuses it, after the grace that
# each side's few seconds of DISCONNECTED after a change of type settles need. (option, wire type, the change)
UNREACHABLE_CHANGES = [
    pytest.param("paused", "PORTAL_PAUSED", "pause", id="paused"),
    pytest.param("suspended", "PORTAL_SUSPENDED", "suspension", id="suspended"),
]
MOVING = {"paused": "PAUSING", "suspended": "SUSPENDING"}


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_pausing_or_suspending_a_portal_still_disconnected_after_the_grace_is_refused_before_the_patch(fake_api, run_module, fake_clock, kind, wire, change):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})
    moving = MOVING[kind]

    assert result["failed"] is True
    assert result["changed"] is False
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is still DISCONNECTED after {GRACE}s, so the hub cannot reach the spoke: the hub "
        f"takes a {change} then, but the portal stays {moving} and drains nothing until the spoke is back; restore the link and "
        "run again once both sides read the portal ACTIVE; if the spoke is gone for good, delete the portal instead (state=absent "
        "with allow_data_loss=true, or the edge_rebuild role)"
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * POLLS


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_pausing_or_suspending_a_portal_that_reads_disconnected_only_briefly_goes_ahead(fake_api, run_module, fake_clock, kind, wire, change):
    """As after a change of type, each side reads the portal DISCONNECTED for a few seconds."""
    settled = "INACTIVE" if kind == "suspended" else "ACTIVE"
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire})
    fake.expect("GET", HUB, response=accepted(type_=wire, status=settled))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0]


@pytest.mark.parametrize("options", [{"wait": False}, {}], ids=["wait-false", "check-mode"])
@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_pausing_or_suspending_a_disconnected_portal_without_a_wait_is_refused_at_once(fake_api, run_module, fake_clock, kind, wire, change, options):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind, **options}, check_mode=not options)
    moving = MOVING[kind]

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is DISCONNECTED, so the hub cannot reach the spoke: the hub takes a {change} "
        f"then, but the portal stays {moving} and drains nothing until the spoke is back; restore the link and run again "
        "once both sides read the portal ACTIVE; if the spoke is gone for good, delete the portal instead (state=absent with "
        "allow_data_loss=true, or the edge_rebuild role)"
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == []


def test_pausing_a_disconnected_portal_whose_type_reads_null_fails_naming_the_portal(fake_api, run_module, fake_clock):
    """The refusal of a pause the hub cannot reach the spoke for compares the portal's type first (#653)."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED", type_=None))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "paused"})

    assert result["failed"] is True
    assert result["msg"] == NULL_TYPE
    assert writes(fake) == []
    assert fake_clock.sleeps == []


def pending_task(kind, named):
    """The task's options: the type it is moving to, read_write, or no type, as portal_pair's decommission names none."""
    if named is None:
        return {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID}
    return {**CONNECTION, **ARGS, "type": kind if named == "same" else named}


# A pause or a suspension the hub already took while it could not reach the spoke stays PAUSING or SUSPENDING and
# DISCONNECTED until the link is back (R13), so a task that would wait for it, whatever type it names or none, is refused
# after the same grace rather than at wait_timeout.
@pytest.mark.parametrize("named", ["same", "read_write", None], ids=["same-type", "read_write", "no-type"])
@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pause_or_suspension_pending_on_a_portal_still_disconnected_after_the_grace_is_refused(fake_api, run_module, fake_clock, kind, wire, change, named):
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task(kind, named))

    assert result["failed"] is True
    assert result["changed"] is False
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is {moving} and still DISCONNECTED after {GRACE}s, so the hub cannot reach the spoke: "
        f"the {change} it took is pending, drains nothing until the spoke is back, and completes once the link returns; restore "
        "the link and run again once the change has completed; if the spoke is gone for good, delete the portal instead (state=absent with "
        "allow_data_loss=true, or the edge_rebuild role)"
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * POLLS


@pytest.mark.parametrize("options", [{"wait": False}, {}], ids=["wait-false", "check-mode"])
@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pending_pause_or_suspension_on_a_disconnected_portal_is_refused_at_once_without_a_wait(
    fake_api, run_module, fake_clock, kind, wire, change, options
):
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind, **options}, check_mode=not options)

    assert result["failed"] is True
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is {moving} and DISCONNECTED, so the hub cannot reach")
    assert writes(fake) == []
    assert fake_clock.sleeps == []


@pytest.mark.parametrize("options", [{"wait": False}, {}], ids=["wait-false", "check-mode"])
@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_task_naming_no_type_reads_a_pending_pause_or_suspension_on_a_disconnected_portal_at_once_without_a_wait(
    fake_api, run_module, fake_clock, kind, wire, change, options
):
    """Nothing would wait for the change, so the record is returned as read."""
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))
    expect_root_path(fake)

    result = run_module(portal_hub, {**pending_task(kind, None), **options}, check_mode=not options)

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is False
    assert (result["portal"]["state"], result["portal"]["status"]) == (moving, "DISCONNECTED")
    assert writes(fake) == []
    assert fake_clock.sleeps == []


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pending_pause_or_suspension_that_reads_disconnected_only_briefly_is_waited_for(fake_api, run_module, fake_clock, kind, wire, change):
    """On a connected pair each side reads PAUSING or SUSPENDING and DISCONNECTED for a few seconds (R13)."""
    moving = MOVING[kind]
    settled = "INACTIVE" if kind == "suspended" else "ACTIVE"
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(state=moving, type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(type_=wire, status=settled))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert result.get("failed") is not True, result.get("msg")
    assert writes(fake) == []


# With the link cut, a 7.11.0 hub read a pending suspension INACTIVE once in 240 seconds of DISCONNECTED (R13), so the
# grace runs from a DISCONNECTED read until a read that is ACTIVE or no longer PAUSING or SUSPENDING, and every wait on
# the portal applies it: the grace before a write, the wait for a change of type under way, and the wait after the
# task's own write, during which the link may drop (#551).
def pending_refusal(kind, change, read):
    return (
        f"the hub portal for spoke {SPOKE_UUID} is {MOVING[kind]} and {read}, so the hub cannot reach the spoke: the {change} "
        "it took is pending, drains nothing until the spoke is back, and completes once the link returns; restore the link "
        "and run again once the change has completed; if the spoke is gone for good, delete the portal instead (state=absent "
        "with allow_data_loss=true, or the edge_rebuild role)"
    )


@pytest.mark.parametrize("named", ["same", None], ids=["same-type", "no-type"])
@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pending_pause_or_suspension_that_reads_inactive_between_disconnected_reads_is_refused_after_the_grace(
    fake_api, run_module, fake_clock, kind, wire, change, named
):
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))
    for status in ["INACTIVE", "DISCONNECTED", "DISCONNECTED"] * (POLLS // 3):
        fake.expect("GET", HUB, response=accepted(state=moving, status=status))

    result = run_module(portal_hub, pending_task(kind, named))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == pending_refusal(kind, change, f"still DISCONNECTED after {GRACE}s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * POLLS


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pending_pause_or_suspension_whose_grace_ends_on_an_inactive_read_is_refused_saying_so(fake_api, run_module, fake_clock, kind, wire, change):
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))
    for status in ["DISCONNECTED"] * (POLLS - 1) + ["INACTIVE"]:
        fake.expect("GET", HUB, response=accepted(state=moving, status=status))

    result = run_module(portal_hub, pending_task(kind, "same"))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == pending_refusal(kind, change, f"INACTIVE, and not ACTIVE since it read DISCONNECTED {GRACE}s ago")
    assert fake_clock.sleeps == [5.0] * POLLS


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pending_pause_or_suspension_whose_spoke_is_back_within_30_seconds_is_waited_for(fake_api, run_module, fake_clock, kind, wire, change):
    moving = MOVING[kind]
    settled = "INACTIVE" if kind == "suspended" else "ACTIVE"
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving, status="DISCONNECTED"))
    for status in ["INACTIVE", "DISCONNECTED", "ACTIVE"]:
        fake.expect("GET", HUB, response=accepted(state=moving, status=status))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(type_=wire, status=settled))

    result = run_module(portal_hub, pending_task(kind, "same"))

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["type"]) == (False, kind)
    assert fake_clock.sleeps == [5.0] * 3


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pause_or_suspension_this_task_sent_whose_link_drops_is_refused_the_grace_after_it_reads_disconnected(
    fake_api, run_module, fake_clock, kind, wire, change
):
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire}, response=accepted(state=moving))
    fake.expect("GET", HUB, response=accepted(state=moving, type_="PORTAL_READ_ONLY"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == pending_refusal(kind, change, f"still DISCONNECTED after {GRACE}s")
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_pause_or_suspension_this_task_sent_is_waited_for_while_no_disconnected_spell_lasts_the_grace(fake_api, run_module, fake_clock, kind, wire, change):
    """Two spells each one poll short of the grace, apart by an ACTIVE read: as a connected pair reads DISCONNECTED as the change starts and as
    it settles (R13), only longer."""
    moving = MOVING[kind]
    settled = "INACTIVE" if kind == "suspended" else "ACTIVE"
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire}, response=accepted(state=moving))
    for status in ["DISCONNECTED"] * POLLS + ["ACTIVE"] + (["DISCONNECTED", "INACTIVE"] * POLLS)[:POLLS]:
        fake.expect("GET", HUB, response=accepted(state=moving, status=status))
    fake.expect("GET", HUB, response=accepted(type_=wire, status=settled))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": kind})

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is True
    assert fake_clock.sleeps == [5.0] * (2 * POLLS + 1)


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_type_named_during_a_pause_or_suspension_whose_link_drops_is_refused_after_the_grace(fake_api, run_module, fake_clock, kind, wire, change):
    """The wait for the change under way to end, before the task's own PATCH."""
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task(kind, "read_write"))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == pending_refusal(kind, change, f"still DISCONNECTED after {GRACE}s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_a_task_naming_no_type_on_a_pause_or_suspension_whose_link_drops_is_refused_after_the_grace(fake_api, run_module, fake_clock, kind, wire, change):
    """The wait for an unchanged portal to settle, as portal_pair's decommission and edge_rebuild's drain make it."""
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving))
    expect_root_path(fake)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task(kind, None))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == pending_refusal(kind, change, f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * POLLS


# A task that names the other type waits for the change under way to end, then sends its own. The grace of the change
# under way ends with it, so the task's own change gets a grace of its own.
OTHER = {"paused": ("suspended", "PORTAL_SUSPENDED", "suspension"), "suspended": ("paused", "PORTAL_PAUSED", "pause")}


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_the_task_s_own_change_after_a_change_under_way_gets_the_full_grace(fake_api, run_module, fake_clock, kind, wire, change):
    moving = MOVING[kind]
    other, other_wire, other_change = OTHER[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving))
    for _attempt in range(2):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_=wire))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": other_wire})
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state=MOVING[other], status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task(kind, other))

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == pending_refusal(other, other_change, f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * (POLLS + 3)


@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_the_task_s_own_change_after_a_change_under_way_that_settles_is_waited_for(fake_api, run_module, fake_clock, kind, wire, change):
    """The change under way settles DISCONNECTED and then ACTIVE; the task's own change then reads DISCONNECTED for one poll
    short of the grace and settles."""
    moving = MOVING[kind]
    other, other_wire, _other_change = OTHER[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state=moving))
    for _attempt in range(2):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_=wire, status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_=wire))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": other_wire})
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(state=MOVING[other], status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_=other_wire, status="INACTIVE" if other == "suspended" else "ACTIVE"))

    result = run_module(portal_hub, pending_task(kind, other))

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is True
    assert fake_clock.sleeps == [5.0] * (POLLS + 4)


def test_the_wait_for_a_change_under_way_does_not_refuse_on_a_read_the_hub_has_not_answered_since(fake_api, run_module, fake_clock):
    """The hub stops answering after one DISCONNECTED read, as during a restart: an unanswered poll is no read."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING"))
    fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, raises=LOST)
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED"))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_WRITE"})
    fake.expect("GET", HUB, response=accepted())

    result = run_module(portal_hub, pending_task("paused", "read_write"))

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is True
    assert fake_clock.sleeps == [5.0] * (POLLS + 3)


# A hub that does not answer for a while, as when it restarts, which drops the link too: an unanswered poll ends the grace,
# and it starts again at the next answered DISCONNECTED read, so the refusal comes a whole grace after that read.
@pytest.mark.parametrize(("kind", "wire", "change"), UNREACHABLE_CHANGES)
def test_the_task_s_own_change_is_refused_a_whole_grace_after_the_hub_answers_again(fake_api, run_module, fake_clock, kind, wire, change):
    moving = MOVING[kind]
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire})
    fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, raises=LOST)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state=moving, status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task(kind, "same"))

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == pending_refusal(kind, change, f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * (2 * POLLS + 2)


def test_a_type_named_during_a_pause_is_refused_a_whole_grace_after_the_hub_answers_again(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING"))
    fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, raises=LOST)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task("paused", "read_write"))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == pending_refusal("paused", "pause", f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * (2 * POLLS + 3)


# A wait whose deadline comes before the grace runs out ends with its own timeout failure.
def test_the_task_s_own_pause_whose_deadline_comes_first_ends_with_the_wait_s_timeout(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_PAUSED"})
    for _attempt in range(5):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))

    result = run_module(portal_hub, {**pending_task("paused", "same"), "wait_timeout": 20})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is PAUSING (status DISCONNECTED, type read_write) after 20s; waited for ACCEPTED and ACTIVE as paused"
    )


def test_a_type_named_during_a_pause_whose_deadline_comes_first_ends_with_the_wait_s_timeout(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING"))
    for _attempt in range(4):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))

    result = run_module(portal_hub, {**pending_task("paused", "read_write"), "wait_timeout": 20})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == f"the hub portal for spoke {SPOKE_UUID} is still PAUSING after 20s; its type changes once it is ACCEPTED"


# Once a pause has finished, the portal reads ACCEPTED and paused, and INACTIVE or DISCONNECTED for a few seconds before
# ACTIVE; after the spoke is lost it reads INACTIVE and then DISCONNECTED for good (R13). So the wait refuses a pause that
# finished during the task after the same grace, from a DISCONNECTED read until an ACTIVE read or another state (#617).
def settled_pause_refusal(read):
    return (
        f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED, paused and {read}, so the hub cannot reach the spoke: the pause has "
        "drained the spoke into the hub, so a forced delete loses no spoke writes; restore the link and run again once both sides "
        "read the portal ACTIVE; if the spoke is gone for good, delete the portal instead (state=absent with allow_data_loss=true, "
        "or the edge_rebuild role)"
    )


def test_the_task_s_own_pause_whose_spoke_is_lost_once_it_finished_is_refused_after_the_grace(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_PAUSED"}, response=accepted(state="PAUSING"))
    fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, pending_task("paused", "same"))

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    # The wait after a write returns drained from its last read, as the wait for an unchanged portal does.
    assert (result["drained"], result["drained_type"]) == (True, "paused")
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


@pytest.mark.parametrize("lost", [False, True], ids=["answered", "lost"])
def test_the_task_s_own_pause_that_no_poll_reads_pausing_is_refused_after_the_grace_once_it_finished(fake_api, run_module, fake_clock, lost):
    """The task's PATCH to paused alone says the pause finished during the task: here no poll after it reads PAUSING."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_PAUSED"}, raises=LOST if lost else None)
    for _attempt in range(2):
        fake.expect("GET", HUB, raises=LOST)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, {**pending_task("paused", "same"), "wait_timeout": 120})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"].endswith(settled_pause_refusal(f"still DISCONNECTED after {GRACE}s"))
    assert result.get("maybe_applied") is (True if lost else None)
    if lost:
        assert "; reading back did not confirm it: " in result["msg"]
    assert sum(fake_clock.sleeps) == 70


# The grace for a finished pause is for a pause that finished during the task: one it sent, or one it read PAUSING, at
# its first read or in its wait, whatever type it names. A portal already paused at the task's first read gets none:
# a rerun of a baseline while the edge reboots waits for ACTIVE until wait_timeout, as before the grace (#617).
@pytest.mark.parametrize("named", [None, "paused"], ids=["no-type", "paused"])
def test_a_task_that_reads_a_pause_under_way_whose_spoke_is_lost_once_it_finished_is_refused_after_the_grace(fake_api, run_module, fake_clock, named):
    """As portal_pair's decommission waits for a pause under way, naming no type; the lost spoke reads INACTIVE before
    DISCONNECTED."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="INACTIVE"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID}
    result = run_module(portal_hub, {**task, "type": named} if named else task)

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


def test_a_pause_another_client_sent_that_the_wait_before_a_pause_reads_and_whose_spoke_is_lost_once_it_finished_is_refused(fake_api, run_module, fake_clock):
    """The wait before the task's own pause of a DISCONNECTED portal reads another client's pause under way, so the task
    sends nothing, and the pause finishes during the task."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "paused", "wait_timeout": 120})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


# The wait before the task's own pause or suspension of a DISCONNECTED portal can end on another client's change to
# another type, under way; the task then waits for that change to end, as it does for one its first read shows, before
# its own PATCH.
@pytest.mark.parametrize(
    ("named", "wire", "moving", "moved"),
    [
        ("suspended", "PORTAL_SUSPENDED", "PAUSING", accepted(type_="PORTAL_PAUSED")),
        ("paused", "PORTAL_PAUSED", "SUSPENDING", accepted(type_="PORTAL_SUSPENDED", status="INACTIVE")),
    ],
    ids=["suspend-during-a-pause", "pause-during-a-suspension"],
)
def test_the_wait_before_a_pause_that_reads_another_change_under_way_waits_for_it_to_end_before_the_patch(
    fake_api, run_module, fake_clock, named, wire, moving, moved
):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(state=moving, type_="PORTAL_READ_ONLY"))
    fake.expect("GET", HUB, response=moved)
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire})
    fake.expect("GET", HUB, response=accepted(type_=wire, status="INACTIVE" if named == "suspended" else "ACTIVE"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": named})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0, 5.0]


def test_the_wait_before_a_suspension_runs_again_when_the_pause_it_read_under_way_finishes_disconnected(fake_api, run_module, fake_clock):
    """Another client's pause under way ends the first wait before the suspension; the wait until it has moved ends on the
    finished pause, ACCEPTED and DISCONNECTED, so the wait before the suspension runs again, with a grace of its own."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "suspended"})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"].startswith(
        f"the hub portal for spoke {SPOKE_UUID} is still DISCONNECTED after {GRACE}s, so the hub cannot reach the spoke: the hub takes a suspension then"
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 2)


def test_the_wait_before_a_suspension_that_reads_another_client_s_pause_pending_unreachable_refuses_it_after_the_grace(fake_api, run_module, fake_clock):
    """The pause under way reads DISCONNECTED, so it is pending until the spoke is back, and the task sends nothing."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "suspended"})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"].startswith(
        f"the hub portal for spoke {SPOKE_UUID} is PAUSING and still DISCONNECTED after {GRACE}s, so the hub cannot reach the spoke: the pause it took "
    )
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


def test_a_pause_another_client_sent_that_the_wait_reads_and_whose_spoke_is_lost_once_it_finished_is_refused(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="INACTIVE"))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


# A failed wait whose last read showed the portal ACCEPTED and paused or suspended returns drained: true, since the
# pause or the suspension drained the spoke into the hub before it settled; portal_pair's decommission reads it (#646).
def test_the_refusal_of_a_finished_pause_whose_spoke_is_lost_returns_drained(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert (result["drained"], result["drained_type"]) == (True, "paused")


@pytest.mark.parametrize(("wire", "kind"), [("PORTAL_PAUSED", "paused"), ("PORTAL_SUSPENDED", "suspended")])
def test_a_wait_that_times_out_on_a_settled_pause_or_suspension_returns_drained(fake_api, run_module, fake_clock, wire, kind):
    """A pause that finished before the task's first read gets no grace, and its wait runs to wait_timeout."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_=wire, status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(4):
        fake.expect("GET", HUB, response=accepted(type_=wire, status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": 15})

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type {kind})")
    assert (result["drained"], result["drained_type"]) == (True, kind)


def test_a_wait_that_times_out_on_a_pause_under_way_does_not_return_drained(fake_api, run_module, fake_clock):
    """PAUSING with the type read-only is a pause that has not drained the spoke yet."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    for _attempt in range(4):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY", status="INACTIVE"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": 15})

    assert result["failed"] is True
    assert "drained" not in result


def test_the_refusal_of_a_pause_under_way_whose_spoke_is_lost_does_not_return_drained(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING", status="DISCONNECTED"))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID})

    assert result["failed"] is True
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is PAUSING and still DISCONNECTED after {GRACE}s")
    assert "drained" not in result


def test_a_wait_that_times_out_on_a_read_write_portal_does_not_return_drained(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(4):
        fake.expect("GET", HUB, response=accepted(status="DISCONNECTED"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": 15})

    assert result["failed"] is True
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type read_write)")
    assert "drained" not in result


# A wait whose hub answers none of its polls after an answered one fails at wait_timeout as not answering, as the waits
# before a write or a delete do, rather than naming the state of a read made before the hub stopped answering.
def not_answering(seconds, then=""):
    """The start and the end of the failure of a wait that read nothing at the end; the parentheses quote the last failure."""
    return f"the hub portal for spoke {SPOKE_UUID} is not answering (", f"Connection reset by peer) after {seconds}s{then}"


def test_the_wait_after_a_write_whose_hub_stops_answering_fails_as_not_answering(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"})
    fake.expect("GET", HUB, response=accepted(state="QUIESCING"))
    for _attempt in range(3):
        fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only", "wait_timeout": 15})

    assert (result["failed"], result["changed"]) == (True, True)
    start, end = not_answering(15, "; waited for ACCEPTED and ACTIVE as read_only")
    assert result["msg"].startswith(start)
    assert result["msg"].endswith(end)


def test_the_wait_for_a_paused_portal_whose_hub_stops_answering_fails_as_not_answering_and_returns_drained(fake_api, run_module, fake_clock):
    """The drain an answered read showed still stands, for portal_pair's decommission to read."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    for _attempt in range(3):
        fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": 15})

    assert (result["failed"], result["changed"]) == (True, False)
    start, end = not_answering(15, "; waited for ACCEPTED and ACTIVE, or INACTIVE once suspended")
    assert result["msg"].startswith(start)
    assert result["msg"].endswith(end)
    assert (result["drained"], result["drained_type"]) == (True, "paused")


def test_the_wait_until_a_portal_has_moved_whose_hub_stops_answering_fails_as_not_answering(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING"))
    fake.expect("GET", HUB, response=accepted(state="PAUSING"))
    for _attempt in range(2):
        fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**pending_task("paused", "read_write"), "wait_timeout": 15})

    assert (result["failed"], result["changed"]) == (True, False)
    start, end = not_answering(15, "; its type changes once it is ACCEPTED")
    assert result["msg"].startswith(start)
    assert result["msg"].endswith(end)
    assert writes(fake) == []


def test_the_wait_after_a_delete_whose_hub_stops_answering_fails_as_not_answering(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, type_="PORTAL_READ_ONLY"))
    fake.expect("DELETE", HUB, status=202)
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "state": "DELETING"}))
    for _attempt in range(2):
        fake.expect("GET", HUB, raises=LOST)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "state": "absent", "wait_timeout": 10})

    assert (result["failed"], result["changed"]) == (True, True)
    start, end = not_answering(10)
    assert result["msg"].startswith(start)
    assert result["msg"].endswith(end)


@pytest.mark.parametrize("named", [None, "paused"], ids=["no-type", "paused"])
def test_a_task_on_a_portal_already_paused_and_disconnected_waits_until_wait_timeout(fake_api, run_module, fake_clock, named):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 4):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": GRACE + 15}
    result = run_module(portal_hub, {**task, "type": named} if named else task)

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type paused) after {GRACE + 15}s; waited for")
    assert fake_clock.sleeps == [5.0] * (POLLS + 3)


# portal_pair's decommission reads the portal PAUSING and then waits for the pause with portal_hub, naming no type. A pause
# that finishes between the two reads is one the task did not see under way, so pause_seen_at passes the time of the role's
# read, and a recent one counts as the task's own read of PAUSING (#646). The seconds a pause_seen_at stays recent are part
# of the option's contract, so the tests write them out.
NOW = datetime(2026, 12, 8, 10, 0, 0, tzinfo=timezone.utc)  # noqa: UP017
RECENT = 120


@pytest.fixture
def now(monkeypatch):
    monkeypatch.setattr(portal, "utc_now", lambda: NOW)


def seen(seconds_ago):
    """A pause_seen_at seconds_ago before NOW."""
    return (NOW - timedelta(seconds=seconds_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")


def role_wait(seen_at, **options):
    """The options of portal_pair's wait for a pause under way: no type, and the time the role read the portal PAUSING."""
    return {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "pause_seen_at": seen_at, **options}


@pytest.mark.parametrize("age", [0, RECENT], ids=["just-read", "at-the-limit"])
def test_a_pause_the_role_read_under_way_that_finished_before_the_first_read_is_refused_after_the_grace(fake_api, run_module, fake_clock, now, age):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, role_wait(seen(age)))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert (result["drained"], result["drained_type"]) == (True, "paused")
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * POLLS


def test_a_spoke_back_within_the_grace_after_a_pause_the_role_read_is_waited_for(fake_api, run_module, fake_clock, now):
    """An edge that only restarted is back within the grace, and the task ends as it would without pause_seen_at."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED"))

    result = run_module(portal_hub, role_wait(seen(5)))

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["status"]) == (False, "ACTIVE")
    assert "notes" not in result
    assert fake_clock.sleeps == [5.0] * POLLS


# A trusted pause_seen_at gives the grace only to a portal ACCEPTED and paused: one suspended, set back to read_only or
# read_write since, or never paused, is waited for until wait_timeout as without the option, and so is the task's own
# portal when only another spoke's portal on the hub is paused.
@pytest.mark.parametrize(
    ("wire", "kind", "other"),
    [
        ("PORTAL_SUSPENDED", "suspended", None),
        ("PORTAL_READ_ONLY", "read_only", None),
        ("PORTAL_READ_WRITE", "read_write", None),
        ("PORTAL_READ_WRITE", "read_write", accepted(spoke="9d1c2b3a-0000-4000-8000-000000000001", type_="PORTAL_PAUSED", status="DISCONNECTED")),
    ],
    ids=["suspended", "set-back-to-read-only", "never-paused", "another-spoke-paused"],
)
@pytest.mark.parametrize("seen_at", [None, seen(0)], ids=["without", "trusted"])
def test_a_trusted_pause_seen_at_gives_no_grace_to_a_portal_that_is_not_paused(fake_api, run_module, fake_clock, now, wire, kind, other, seen_at):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, *([other] if other else []), accepted(type_=wire, status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 4):
        fake.expect("GET", HUB, response=accepted(type_=wire, status="DISCONNECTED"))

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": GRACE + 15}
    result = run_module(portal_hub, {**task, "pause_seen_at": seen_at} if seen_at else task)

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type {kind}) after {GRACE + 15}s; waited for")
    assert result.get("drained_type") == ("suspended" if kind == "suspended" else None)
    assert writes(fake) == []
    assert fake_clock.sleeps == [5.0] * (POLLS + 3)


# The age of a pause_seen_at is taken once, when the task starts: time that passes in the wait neither ends the trust of
# a recent one nor gives it to one that was later than the time now.
def test_a_pause_seen_at_trusted_at_the_start_stays_trusted_through_the_wait(fake_api, run_module, fake_clock, monkeypatch):
    monkeypatch.setattr(portal, "utc_now", lambda: NOW + timedelta(seconds=fake_clock.now))
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, role_wait(seen(RECENT - 5)))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert (result["drained"], result["drained_type"]) == (True, "paused")
    assert fake_clock.sleeps == [5.0] * POLLS


def test_a_pause_seen_at_later_than_the_time_at_the_start_stays_untrusted_through_the_wait(fake_api, run_module, fake_clock, monkeypatch):
    monkeypatch.setattr(portal, "utc_now", lambda: NOW + timedelta(seconds=fake_clock.now))
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 4):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, role_wait(seen(-5), wait_timeout=GRACE + 15))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"].startswith(f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type paused) after {GRACE + 15}s; waited for")
    assert fake_clock.sleeps == [5.0] * (POLLS + 3)


# A pause_seen_at older than RECENT, or later than the time now, is not trusted: the task waits as one that did not see the
# pause, until wait_timeout, and still returns drained from its last read. Why it gave no grace is a note on success,
# and ends the message of any failure.
UNTRUSTED = pytest.mark.parametrize(
    ("seen_at", "why"),
    [(seen(RECENT + 1), f"is {RECENT + 1}s old, older than the {RECENT}s the module trusts"), (seen(-1), "is later than the time now")],
    ids=["stale", "future"],
)


def untrusted_note(seen_at, why):
    return f"pause_seen_at {seen_at} {why}, so the module gives a paused portal no grace for a spoke it cannot reach"


@UNTRUSTED
def test_a_pause_seen_at_that_is_stale_or_later_than_now_gives_no_grace_and_the_timeout_says_why(fake_api, run_module, fake_clock, now, seen_at, why):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 4):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, role_wait(seen_at, wait_timeout=GRACE + 15))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is ACCEPTED (status DISCONNECTED, type paused) after {GRACE + 15}s; waited for ACCEPTED and "
        f"ACTIVE, or INACTIVE once suspended; {untrusted_note(seen_at, why)}"
    )
    assert (result["drained"], result["drained_type"]) == (True, "paused")
    assert fake_clock.sleeps == [5.0] * (POLLS + 3)


@UNTRUSTED
def test_any_failure_of_a_task_whose_pause_seen_at_is_not_trusted_ends_saying_why(fake_api, run_module, fake_clock, now, seen_at, why):
    fake = fake_api(version="7.11.0")
    expect_listed(fake)

    result = run_module(portal_hub, role_wait(seen_at))

    assert result["failed"] is True
    assert result["msg"] == (
        f"spoke {SPOKE_UUID} has proposed no portal to this hub; run qumulo.cluster.portal_spoke on the spoke first; {untrusted_note(seen_at, why)}"
    )


# A task that reads the pause under way itself gives a pause that finishes during it the grace whatever pause_seen_at
# says, so its failures do not say it gave none.
@UNTRUSTED
def test_a_task_that_read_the_pause_itself_does_not_say_it_gave_no_grace(fake_api, run_module, fake_clock, now, seen_at, why):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))

    result = run_module(portal_hub, role_wait(seen_at))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == settled_pause_refusal(f"still DISCONNECTED after {GRACE}s")
    assert (result["drained"], result["drained_type"]) == (True, "paused")


# A suspension under way that reads DISCONNECTED gets the grace too, so its refusal does not say the module gave none.
@UNTRUSTED
def test_a_task_that_read_a_suspension_under_way_does_not_say_it_gave_no_grace(fake_api, run_module, fake_clock, now, seen_at, why):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="SUSPENDING", status="DISCONNECTED"))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(state="SUSPENDING", status="DISCONNECTED"))

    result = run_module(portal_hub, role_wait(seen_at))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == pending_refusal("suspended", "suspension", f"still DISCONNECTED after {GRACE}s")


@UNTRUSTED
def test_a_pause_seen_at_the_module_does_not_trust_is_noted(fake_api, run_module, fake_clock, now, seen_at, why):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED"))
    expect_root_path(fake)

    result = run_module(portal_hub, role_wait(seen_at))

    assert result.get("failed") is not True, result.get("msg")
    assert result["notes"] == [untrusted_note(seen_at, why)]


@pytest.mark.parametrize(
    "seen_at",
    [
        "2026-12-08 10:00:00",
        "2026-12-08T10:00:00+00:00",
        "2026-12-08T10:00:00.5Z",
        "2026-12-08T10:00Z",
        "2026-13-01T00:00:00Z",
        "２０２６-12-08T10:00:00Z",
        "yesterday",
        "",
    ],
    ids=["space", "offset", "fraction", "no-seconds", "no-such-month", "full-width-digits", "words", "empty"],
)
def test_a_pause_seen_at_that_is_not_a_utc_time_is_refused_before_any_request(fake_api, run_module, now, seen_at):
    fake = fake_api(version="7.11.0")

    result = run_module(portal_hub, role_wait(seen_at))

    assert (result["failed"], result["changed"]) == (True, False)
    assert result["msg"] == f"pause_seen_at {seen_at!r} is not a UTC time in the form 2026-12-08T10:00:00Z"
    assert fake.log == []


@pytest.mark.parametrize("seen_at", [None, seen(0)], ids=["without", "with"])
def test_in_check_mode_pause_seen_at_changes_nothing(fake_api, run_module, fake_clock, now, seen_at):
    """Check mode does not wait for a portal to settle, so it has no grace to give."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID}
    result = run_module(portal_hub, role_wait(seen_at) if seen_at else task, check_mode=True)

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["status"]) == (False, "DISCONNECTED")
    assert "notes" not in result
    assert fake_clock.sleeps == []


# A task whose PATCH carries spoke_hosts is bringing the link up, as the task's own accept does, so no grace starts until
# the portal reads ACTIVE (#617). The first case is a portal already paused, which gets no finished-pause grace either way;
# the two after it need the rule: a pause sent with the change, and a pause the task read under way.
MOVED = {"address": "10.0.1.30", "port": 3713}


@pytest.mark.parametrize("named", [None, "paused"], ids=["no-type", "paused"])
def test_a_spoke_hosts_change_on_a_paused_disconnected_portal_is_waited_for_until_the_link_is_up(fake_api, run_module, fake_clock, named):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"spoke_hosts": [MOVED]})
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED", hosts=[MOVED]))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", hosts=[MOVED]))

    task = {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}]}
    result = run_module(portal_hub, {**task, "type": named} if named else task)

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["status"]) == (True, "ACTIVE")
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


def test_a_pause_sent_with_a_spoke_hosts_change_is_waited_for_until_the_link_is_up(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"spoke_hosts": [MOVED], "type": "PORTAL_PAUSED"})
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY", status="DISCONNECTED", hosts=[MOVED]))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", hosts=[MOVED]))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "type": "paused"})

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["type"]) == (True, "paused")
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


def test_a_spoke_hosts_change_during_a_pause_under_way_is_waited_for_until_the_link_is_up_once_it_finished(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(state="PAUSING", type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"spoke_hosts": [MOVED]})
    for _attempt in range(POLLS + 1):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED", hosts=[MOVED]))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", hosts=[MOVED]))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "type": "paused"})

    assert result.get("failed") is not True, result.get("msg")
    assert (result["changed"], result["portal"]["status"]) == (True, "ACTIVE")
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0] * (POLLS + 1)


def test_a_pause_sent_with_a_spoke_hosts_change_is_refused_the_grace_after_the_link_was_up(fake_api, run_module, fake_clock):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"spoke_hosts": [MOVED], "type": "PORTAL_PAUSED"})
    for read in ["DISCONNECTED", "ACTIVE"] + ["DISCONNECTED"] * (POLLS + 1):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", type_="PORTAL_READ_ONLY", status=read, hosts=[MOVED]))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}], "type": "paused"})

    assert (result["failed"], result["changed"]) == (True, True)
    assert result["msg"] == pending_refusal("paused", "pause", f"still DISCONNECTED after {GRACE}s")
    assert fake_clock.sleeps == [5.0] * (POLLS + 2)


def test_a_pause_that_reads_disconnected_as_it_drains_and_again_as_it_settles_is_waited_for(fake_api, run_module, fake_clock):
    """The grace ends when the portal stops reading PAUSING, so the two spells, each one poll short of it, do not add up."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted())
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_PAUSED"}, response=accepted(state="PAUSING"))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(state="PAUSING", status="DISCONNECTED"))
    for _attempt in range(POLLS):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_PAUSED"))

    result = run_module(portal_hub, pending_task("paused", "same"))

    assert result.get("failed") is not True, result.get("msg")
    assert result["changed"] is True
    assert fake_clock.sleeps == [5.0] * (2 * POLLS)


@pytest.mark.parametrize(("named", "wire"), [("read_write", "PORTAL_READ_WRITE"), ("read_only", "PORTAL_READ_ONLY")])
def test_a_disconnected_paused_portal_can_be_set_back_to_read_write_or_read_only(fake_api, run_module, fake_clock, named, wire):
    """Only a pause or a suspension is refused: the change back is how the operator ends one."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_PAUSED", status="DISCONNECTED"))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": wire})
    fake.expect("GET", HUB, response=accepted(type_=wire))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": named})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"PATCH {HUB}"]


def test_a_type_named_during_a_drain_waits_until_the_drain_ends(fake_api, run_module, fake_clock):
    """QUIESCING is a change of type under way, as PAUSING and SUSPENDING are; no pair tried a PATCH during one."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state="QUIESCING"))
    fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY"))
    expect_root_path(fake)
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_WRITE"})
    fake.expect("GET", HUB, response=accepted())

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_write"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"PATCH {HUB}"]
    assert fake_clock.sleeps == [5.0]


def test_a_type_named_during_a_drain_without_a_wait_is_refused(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state="QUIESCING"))

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_write", "wait": False})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is QUIESCING, on its way to read_only, and its type can change to read_write only "
        "once it is ACCEPTED; run with wait=true, or again once it is ACCEPTED"
    )
    assert writes(fake) == []


def test_a_pause_under_way_that_never_settles_fails_naming_what_was_waited_for(fake_api, run_module, fake_clock):
    """A task that names no type waits for whichever type the portal settles as, and the timeout says so."""
    fake = fake_api(version="7.11.0")
    expect_listed(fake, accepted(type_="PORTAL_READ_ONLY", state="PAUSING"))
    expect_root_path(fake)
    for _attempt in range(3):
        fake.expect("GET", HUB, response=accepted(type_="PORTAL_READ_ONLY", state="PAUSING"))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "wait_timeout": 10})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} is PAUSING (status ACTIVE, type read_only) after 10s; waited for ACCEPTED "
        "and ACTIVE, or INACTIVE once suspended"
    )


def test_the_wait_holds_until_the_read_shows_the_root_the_task_authorized(fake_api, run_module, fake_clock):
    """The first read after the authorization still shows /data pending, beside a root the spoke proposed since."""
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED, pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/roots/{DATA_ID}")
    fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[DATA_ID, ARCHIVE_ID]))
    expect_root_path(fake, ARCHIVE_ID, "/archive/")
    fake.expect("GET", HUB, response=hub(**ACCEPTED, pending=[ARCHIVE_ID], authorized=[DATA_ID]))

    result = run_module(portal_hub, {**CONNECTION, **ARGS})

    assert not result.get("failed"), result.get("msg")
    assert fake_clock.sleeps == [5.0]


def test_the_wait_holds_until_the_read_shows_the_spoke_hosts_the_task_set(fake_api, run_module, fake_clock):
    moved = {"address": "10.0.1.30", "port": 3713}
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"spoke_hosts": [moved]})
    fake.expect("GET", HUB, response=hub(**ACCEPTED))
    fake.expect("GET", HUB, response=hub(**{**ACCEPTED, "hosts": [moved]}))

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "spoke_hosts": [{"address": "10.0.1.30"}]})

    assert not result.get("failed"), result.get("msg")
    assert result["portal"]["spoke_hosts"] == [moved]
    assert fake_clock.sleeps == [5.0]


# A PATCH answered 404 reads the hub again, so another client's delete says so (#489).
def test_a_patch_answered_404_whose_reread_finds_the_hub_deleted_fails_as_deleted(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(**ACCEPTED))
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, status=404, response=GONE)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, "spoke_cluster_uuid": SPOKE_UUID, "type": "read_only"})

    assert result["failed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} was deleted by another client after this task read it, so the task's write to it was "
        "not applied; re-run the task (HTTP 404 fs_portal_not_found_error: Hub 3 not found)"
    )
    assert not result.get("changed")


def test_a_patch_answered_404_after_the_accept_fails_as_changed_naming_the_accept(fake_api, run_module):
    fake = fake_api()
    expect_listed(fake, hub(pending=[DATA_ID]))
    expect_root_path(fake)
    fake.expect("POST", f"{HUB}/accept")
    fake.expect("PATCH", HUB, body={"type": "PORTAL_READ_ONLY"}, status=404, response=GONE)
    fake.expect("GET", HUB, status=404, response=GONE)

    result = run_module(portal_hub, {**CONNECTION, **ARGS, "type": "read_only"})

    assert result["failed"] is True
    assert result["changed"] is True
    assert result["msg"] == (
        f"the hub portal for spoke {SPOKE_UUID} was deleted by another client after this task read it, so the task's write to it was "
        "not applied; re-run the task (HTTP 404 fs_portal_not_found_error: Hub 3 not found); this task had already accepted the portal"
    )
