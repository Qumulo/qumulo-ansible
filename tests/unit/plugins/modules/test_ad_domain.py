# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.ad_domain, driven through FakeQumulo. Response bodies follow the public qumulo-api SDK."""

from __future__ import annotations

import json
from urllib.error import URLError

import pytest
from ansible_collections.qumulo.cluster.plugins.modules import ad_domain
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
STATUS, MONITOR = "/v1/ad/status", "/v1/ad/monitor"
JOIN, RECONFIGURE, LEAVE = "/v1/ad/join", "/v1/ad/reconfigure", "/v1/ad/leave"
CREDENTIALS = {"join_user": "svc-qjoin", "join_password": "join-pw"}
OU = "OU=Edges,DC=corp,DC=example,DC=com"
NO_ERROR = {"module": "", "error_class": "", "description": "", "stack": "", "user_visible": False}
BEFORE, AFTER = "2026-10-30T00:00:00Z", "2026-10-31T00:00:00Z"


def status(joined=True, domain="corp.example.com", **changes):
    base = {
        "status": "JOINED_TO_DOMAIN" if joined else "NOT_IN_DOMAIN",
        "domain": domain if joined else "",
        "ou": OU if joined else "",
        "search_trusted_domains": False,
        "use_ad_posix_attributes": False,
        "base_dn": "CN=Users,DC=corp,DC=example,DC=com" if joined else "",
        "domain_netbios": "CORP" if joined else "",
        "dcs": [],
    }
    return {**base, **changes}


def monitor(state="JOIN_SUCCEEDED", domain="corp.example.com", dcs=(), error="", when=BEFORE):
    return {
        "status": state,
        "last_error": {**NO_ERROR, "error_class": error, "description": f"{error} happened" if error else ""},
        "last_action_time": when,
        "domain": domain,
        "configured_dcs": list(dcs),
    }


def expect_read(fake, ad_status, ad_monitor):
    fake.expect("GET", STATUS, response=ad_status)
    fake.expect("GET", MONITOR, response=ad_monitor)


def writes(fake):
    return [f"{e.method} {e.path}" for e in fake.log if e.method == "POST" and not e.background]


def test_unjoined_cluster_joins_then_waits_for_the_join(fake_api, run_module, fake_clock):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))
    body = {
        "domain": "corp.example.com",
        "domain_netbios": "",
        "user": "svc-qjoin",
        "password": "join-pw",
        "ou": OU,
        "use_ad_posix_attributes": False,
        "base_dn": "",
    }
    fake.expect("POST", JOIN, body=body, status=202, response={"monitor_uri": "/v1/ad/monitor"})
    fake.expect("GET", MONITOR, response=monitor("JOIN_IN_PROGRESS", when=AFTER))
    fake.expect("GET", MONITOR, response=monitor(when=AFTER))
    expect_read(fake, status(), monitor(when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "ou": OU})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["ad_domain"]["status"] == "JOINED_TO_DOMAIN"
    assert fake_clock.sleeps == [2.0]
    assert "join-pw" not in json.dumps(result)


def test_joined_to_the_domain_is_unchanged_whatever_its_case(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor(domain="CORP.EXAMPLE.COM"))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "Corp.Example.Com", "ou": "ou=edges, dc=corp, dc=example, dc=com"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


def test_joining_needs_credentials(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com"})

    assert result["failed"] is True
    assert "joining corp.example.com needs join_user and join_password" in result["msg"]
    assert writes(fake) == []


def test_failed_join_reports_the_cluster_s_reason(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))
    fake.expect("POST", JOIN, status=202)
    fake.expect("GET", MONITOR, response=monitor("JOIN_FAILED", error="AD_DOMAIN_COMPUTER_ACCOUNT_ALREADY_EXISTS", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "joining corp.example.com failed: AD_DOMAIN_COMPUTER_ACCOUNT_ALREADY_EXISTS" in result["msg"]
    assert "G-AD-JOIN" in result["msg"]


def test_join_failed_for_another_reason_does_not_blame_a_computer_account(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))
    fake.expect("POST", JOIN, status=202)
    fake.expect("GET", MONITOR, response=monitor("JOIN_FAILED", error="AD_LOGON_FAILURE", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "joining corp.example.com failed: AD_LOGON_FAILURE" in result["msg"]
    assert "computer account" not in result["msg"]


def test_lost_connection_after_the_join_waits_for_the_monitor(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))
    fake.expect("POST", JOIN, raises=URLError(ConnectionResetError(104, "Connection reset by peer")))
    fake.expect("GET", MONITOR, response=monitor(when=AFTER))
    expect_read(fake, status(), monitor(when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"})

    assert result["changed"] is True, result.get("msg")
    assert writes(fake) == [f"POST {JOIN}"]


def test_join_that_does_not_finish_in_time_fails_reporting_the_change(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))
    fake.expect("POST", JOIN, status=202)
    for _poll in range(6):
        fake.expect("GET", MONITOR, response=monitor("JOIN_IN_PROGRESS", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "wait_timeout": 10})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "still JOIN_IN_PROGRESS after 10s" in result["msg"]


def test_joined_to_another_domain_fails_naming_the_leave(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(domain="other.example.com"), monitor(domain="other.example.com"))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"})

    assert result["failed"] is True
    assert "joined to other.example.com, not corp.example.com" in result["msg"]
    assert "state=absent" in result["msg"]


def test_different_ou_on_a_joined_cluster_fails_since_only_a_join_sets_it(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "ou": "OU=Other,DC=corp,DC=example,DC=com"})

    assert result["failed"] is True
    assert "ou is set only by a join" in result["msg"]
    assert writes(fake) == []


def test_an_empty_domain_netbios_on_a_joined_cluster_is_unchanged_since_a_join_lets_the_cluster_derive_it(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "domain_netbios": ""})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


def test_in_place_settings_are_changed_by_reconfigure_without_credentials(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor(dcs=["10.0.0.2"]))
    fake.expect("POST", RECONFIGURE, body={"search_trusted_domains": True, "domain_controllers": "10.0.0.2,10.0.0.3"}, status=202)
    fake.expect("GET", MONITOR, response=monitor(dcs=["10.0.0.2", "10.0.0.3"], when=AFTER))
    expect_read(fake, status(search_trusted_domains=True), monitor(dcs=["10.0.0.2", "10.0.0.3"], when=AFTER))

    args = {"domain": "corp.example.com", "search_trusted_domains": True, "domain_controllers": ["10.0.0.2", "10.0.0.3"]}
    result = run_module(ad_domain, {**CONNECTION, **args}, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["before"]["domain_controllers"] == ["10.0.0.2"]
    assert result["diff"]["after"]["domain_controllers"] == ["10.0.0.2", "10.0.0.3"]


def test_reconfigure_that_the_cluster_reverts_fails_with_its_reason(fake_api, run_module):
    """A failed reconfigure goes back to JOIN_SUCCEEDED; only a new last_error tells."""
    fake = fake_api()
    expect_read(fake, status(), monitor())
    fake.expect("POST", RECONFIGURE, status=202)
    fake.expect("GET", MONITOR, response=monitor(error="ad_base_dn_validation_error", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "base_dn": "CN=Nope,DC=corp,DC=example,DC=com"})

    assert (result["failed"], result["changed"]) == (True, True)
    assert "changing the settings of corp.example.com failed: ad_base_dn_validation_error" in result["msg"]


def test_reconfigure_ignores_the_last_error_of_an_earlier_operation(fake_api, run_module):
    """Defensive: the cluster sets a new last_action_time when a change ends, so a monitor that still shows the time and the
    error of the read before the change does not come from the cluster; the error is not taken for this change's."""
    fake = fake_api()
    expect_read(fake, status(), monitor(error="ad_base_dn_validation_error"))
    fake.expect("POST", RECONFIGURE, body={"search_trusted_domains": True}, status=202)
    fake.expect("GET", MONITOR, response=monitor(error="ad_base_dn_validation_error"))
    expect_read(fake, status(search_trusted_domains=True), monitor(error="ad_base_dn_validation_error"))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "search_trusted_domains": True})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True


def test_check_mode_predicts_a_reconfigure_and_sends_nothing(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "use_ad_posix_attributes": True}, check_mode=True, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert result["diff"]["after"]["use_ad_posix_attributes"] is True
    assert writes(fake) == []


def test_empty_base_dn_matches_the_default_the_cluster_stores(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "base_dn": ""})

    assert result["changed"] is False, result.get("msg")
    assert writes(fake) == []


def test_domain_controllers_of_another_operation_are_not_compared(fake_api, run_module):
    """The monitor describes another domain, so the configured DCs cannot be read (G-AD-DCS)."""
    fake = fake_api()
    expect_read(fake, status(), monitor(domain="other.example.com", dcs=["10.9.9.9"]))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "domain_controllers": ["10.0.0.2"]})

    assert result["changed"] is False, result.get("msg")
    assert any("G-AD-DCS" in note for note in result["notes"])


def test_base_dn_compares_without_case_or_spaces(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(base_dn="CN=Users,DC=corp,DC=example,DC=com;OU=Svc,DC=corp,DC=example,DC=com"), monitor())

    result = run_module(
        ad_domain, {**CONNECTION, "domain": "corp.example.com", "base_dn": "cn=users,dc=corp,dc=example,dc=com; ou=svc,dc=corp,dc=example,dc=com"}
    )

    assert result["changed"] is False, result.get("msg")


def test_check_mode_predicts_a_join_and_sends_nothing(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"}, check_mode=True, diff=True)

    assert result["changed"] is True
    assert result["diff"]["before"]["status"] == "NOT_IN_DOMAIN"
    assert result["diff"]["after"]["status"] == "JOINED_TO_DOMAIN"
    assert result["diff"]["after"]["domain"] == "corp.example.com"
    assert result["diff"]["after"]["search_trusted_domains"] is True  # the server's default when the join leaves it out
    assert result["diff"]["after"]["base_dn"] == "CN=Users,DC=corp,DC=example,DC=com"
    assert writes(fake) == []


def test_operation_in_progress_is_waited_out_first(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("JOIN_IN_PROGRESS"))
    fake.expect("GET", MONITOR, response=monitor())
    expect_read(fake, status(), monitor())

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"})

    assert result["changed"] is False, result.get("msg")


def test_state_absent_leaves_with_credentials(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())
    fake.expect("POST", LEAVE, body={"domain": "corp.example.com", "user": "svc-qjoin", "password": "join-pw"}, status=202)
    fake.expect("GET", MONITOR, response=monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert result["ad_domain"]["status"] == "NOT_IN_DOMAIN"
    assert result["warnings"] == []


def test_state_absent_without_credentials_warns_about_the_computer_account(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())
    fake.expect("POST", LEAVE, body={"domain": "corp.example.com", "user": "", "password": ""}, status=202)
    fake.expect("GET", MONITOR, response=monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert any("computer account stays in Active Directory" in warning for warning in result["warnings"])


def test_leave_that_could_not_delete_the_account_warns_with_the_reason(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())
    fake.expect("POST", LEAVE, status=202)
    fake.expect("GET", MONITOR, response=monitor("LEAVE_SUCCEEDED", domain="", error="ad_insufficient_rights_error", when=AFTER))
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "state": "absent"})

    assert result["changed"] is True, result.get("msg")
    assert any("ad_insufficient_rights_error" in warning for warning in result["warnings"])


def test_check_mode_predicts_a_leave_and_sends_nothing(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(), monitor())

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "state": "absent"}, check_mode=True)

    assert result["changed"] is True, result.get("msg")
    assert result["ad_domain"]["status"] == "NOT_IN_DOMAIN"
    assert writes(fake) == []


def test_state_absent_when_not_joined_is_unchanged(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "state": "absent"})

    assert result["changed"] is False
    assert writes(fake) == []


def test_state_absent_when_joined_elsewhere_is_unchanged_with_a_note(fake_api, run_module):
    fake = fake_api()
    expect_read(fake, status(domain="other.example.com"), monitor(domain="other.example.com"))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "state": "absent"})

    assert result["changed"] is False
    assert "joined to other.example.com, not corp.example.com" in result["notes"][0]


LOST = URLError(ConnectionResetError(104, "Connection reset by peer"))
DENIED = {"error_class": "permission_denied_error", "description": "denied"}
# What each operation reads first, where it posts, its task arguments, the monitor's state while it runs, and what it asks.
OPERATIONS = {
    "join": (status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""), JOIN, {**CREDENTIALS}, "JOIN_IN_PROGRESS", "join corp.example.com"),
    "change": (status(), monitor(), RECONFIGURE, {"search_trusted_domains": True}, "RECONFIGURE_IN_PROGRESS", "change the settings of corp.example.com"),
    "leave": (status(), monitor(), LEAVE, {**CREDENTIALS, "state": "absent"}, "LEAVE_IN_PROGRESS", "leave corp.example.com"),
}


def start(fake, operation, **post):
    ad_status, ad_monitor, route, args, _running, _asked = OPERATIONS[operation]
    expect_read(fake, ad_status, ad_monitor)
    fake.expect("POST", route, **post)
    return {**CONNECTION, "domain": "corp.example.com", **args}


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_lost_operation_whose_monitor_read_is_refused_fails_as_maybe_applied_with_the_reads_status(fake_api, run_module, operation):
    fake = fake_api()
    args = start(fake, operation, raises=LOST)
    fake.expect("GET", MONITOR, status=403, response=DENIED)

    result = run_module(ad_domain, args)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert "reading back failed: GET" in result["msg"]
    assert "join-pw" not in json.dumps(result)
    assert len(writes(fake)) == 1


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_lost_operation_whose_wait_runs_out_fails_as_maybe_applied(fake_api, run_module, operation):
    fake = fake_api()
    args = start(fake, operation, raises=LOST)
    for _poll in range(6):
        fake.expect("GET", MONITOR, response=monitor(OPERATIONS[operation][4], when=AFTER))

    result = run_module(ad_domain, {**args, "wait_timeout": 10})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert "may or may not have been applied" in result["msg"]
    assert f"still {OPERATIONS[operation][4]} after 10s" in result["msg"]
    assert len(writes(fake)) == 1


@pytest.mark.parametrize("operation", OPERATIONS)
def test_an_answered_operation_whose_monitor_read_is_refused_fails_as_a_change_with_the_reads_status(fake_api, run_module, operation):
    fake = fake_api()
    args = start(fake, operation, status=202)
    fake.expect("GET", MONITOR, status=403, response=DENIED)

    result = run_module(ad_domain, args)

    assert (result["failed"], result["changed"]) == (True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    assert "maybe_applied" not in result
    assert f"this task had already asked the cluster to {OPERATIONS[operation][5]}" in result["msg"]
    assert "join-pw" not in json.dumps(result)


@pytest.mark.parametrize("lost", [False, True], ids=["answered", "lost"])
def test_a_membership_read_refused_after_the_operation_ends_fails_as_a_change(fake_api, run_module, lost):
    fake = fake_api()
    args = start(fake, "join", **({"raises": LOST} if lost else {"status": 202}))
    fake.expect("GET", MONITOR, response=monitor(when=AFTER))
    fake.expect("GET", STATUS, status=403, response=DENIED)

    result = run_module(ad_domain, args)

    assert (result["failed"], result["changed"]) == (True, True)
    assert (result["status"], result["error_class"]) == (403, "permission_denied_error")
    if lost:
        assert result["maybe_applied"] is True
        assert "reading back failed: GET" in result["msg"]
        assert "run the task again" in result["msg"]
    else:
        assert "maybe_applied" not in result
        assert "this task had already asked the cluster to join corp.example.com" in result["msg"]
    assert "join-pw" not in json.dumps(result)


def lost_message(operation):
    return f"POST {OPERATIONS[operation][2]}: the connection was lost after the request was sent"


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_lost_operation_the_monitor_shows_no_sign_of_fails_as_maybe_applied(fake_api, run_module, fake_clock, operation):
    """A request that never reached the cluster leaves the monitor on the operation before it, which has ended; the module
    reads it once more after a poll interval, for a request still on its way at the first read."""
    fake = fake_api()
    args = start(fake, operation, raises=LOST)
    fake.expect("GET", MONITOR, response=OPERATIONS[operation][1])
    fake.expect("GET", MONITOR, response=OPERATIONS[operation][1])

    result = run_module(ad_domain, args)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].startswith(lost_message(operation))
    assert "the AD monitor shows no sign of" in result["msg"]
    assert len(writes(fake)) == 1
    assert fake_clock.sleeps == [2.0]


def test_a_lost_leave_that_never_ran_does_not_quote_an_earlier_operations_error(fake_api, run_module):
    """After a failed change of settings the monitor reads JOIN_SUCCEEDED with that change's last_error."""
    fake = fake_api()
    earlier = monitor(error="ad_base_dn_validation_error")
    expect_read(fake, status(), earlier)
    fake.expect("POST", LEAVE, raises=LOST)
    fake.expect("GET", MONITOR, response=earlier)
    fake.expect("GET", MONITOR, response=earlier)

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "state": "absent"})

    assert (result["failed"], result["maybe_applied"]) == (True, True)
    assert not any("ad_base_dn_validation_error" in warning for warning in result["warnings"])


@pytest.mark.parametrize(
    ("operation", "ended", "failure"),
    [
        ("join", monitor("JOIN_FAILED", error="AD_LOGON_FAILURE", when=AFTER), "joining corp.example.com failed: AD_LOGON_FAILURE"),
        ("change", monitor(error="ad_base_dn_validation_error", when=AFTER), "changing the settings of corp.example.com failed: ad_base_dn_validation_error"),
    ],
)
def test_a_lost_operation_that_ran_and_failed_fails_with_its_error_as_maybe_applied(fake_api, run_module, operation, ended, failure):
    fake = fake_api()
    args = start(fake, operation, raises=LOST)
    fake.expect("GET", MONITOR, response=ended)

    result = run_module(ad_domain, args)

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].startswith(lost_message(operation))
    assert failure in result["msg"]


# What each operation's monitor shows once it ran and finished, and the membership read after it.
FINISHED = {
    "join": (monitor(when=AFTER), status()),
    "change": (monitor(when=AFTER), status(search_trusted_domains=True)),
    "leave": (monitor("LEAVE_SUCCEEDED", domain="", error="ad_insufficient_rights_error", when=AFTER), status(joined=False)),
}


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_lost_operation_that_ran_and_finished_is_reported_without_maybe_applied(fake_api, run_module, operation):
    fake = fake_api()
    args = start(fake, operation, raises=LOST)
    ended, after = FINISHED[operation]
    fake.expect("GET", MONITOR, response=ended)
    expect_read(fake, after, ended)

    result = run_module(ad_domain, args)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "maybe_applied" not in result
    assert result["ad_domain"]["status"] == after["status"]
    quoted = any("ad_insufficient_rights_error" in warning for warning in result["warnings"])
    assert quoted is (operation == "leave")  # the leave's own error


def test_an_answered_leave_does_not_quote_the_error_of_an_earlier_operation(fake_api, run_module):
    """Defensive: the cluster clears the monitor when a leave starts, so this monitor does not come from it; the warning
    quotes last_error only when last_action_time shows an operation that ended after the read before the leave."""
    fake = fake_api()
    earlier = monitor(error="ad_base_dn_validation_error")
    expect_read(fake, status(), earlier)
    fake.expect("POST", LEAVE, status=202)
    fake.expect("GET", MONITOR, response=monitor("LEAVE_SUCCEEDED", domain="", error="ad_base_dn_validation_error"))
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com", "state": "absent"})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["warnings"] == []


def reaped(state, domain="corp.example.com"):
    """The monitor after the cluster ended an operation whose node was lost before it finished: a new time, no error class."""
    ended = monitor(state, domain=domain, when=AFTER)
    return {**ended, "last_error": {**NO_ERROR, "module": "qfsd_error"}}


@pytest.mark.parametrize(
    ("operation", "ended", "failure"),
    [
        ("join", reaped("JOIN_FAILED"), "joining corp.example.com failed: qfsd_error: the node running it was lost before it finished"),
        ("change", reaped("JOIN_SUCCEEDED"), "changing the settings of corp.example.com failed: qfsd_error: the node running it was lost before it finished"),
    ],
)
@pytest.mark.parametrize("lost", [False, True], ids=["answered", "lost"])
def test_an_operation_whose_node_was_lost_fails_naming_it(fake_api, run_module, operation, ended, failure, lost):
    """A change the cluster ended this way goes back to JOIN_SUCCEEDED with the old settings, so only the module tells."""
    fake = fake_api()
    args = start(fake, operation, **({"raises": LOST} if lost else {"status": 202}))
    fake.expect("GET", MONITOR, response=ended)

    result = run_module(ad_domain, args)

    assert (result["failed"], result["changed"]) == (True, True)
    assert failure in result["msg"]
    assert "run the task again" in result["msg"]
    assert result.get("maybe_applied") is (True if lost else None)


def test_a_leave_whose_node_was_lost_warns_that_the_computer_account_may_remain(fake_api, run_module):
    """The cluster has left, so the task succeeds; whether Active Directory deleted the account is unknown."""
    fake = fake_api()
    args = start(fake, "leave", status=202)
    fake.expect("GET", MONITOR, response=reaped("LEAVE_FAILED"))
    expect_read(fake, status(joined=False), reaped("LEAVE_FAILED"))

    result = run_module(ad_domain, args)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["warnings"] == [
        "left corp.example.com, but the node running the leave was lost before it finished (qfsd_error): its computer account may remain in Active Directory"
    ]


# A lost operation whose window held another client's request: the monitor's time moved, but the membership read after
# it does not show what the task declared. A dismissal of the AD error moves the time and changes nothing else.
UNCONFIRMED = {
    "leave": (monitor(when=AFTER), status(), {}, {"status": "NOT_IN_DOMAIN"}, {"status": "JOINED_TO_DOMAIN"}),
    "change": (monitor(when=AFTER), status(), {}, {"search_trusted_domains": True}, {"search_trusted_domains": False}),
    "join to another domain": (
        monitor(domain="other.example.com", when=AFTER),
        status(domain="other.example.com"),
        {},
        {"domain": "corp.example.com"},
        {"domain": "other.example.com"},
    ),
    "join without an option": (
        monitor(when=AFTER),
        status(),
        {"use_ad_posix_attributes": True},
        {"use_ad_posix_attributes": True},
        {"use_ad_posix_attributes": False},
    ),
}


@pytest.mark.parametrize("case", UNCONFIRMED)
def test_a_lost_operation_whose_read_does_not_show_it_fails_as_maybe_applied(fake_api, run_module, case):
    ended, after, extra, expected, observed = UNCONFIRMED[case]
    fake = fake_api()
    args = start(fake, case.split()[0], raises=LOST)
    fake.expect("GET", MONITOR, response=ended)
    expect_read(fake, after, ended)

    result = run_module(ad_domain, {**args, **extra})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].startswith(lost_message(case.split()[0]))
    assert result["msg"].endswith("; reading back did not confirm it")
    assert (result["expected"], result["observed"]) == (expected, observed)
    assert result["warnings"] == []


@pytest.mark.parametrize(
    ("base_dn", "stored"),
    [
        ("cn=users, dc=corp, dc=example, dc=com; ou=svc, dc=corp, dc=example, dc=com", "CN=Users,DC=corp,DC=example,DC=com;OU=Svc,DC=corp,DC=example,DC=com"),
        ("", "CN=Users,DC=corp,DC=example,DC=com"),
    ],
    ids=["case and spaces", "empty is the default"],
)
def test_a_lost_change_whose_read_shows_it_as_the_cluster_stores_it_succeeds(fake_api, run_module, base_dn, stored):
    fake = fake_api()
    expect_read(fake, status(base_dn="OU=Old,DC=corp,DC=example,DC=com"), monitor())
    fake.expect("POST", RECONFIGURE, raises=LOST)
    fake.expect("GET", MONITOR, response=monitor(when=AFTER))
    expect_read(fake, status(base_dn=stored), monitor(when=AFTER))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", "base_dn": base_dn})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "maybe_applied" not in result


# The domain a task names, the domain controllers the cluster stores for its options, and the options: Qumulo Core stores
# the domain controller list with all whitespace removed and empty items dropped, builds the default base DN from the
# domain's labels with empty labels dropped, drops CR and LF from a base DN, and uses the default for a base DN with no
# DN left between its semicolons.
STORED_FORMS = {
    "domain controllers with spaces and an empty item": (
        "corp.example.com",
        ["dc1.corp.example.com", "dc2.corp.example.com"],
        {"domain_controllers": [" dc1.corp.example.com", "dc2.corp.example.com\t", ""]},
    ),
    "domain controllers in one item": (
        "corp.example.com",
        ["dc1.corp.example.com", "dc2.corp.example.com"],
        {"domain_controllers": ["dc1.corp.example.com, dc2.corp.example.com"]},
    ),
    "the default base DN of a domain with a trailing dot": ("corp.example.com.", [], {"base_dn": ""}),
    "a base DN broken across lines": ("corp.example.com", [], {"base_dn": "CN=Users,DC=corp,DC=exam\r\nple,DC=com"}),
    "a base DN of only semicolons": ("corp.example.com", [], {"base_dn": ";;"}),
}


@pytest.mark.parametrize("form", STORED_FORMS)
def test_a_value_the_cluster_stores_in_another_form_is_unchanged_on_a_rerun(fake_api, run_module, form):
    domain, dcs, args = STORED_FORMS[form]
    fake = fake_api()
    expect_read(fake, status(domain=domain), monitor(domain=domain, dcs=dcs))

    result = run_module(ad_domain, {**CONNECTION, "domain": domain, **args})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is False
    assert writes(fake) == []


@pytest.mark.parametrize("form", STORED_FORMS)
def test_a_lost_join_whose_read_shows_a_value_in_the_form_the_cluster_stores_it_succeeds(fake_api, run_module, form):
    domain, dcs, args = STORED_FORMS[form]
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))
    fake.expect("POST", JOIN, raises=LOST)
    ended = monitor(domain=domain, dcs=dcs, when=AFTER)
    fake.expect("GET", MONITOR, response=ended)
    expect_read(fake, status(domain=domain), ended)

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": domain, **args})

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert "maybe_applied" not in result


@pytest.mark.parametrize(
    ("joined", "args", "predicted"),
    [
        (
            False,
            {**CREDENTIALS, "domain_controllers": [" dc1.corp.example.com", ""], "base_dn": ";;"},
            {"domain_controllers": ["dc1.corp.example.com"], "base_dn": "CN=Users,DC=corp,DC=example,DC=com"},
        ),
        (
            True,
            {"domain_controllers": ["dc2.corp.example.com\t", ""], "base_dn": "OU=Svc,DC=corp,DC=exam\r\nple,DC=com"},
            {"domain_controllers": ["dc2.corp.example.com"], "base_dn": "OU=Svc,DC=corp,DC=example,DC=com"},
        ),
    ],
    ids=["join", "change"],
)
def test_check_mode_predicts_values_in_the_form_the_cluster_stores_them(fake_api, run_module, joined, args, predicted):
    """A real run returns the membership read back, so the prediction shows what that read would."""
    fake = fake_api()
    if joined:
        expect_read(fake, status(), monitor(dcs=["dc1.corp.example.com"]))
    else:
        expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain=""))

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", **args}, check_mode=True, diff=True)

    assert result["changed"] is True, result.get("msg")
    assert {key: result["ad_domain"][key] for key in predicted} == predicted
    assert {key: result["diff"]["after"][key] for key in predicted} == predicted
    assert writes(fake) == []


@pytest.mark.parametrize(
    ("before", "option"),
    [
        ({"use_ad_posix_attributes": True}, {"use_ad_posix_attributes": False}),
        ({}, {"domain_controllers": ["dc2.corp.example.com"]}),
    ],
    ids=["a setting the left cluster reads as false", "domain controllers, which it does not report"],
)
def test_a_lost_change_whose_read_shows_the_cluster_left_fails_as_maybe_applied(fake_api, run_module, before, option):
    """Another client's leave in the window: a cluster in no domain reports each setting false and no domain controllers,
    so the changed settings alone would read as applied."""
    fake = fake_api()
    expect_read(fake, status(**before), monitor(dcs=["dc1.corp.example.com"]))
    fake.expect("POST", RECONFIGURE, raises=LOST)
    left = monitor("LEAVE_SUCCEEDED", domain="", when=AFTER)
    fake.expect("GET", MONITOR, response=left)
    expect_read(fake, status(joined=False, use_ad_posix_attributes=False), left)

    result = run_module(ad_domain, {**CONNECTION, "domain": "corp.example.com", **option})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert result["msg"].endswith("; reading back did not confirm it")
    assert result["expected"] == {"status": "JOINED_TO_DOMAIN", "domain": "corp.example.com"}
    assert result["observed"]["status"] == "NOT_IN_DOMAIN"


def test_a_lost_operation_that_starts_after_the_first_read_of_the_monitor_is_waited_for(fake_api, run_module):
    """A request still on its way when the module first reads the monitor shows on the read after a poll interval."""
    fake = fake_api()
    args = start(fake, "leave", raises=LOST)
    fake.expect("GET", MONITOR, response=monitor())
    fake.expect("GET", MONITOR, response=monitor("LEAVE_IN_PROGRESS", when=""))
    fake.expect("GET", MONITOR, response=monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain="", when=AFTER))

    result = run_module(ad_domain, args)

    assert not result.get("failed"), result.get("msg")
    assert result["changed"] is True
    assert result["ad_domain"]["status"] == "NOT_IN_DOMAIN"


def test_a_lost_join_that_failed_with_the_time_the_monitor_already_had_is_not_taken_for_no_sign(fake_api, run_module):
    """A join whose helper could not run ends JOIN_FAILED with the zero time it set when it started, which the monitor of
    a cluster that never ran an AD operation already shows; its status still tells it apart."""
    zero = "1970-01-01T00:00:00Z"
    fake = fake_api()
    expect_read(fake, status(joined=False), monitor("LEAVE_SUCCEEDED", domain="", when=zero))
    fake.expect("POST", JOIN, raises=LOST)
    fake.expect("GET", MONITOR, response=monitor("JOIN_FAILED", when=zero))

    result = run_module(ad_domain, {**CONNECTION, **CREDENTIALS, "domain": "corp.example.com"})

    assert (result["failed"], result["changed"], result["maybe_applied"]) == (True, True, True)
    assert "joining corp.example.com failed: JOIN_FAILED" in result["msg"]
