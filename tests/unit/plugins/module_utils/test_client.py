# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations

import errno
import io
import re
import socket
import ssl
from email.message import Message
from typing import ClassVar
from urllib.error import HTTPError, URLError

import pytest
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from ansible_collections.qumulo.cluster.plugins.module_utils import client
from ansible_collections.qumulo.cluster.plugins.module_utils.client import (
    QumuloApiError,
    QumuloClient,
    QumuloDeleted,
    QumuloError,
    QumuloMaybeApplied,
    Response,
    Route,
)
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import Readiness
from ansible_collections.qumulo.cluster.plugins.module_utils.polling import UNANSWERED, Waits
from ansible_collections.qumulo.cluster.plugins.modules import time_settings
from ansible_collections.qumulo.cluster.plugins.test.polled_past import polled_past
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID, NO_HEADER, client_params

THING = Route("/v1/thing", ("GET",))


@pytest.fixture
def registered(monkeypatch):
    """The values the client registers as secrets."""
    values = []
    monkeypatch.setattr(client, "register_secret", values.append)
    return values


def test_login_posts_credentials_and_sends_bearer(fake_api, registered):
    fake = fake_api().expect("GET", "/v1/thing", response={"x": 1})

    response = QumuloClient(client_params(api_password="secret")).get(THING)

    assert response.data == {"x": 1}
    login, get = fake.log
    assert (login.method, login.path, login.body) == ("POST", "/v1/session/login", {"username": "admin", "password": "secret"})
    assert "Authorization" not in login.headers
    assert get.headers["Authorization"] == "Bearer session-1"
    assert registered == ["session-1"]


def test_access_token_skips_login(fake_api, registered):
    fake = fake_api().expect("GET", "/v1/thing")

    QumuloClient(client_params(api_token="access-1", api_password="")).get(THING)

    [get] = fake.log
    assert get.headers["Authorization"] == "Bearer access-1"
    assert registered == ["access-1"]


@pytest.mark.parametrize(
    ("api_password", "api_token"),
    [("secret", "access-1"), (None, None), ("", ""), ("", None)],
)
def test_both_or_neither_credential_fails(fake_api, api_password, api_token):
    fake = fake_api()

    with pytest.raises(QumuloError, match="exactly one of api_password or api_token"):
        QumuloClient(client_params(api_password=api_password, api_token=api_token))

    assert fake.log == []


def test_an_empty_token_given_as_an_option_keeps_the_environment_s_token_out(monkeypatch):
    """A task that gives api_token: "" beside a password, as admin_password_rotate.yml's logins do, logs in with the
    password alone: the environment's token fills only an option that is not given."""
    monkeypatch.setenv("QUMULO_API_TOKEN", "environment-token")
    validated = ArgumentSpecValidator(client.connection_argument_spec()).validate({"api_host": "192.0.2.11", "api_password": "secret", "api_token": ""})

    assert validated.validated_parameters["api_token"] == ""
    assert ArgumentSpecValidator(client.connection_argument_spec()).validate({"api_host": "192.0.2.11"}).validated_parameters["api_token"] == (
        "environment-token"
    )


@pytest.mark.parametrize("cluster", ["hub01", ""])
def test_cluster_is_refused_before_any_request(fake_api, cluster):
    """cluster is read on the controller by the collection's action plugin, which removes it; a client that receives it
    ran without that plugin, so it sends nothing, not even to api_host."""
    fake = fake_api()

    with pytest.raises(QumuloError) as caught:
        QumuloClient(client_params(api_password="hunter2-not-sent", cluster=cluster))

    assert str(caught.value).startswith("cluster is read by the qumulo.cluster action plugin")
    assert "hunter2-not-sent" not in f"{caught.value} {caught.value.details}"
    assert fake.log == []


def test_a_module_given_cluster_fails_without_naming_the_password(fake_api, run_module):
    fake = fake_api()

    result = run_module(time_settings, {"api_host": "qumulo.example.com", "api_password": "hunter2-not-sent", "cluster": "hub01"})

    assert result["failed"] is True
    assert result["msg"].startswith("cluster is read by the qumulo.cluster action plugin")
    assert "hunter2-not-sent" not in repr(result)
    assert fake.log == []


@pytest.mark.parametrize(
    ("status", "body", "hint"),
    [
        (404, {"error_class": "http_not_found_error", "description": "no route"}, "this route does not exist on this Qumulo Core version"),
        (403, {"error_class": "api_access_denied_error", "description": "denied"}, "the API user lacks the RBAC privilege for this call"),
        (
            403,
            {"error_class": "fs_access_denied_error", "description": "denied={ FS_ACCESS_READ_ATTR }"},
            "the file system's permissions deny the API user this access",
        ),
    ],
    ids=["a missing route", "an RBAC denial", "a file system permission denial"],
)
def test_error_body_maps_to_error_class_and_hint(fake_api, status, body, hint):
    fake_api().expect("GET", "/v1/thing", status=status, response=body)

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="access-1")).get(THING)

    error = caught.value
    assert (error.status, error.error_class, error.description) == (status, body["error_class"], body["description"])
    assert str(error) == f"GET /v1/thing failed: HTTP {status} {body['error_class']}: {body['description']} ({hint})"
    assert error.details == {"status": status, "error_class": body["error_class"]}


def test_error_body_that_is_not_json_has_unknown_error_class(fake_api):
    fake_api().expect("GET", "/v1/thing", status=500, response=b"<html>Internal Server Error</html>")

    with pytest.raises(QumuloApiError, match=r"^GET /v1/thing failed: HTTP 500 unknown: $") as caught:
        QumuloClient(client_params(api_token="access-1")).get(THING)

    assert caught.value.error_class == "unknown"


def test_redirect_fails_naming_the_location(fake_api):
    fake_api().expect("GET", "/v1/thing", status=301, headers={"location": "https://other.example.com/v1/thing"})

    with pytest.raises(QumuloApiError, match=r"HTTP 301 .*redirected to https://other\.example\.com/v1/thing; set api_host") as caught:
        QumuloClient(client_params(api_token="access-1")).get(THING)

    assert caught.value.status == 301


@pytest.mark.parametrize(
    ("credential", "hint"),
    [
        ({"api_token": "access-1"}, "api_token was rejected; access tokens are bound to one cluster"),
        ({"api_password": "wrong"}, "check api_username and api_password"),
    ],
)
def test_401_hint_names_the_credential_in_use(fake_api, credential, hint):
    rejected = {"error_class": "api_authentication_failed", "description": "rejected"}
    path = "/v1/thing" if "api_token" in credential else "/v1/session/login"
    fake_api().expect("POST" if "api_password" in credential else "GET", path, status=401, response=rejected)

    with pytest.raises(QumuloError, match="HTTP 401") as caught:
        QumuloClient(client_params(**credential)).get(THING)

    assert hint in str(caught.value)


def test_get_or_none_distinguishes_missing_object_from_missing_route(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", status=404, response={"error_class": "fs_no_such_entry_error", "description": "gone"})
    fake.expect("GET", "/v1/thing", status=404, response={"error_class": "http_not_found_error", "description": "no route"})
    qumulo = QumuloClient(client_params(api_token="access-1"))

    assert qumulo.get_or_none(THING) is None
    with pytest.raises(QumuloApiError, match="http_not_found_error"):
        qumulo.get_or_none(THING)


# Issue #623: Qumulo Core answers every 404, a missing route's and a missing object's alike, with its error class, as a
# 7.10.0.3 container does; a 404 without one is a gateway's in front of a restarting node, or another server's.
NOT_CORE = "not Qumulo Core's answer: a gateway in front of a restarting node answers so, and so does an address that is not a Qumulo cluster; check api_host"
GATEWAY_PAGE = b"<html><body>404 Not Found</body></html>"
OBJECT_404 = {"error_class": "fs_no_such_entry_error", "description": "gone"}


@pytest.mark.parametrize("body", [GATEWAY_PAGE, None, {"description": "not found"}], ids=["an HTML page", "no body", "JSON without a class"])
@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_a_404_without_qumulo_cores_error_class_is_a_cluster_not_ready(fake_api, method, body):
    fake_api().expect(method, "/v1/thing", status=404, response=body)

    with pytest.raises(client.QumuloNotReady, match=rf"^{method} /v1/thing failed: HTTP 404 with no error class \({re.escape(NOT_CORE)}\)$") as caught:
        QumuloClient(client_params(api_token="access-1")).request(method, WRITABLE, body={"x": 1} if method == "PUT" else None)

    assert caught.value.details == {"cluster_not_ready": True}, (
        "no 404 status for a reader to take for a missing object; no cluster_unanswered, as something answered"
    )
    assert "not found" not in str(caught.value), "nothing of a body that is not Qumulo Core's is shown"


def test_get_or_none_reads_only_qumulo_cores_404_as_a_missing_object(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", status=404, response=GATEWAY_PAGE)
    fake.expect("GET", "/v1/thing", status=404, response=OBJECT_404)
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    with pytest.raises(client.QumuloNotReady):
        qumulo.get_or_none(THING)
    assert qumulo.get_or_none(THING) is None

    assert [path for _method, path, _auth in _requests(fake)] == ["/v1/node/state", "/v1/session/login", "/v1/thing", "/v1/thing"]


def test_a_wait_polls_past_a_404_without_qumulo_cores_error_class_and_ends_on_cores_own(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", status=404, response=GATEWAY_PAGE)
    fake.expect("GET", "/v1/thing", status=404, response=OBJECT_404)
    waits = Waits(QumuloClient(client_params(api_token="access-1")), 60)

    assert waits.poll(THING) is UNANSWERED, "a gateway's 404 is not the object's"
    assert waits.poll(THING) is None


def test_read_modify_write_takes_no_404_without_qumulo_cores_error_class_for_a_deleted_object(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", status=404, response=GATEWAY_PAGE)
    fake.expect("GET", "/v1/thing", response={"x": 1}, etag='"1"')
    fake.expect("PUT", "/v1/thing", status=404, response=GATEWAY_PAGE)
    qumulo = QumuloClient(client_params(api_token="access-1"))

    for _attempt in ("the read", "the write, with no re-read after it"):
        with pytest.raises(client.QumuloNotReady):
            qumulo.read_modify_write(WRITABLE, lambda _data: {"x": 2}, method="PUT")


# Issue #599: a login the client sends inside a call fails as the login, never as an answer to the call's own request.
@pytest.mark.parametrize(
    ("answer", "details"),
    [
        ({"status": 404, "response": b"<html><body>404 Not Found</body></html>"}, {"cluster_not_ready": True}),
        ({"status": 404, "response": {"error_class": "http_not_found_error", "description": "starting"}}, {"cluster_not_ready": True}),
        (
            {"status": 500, "response": {"error_class": "internal_error", "description": "starting"}},
            {"cluster_not_ready": True, "status": 500, "error_class": "internal_error"},
        ),
        (
            {"status": 503, "response": {"error_class": "service_unavailable", "description": "starting"}},
            {"cluster_not_ready": True, "status": 503, "error_class": "service_unavailable"},
        ),
    ],
    ids=["a gateway's 404", "a 404 of the missing-route class", "a 500", "a 503"],
)
def test_a_login_answered_404_or_5xx_inside_get_or_none_is_a_cluster_not_ready_not_a_missing_object(fake_api, answer, details):
    fake_api().expect("POST", "/v1/session/login", **answer)

    with pytest.raises(client.QumuloNotReady, match=rf"^POST /v1/session/login failed: HTTP {answer['status']} ") as caught:
        QumuloClient(client_params(api_password="secret")).get_or_none(THING, retry_timeout=0)

    assert caught.value.details == details, "cluster_not_ready and no cluster_unanswered, since the cluster answered; no 4xx status, as for the identity read"
    assert "(this route does not exist" not in str(caught.value), "every release serves the login, so its 404 is a gateway's"


def test_a_login_refused_inside_a_call_is_not_the_calls_own_refusal(fake_api):
    rejected = {"error_class": "api_authentication_failed", "description": "rejected"}
    fake_api().expect("POST", "/v1/session/login", status=401, response=rejected)

    with pytest.raises(QumuloError, match=r"^POST /v1/session/login failed: HTTP 401 .*\(check api_username and api_password\)$") as caught:
        QumuloClient(client_params(api_password="wrong")).get_or_none(THING)

    assert not isinstance(caught.value, QumuloApiError), "a caller that reads the call's own status must not read the login's"
    assert caught.value.details == {"status": 401, "error_class": "api_authentication_failed"}, "the upgrade's reboot wait ends on a status below 500"


# Issue #624: Qumulo Core answers every route the client reads as JSON with JSON; a 2xx answer that is not JSON, such
# as a gateway's page, is not Core's, and is not shown, since a login's answer could hold a secret.
NOT_JSON = rf"failed: HTTP 200 with a body that is not JSON, not shown \({re.escape(NOT_CORE)}\)$"


def test_a_2xx_answer_that_is_not_json_is_a_cluster_not_ready_and_a_wait_polls_past_it(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", response=b"<html>kept-secret</html>")
    fake.expect("GET", "/v1/thing", response=b"<html>kept-secret</html>")
    fake.expect("GET", "/v1/thing", response={"x": 1})
    qumulo = QumuloClient(client_params(api_token="access-1"))

    with pytest.raises(client.QumuloNotReady, match=rf"^GET /v1/thing {NOT_JSON}") as caught:
        qumulo.get(THING)
    assert caught.value.details == {"cluster_not_ready": True}
    waits = Waits(qumulo, 60)
    assert waits.poll(THING) is UNANSWERED
    assert waits.poll(THING) == {"x": 1}


def test_a_login_or_identity_read_answered_2xx_with_a_body_that_is_not_json_is_a_cluster_not_ready(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=b"<html>kept-secret</html>")
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("POST", "/v1/session/login", response=b"<html>kept-secret</html>")
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    with pytest.raises(client.QumuloNotReady, match=rf"^identity guard: cannot read the node state of \S+ \(GET /v1/node/state {NOT_JSON[:-1]}\); "):
        qumulo.get(THING)
    with pytest.raises(client.QumuloNotReady, match=rf"^POST /v1/session/login {NOT_JSON}") as caught:
        qumulo.get(THING)

    assert caught.value.details == {"cluster_not_ready": True}


def test_undeclared_method_raises_before_any_request(fake_api):
    fake = fake_api()

    with pytest.raises(ValueError, match="DELETE is not declared for /v1/thing"):
        QumuloClient(client_params(api_token="access-1")).delete(THING)

    assert fake.log == []


def test_empty_success_body_decodes_to_none(fake_api):
    fake_api().expect("GET", "/v1/thing", status=200)

    assert QumuloClient(client_params(api_token="access-1")).get(THING).data is None


def test_accept_defaults_to_json_and_a_text_accept_returns_the_text(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", response={"a": 1})
    fake.expect("GET", "/v1/thing", response=b'{"a": 1}')
    api = QumuloClient(client_params(api_token="access-1"))

    as_json = api.get(THING).data
    as_text = api.get(THING, accept="text/plain").data

    assert (as_json, as_text) == ({"a": 1}, '{"a": 1}')
    assert [e.headers["Accept"] for e in fake.log] == ["application/json", "text/plain"]


FILE = Route("/v1/file", ("PUT",))


def test_a_raw_body_is_sent_as_its_bytes_with_the_octet_stream_type(fake_api):
    fake = fake_api()
    fake.expect("PUT", "/v1/file", body=b"\x05\x02 not json", response={"stored": True})

    answer = QumuloClient(client_params(api_token="access-1")).put(FILE, raw=b"\x05\x02 not json")

    assert answer.data == {"stored": True}
    assert fake.log[0].headers["Content-Type"] == "application/octet-stream"


def test_a_raw_body_is_sent_again_whole_after_a_401_and_a_new_login(fake_api):
    """The one resend of a write the client makes; the bytes it sends are the request's, not the 401's body."""
    fake = fake_api()
    fake.expect("PUT", "/v1/file", body=b"\x05\x02 keytab", status=401, response={"error_class": "session_expired"})
    fake.expect("PUT", "/v1/file", body=b"\x05\x02 keytab", response={"stored": True})

    answer = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).put(FILE, raw=b"\x05\x02 keytab")

    puts = [e for e in fake.log if e.method == "PUT"]
    assert answer.data == {"stored": True}
    assert [(e.body, e.headers["Content-Type"]) for e in puts] == [(b"\x05\x02 keytab", "application/octet-stream")] * 2
    assert fake.logins == 2


def test_a_raw_body_with_a_json_body_is_refused_before_any_request(fake_api):
    fake = fake_api()

    with pytest.raises(ValueError, match="raw or body"):
        QumuloClient(client_params(api_token="access-1")).put(FILE, raw=b"x", body={"x": 1})

    assert fake.log == []


def test_error_body_is_decoded_whatever_the_accept(fake_api):
    fake_api().expect("GET", "/v1/thing", status=400, response={"error_class": "bad_thing", "description": "no"})

    with pytest.raises(QumuloApiError) as raised:
        QumuloClient(client_params(api_token="access-1")).get(THING, accept="text/plain")

    assert raised.value.error_class == "bad_thing"


@pytest.mark.parametrize(
    ("declaration", "message"),
    [
        ({"methods": ("GET",), "etag": "sometimes"}, "etag must be send, omit or drift"),
        ({"methods": ("GET",), "replay": frozenset({"GET", "PUT"}), "why": "x"}, "replay names PUT, which the route does not declare"),
        ({"methods": ("GET", "PATCH"), "etag": "omit"}, "needs a why"),
        ({"methods": ("GET", "POST"), "replay": frozenset({"GET", "POST"})}, "needs a why"),
    ],
)
def test_route_rejects_an_inconsistent_declaration(declaration, message):
    with pytest.raises(ValueError, match=message):
        Route("/v1/thing", **declaration)


def test_route_coerces_replay_to_a_frozenset():
    assert Route("/v1/thing", ("GET", "DELETE"), replay={"GET", "DELETE"}, why="x").replay == frozenset({"GET", "DELETE"})
    assert isinstance(Route("/v1/thing", ("GET",), replay=["GET"]).replay, frozenset)


def test_route_replays_get_only_when_declared():
    assert Route("/v1/thing", ("GET", "PUT")).replay == frozenset({"GET"})
    assert Route("/v1/thing", ("POST",)).replay == frozenset()


OTHER_ID = "0b6c7c51-2d5e-4b8c-8f60-4c1f7e2a9d03"


def test_guard_mismatch_fails_before_login(fake_api):
    fake = fake_api(cluster_id=OTHER_ID)

    with pytest.raises(QumuloError) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert str(caught.value) == (
        f"identity guard: https://qumulo.example.com:8000 is cluster '{OTHER_ID}' (state ACTIVE), expected '{CLUSTER_ID}'; no credentials were sent"
    )
    assert caught.value.details == {"live_cluster_uuid": OTHER_ID, "expected_cluster_uuid": CLUSTER_ID}
    assert [(e.method, e.path) for e in fake.log] == [("GET", "/v1/node/state")]
    assert "Authorization" not in fake.log[0].headers


@pytest.mark.parametrize("body", [["not", "a", "dict"], {"state": "ACTIVE"}, {"cluster_id": 7}])
def test_guard_fails_cleanly_on_a_malformed_node_state(fake_api, body):
    fake = fake_api()
    fake.node_state = body

    with pytest.raises(QumuloError, match=r"identity guard: unexpected node-state response from https://qumulo\.example\.com:8000"):
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert [e.path for e in fake.log] == ["/v1/node/state"]


def test_guard_reports_unknown_state_when_the_body_has_none(fake_api):
    fake_api().node_state = {"cluster_id": OTHER_ID}

    with pytest.raises(QumuloError, match=rf"is cluster '{OTHER_ID}' \(state unknown\)"):
        QumuloClient(client_params(api_token="access-1", expected_cluster_uuid=CLUSTER_ID)).get(THING)


def test_guard_strips_whitespace_from_the_expected_id(fake_api):
    fake = fake_api().expect("GET", "/v1/thing")

    QumuloClient(client_params(api_token="access-1", expected_cluster_uuid=f"  {CLUSTER_ID}\n")).get(THING)

    assert [e.path for e in fake.log] == ["/v1/node/state", "/v1/thing"]


def test_guard_reports_a_failed_node_state_read_as_a_guard_failure(fake_api):
    fake = fake_api().expect("GET", "/v1/node/state", status=500, response={"error_class": "internal_error", "description": "boom"})

    with pytest.raises(
        QumuloError, match=r"^identity guard: cannot read the node state of https://qumulo\.example\.com:8000 .*; no credentials were sent$"
    ) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert not isinstance(caught.value, QumuloApiError)
    assert caught.value.details == {"cluster_not_ready": True, "status": 500, "error_class": "internal_error"}, (
        "a caller tells a refusal from no answer by the status"
    )
    assert [e.path for e in fake.log] == ["/v1/node/state"]


def test_guard_passes_on_no_4xx_status_of_the_node_state_read(fake_api):
    # A role's wait polls on cluster_not_ready, as when a gateway answers 404 while a node restarts; a 4xx status passed
    # on would read as the request's own refusal.
    fake_api().expect("GET", "/v1/node/state", status=404, response={"error_class": "http_not_found_error", "description": "gateway"})

    with pytest.raises(QumuloError, match=r"^identity guard: cannot read the node state") as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert caught.value.details == {"cluster_not_ready": True}


# Issue #655: Qumulo Core serves GET /v1/node/state without a login, and no node answers it 401, 403 or 407 while it
# restarts; a proxy or a load balancer that wants its own authentication does. Such an answer is a plain failure with
# its status, which ends a wait at once, and no login follows it.
IDENTITY_READ_REFUSED = "Qumulo Core serves this read without a login, so something in front of api_host, such as a proxy, refused it"
PROXY_PAGE = b"<html><body>Authentication Required</body></html>"


# Issue #599: GET /v1/node/state is sent without credentials, so a refusal of it hints at neither a login nor a privilege.
REFUSALS = [(401, "api_authentication_failed"), (403, "api_access_denied_error")]


@pytest.mark.parametrize("credential", [{"api_password": "secret"}, {"api_token": "access-1"}], ids=["password", "token"])
@pytest.mark.parametrize(("status", "error_class"), REFUSALS, ids=["401", "403"])
def test_the_guard_quotes_a_refused_node_state_read_without_a_login_or_privilege_hint(fake_api, credential, status, error_class):
    fake_api().expect("GET", "/v1/node/state", status=status, response={"error_class": error_class, "description": "refused"})

    with pytest.raises(QumuloError) as caught:
        QumuloClient(client_params(expected_cluster_uuid=CLUSTER_ID, **credential)).get(THING)

    assert str(caught.value) == (
        f"identity guard: cannot read the node state of https://qumulo.example.com:8000 (GET /v1/node/state failed: HTTP {status} {error_class}: refused); "
        f"{IDENTITY_READ_REFUSED}; no credentials were sent"
    )


@pytest.mark.parametrize("credential", [{"api_password": "secret"}, {"api_token": "access-1"}], ids=["password", "token"])
@pytest.mark.parametrize("status", [401, 403, 407])
def test_an_identity_read_answered_401_403_or_407_is_a_plain_failure_with_its_status(fake_api, credential, status):
    fake = fake_api().expect("GET", "/v1/node/state", status=status, response=PROXY_PAGE)

    with pytest.raises(QumuloError) as caught:
        QumuloClient(client_params(expected_cluster_uuid=CLUSTER_ID, **credential)).get(THING)

    assert not isinstance(caught.value, (client.QumuloUnreachable, QumuloApiError)), "neither a wait's poll nor the request's own refusal"
    assert caught.value.details == {"status": status, "error_class": "unknown"}
    assert str(caught.value) == (
        f"identity guard: cannot read the node state of https://qumulo.example.com:8000 (GET /v1/node/state failed: HTTP {status} unknown: ); "
        f"{IDENTITY_READ_REFUSED}; no credentials were sent"
    )
    assert polled_past({"failed": True, "msg": str(caught.value), **caught.value.details}) is False, "a role's wait ends at once on it"
    assert [(e.method, e.path) for e in fake.log] == [("GET", "/v1/node/state")]
    assert "Authorization" not in fake.log[0].headers


@pytest.mark.parametrize(
    ("status", "details"),
    [
        (302, {"cluster_not_ready": True}),
        (400, {"cluster_not_ready": True}),
        (404, {"cluster_not_ready": True}),
        (405, {"cluster_not_ready": True}),
        (408, {"cluster_not_ready": True}),
        (409, {"cluster_not_ready": True}),
        (429, {"cluster_not_ready": True}),
        (500, {"cluster_not_ready": True, "status": 500, "error_class": "starting_error"}),
        (503, {"cluster_not_ready": True, "status": 503, "error_class": "starting_error"}),
    ],
)
def test_an_identity_read_answered_any_other_status_is_still_a_cluster_not_ready(fake_api, status, details):
    fake = fake_api().expect("GET", "/v1/node/state", status=status, response={"error_class": "starting_error", "description": "starting"})

    with pytest.raises(client.QumuloNotReady, match=r"^identity guard: cannot read the node state .*\); no credentials were sent$") as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING, retry_timeout=0)

    assert caught.value.details == details
    assert polled_past({"failed": True, **caught.value.details}) is True
    assert [(e.method, e.path) for e in fake.log] == [("GET", "/v1/node/state")]


@pytest.mark.parametrize(("status", "error_class"), REFUSALS, ids=["401", "403"])
def test_a_refused_read_sent_without_credentials_has_no_login_or_privilege_hint(fake_api, status, error_class):
    fake_api().expect("GET", "/v1/node/state", status=status, response={"error_class": error_class, "description": "refused"})

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_password="secret")).node_state()

    assert str(caught.value) == f"GET /v1/node/state failed: HTTP {status} {error_class}: refused"


def test_guard_compares_cluster_ids_ignoring_case(fake_api):
    fake = fake_api(cluster_id=CLUSTER_ID.upper()).expect("GET", "/v1/thing")

    QumuloClient(client_params(api_token="access-1", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert [e.path for e in fake.log] == ["/v1/node/state", "/v1/thing"]


def test_guard_unconfigured_message(fake_api):
    fake_api(cluster_id="", state="UNCONFIGURED")

    with pytest.raises(QumuloError, match=rf"is cluster 'UNCONFIGURED' \(state UNCONFIGURED\), expected '{CLUSTER_ID}'"):
        QumuloClient(client_params(api_token="access-1", expected_cluster_uuid=CLUSTER_ID)).get(THING)


def test_guard_match_checks_node_state_once_before_login(fake_api):
    fake = fake_api().expect("GET", "/v1/thing").expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    qumulo.get(THING)
    qumulo.get(THING)

    assert [e.path for e in fake.log] == ["/v1/node/state", "/v1/session/login", "/v1/thing", "/v1/thing"]
    assert qumulo.warnings == []


@pytest.mark.parametrize("expected", ["", None])
def test_empty_expected_uuid_warns(fake_api, expected):
    fake = fake_api().expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(api_token="access-1", expected_cluster_uuid=expected))

    qumulo.get(THING)

    assert qumulo.warnings == [
        "identity guard disabled: expected_cluster_uuid is empty; credentials, and a login again after a 401, go to whatever cluster answers"
    ]
    assert [e.path for e in fake.log] == ["/v1/thing"]


def test_empty_expected_uuid_does_not_warn_until_credentials_are_sent(fake_api):
    fake_api()
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=""))

    qumulo.node_state()

    assert qumulo.warnings == []


def test_node_state_returns_the_cluster_id_and_state_without_login(fake_api):
    fake = fake_api(cluster_id="", state="UNCONFIGURED")

    assert QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).node_state() == ("", "UNCONFIGURED")
    assert [(e.path, "Authorization" in e.headers) for e in fake.log] == [("/v1/node/state", False)]


def test_node_state_refuses_a_malformed_response(fake_api):
    fake_api().expect("GET", "/v1/node/state", response={"state": "ACTIVE"})

    with pytest.raises(QumuloError, match=r"^unexpected node-state response from https://qumulo\.example\.com:8000: \{'state': 'ACTIVE'\}$"):
        QumuloClient(client_params(api_token="t")).node_state()


def test_node_state_takes_a_retry_timeout(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", raises=REFUSED)
    fake.expect("GET", "/v1/node/state", raises=REFUSED)

    with pytest.raises(QumuloError, match=r"unreachable at the end of its retry limit \(1s\)"):
        QumuloClient(client_params(api_token="t")).node_state(retry_timeout=1)


WRITABLE = Route("/v1/thing", ("GET", "PUT", "POST", "DELETE"))
REPLAYABLE_DELETE = Route("/v1/thing", ("GET", "DELETE"), replay=frozenset({"GET", "DELETE"}), why="test")
RESET = URLError(ConnectionResetError(104, "Connection reset by peer"))
REFUSED = URLError(ConnectionRefusedError(111, "Connection refused"))
UNAVAILABLE = {"error_class": "service_unavailable", "description": "quorum is forming"}


def test_get_retried_on_503_until_retry_timeout(fake_api, fake_clock):
    fake = fake_api()
    for _attempt in range(6):  # at t = 0, 1, 3, 7, 15 and 30
        fake.expect("GET", "/v1/thing", status=503, response=UNAVAILABLE)

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="t", retry_timeout=30)).get(THING)

    assert caught.value.status == 503
    assert fake_clock.sleeps == [1, 2, 4, 8, 15]


def test_get_retried_on_gateway_errors_and_lost_connections(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("GET", "/v1/thing", status=502)
    fake.expect("GET", "/v1/thing", raises=RESET)
    fake.expect("GET", "/v1/thing", raises=TimeoutError("timed out"))
    fake.expect("GET", "/v1/thing", status=504)
    fake.expect("GET", "/v1/thing", raises=REFUSED)
    fake.expect("GET", "/v1/thing", response={"x": 1})

    assert QumuloClient(client_params(api_token="t")).get(THING).data == {"x": 1}
    assert fake_clock.sleeps == [1, 2, 4, 8, 15]


def test_unreachable_until_retry_timeout_fails(fake_api, fake_clock):
    fake = fake_api()
    for _attempt in range(3):  # at t = 0, 1 and 3
        fake.expect("GET", "/v1/thing", raises=REFUSED)

    with pytest.raises(QumuloError, match=r"https://qumulo.example.com:8000 unreachable at the end of its retry limit \(3s\): .*Connection refused"):
        QumuloClient(client_params(api_token="t", retry_timeout=3)).get(THING)


def test_retry_timeout_override_bounds_one_request(fake_api, fake_clock):
    fake = fake_api()
    for _attempt in range(3):  # at t = 0, 1 and 3
        fake.expect("GET", "/v1/thing", raises=REFUSED)

    with pytest.raises(QumuloError, match=r"unreachable at the end of its retry limit \(3s\)"):
        QumuloClient(client_params(api_token="t", retry_timeout=300)).get(THING, retry_timeout=3)

    assert fake_clock.now == 3


def test_unreachable_has_its_own_error_class(fake_api, fake_clock):
    fake_api().expect("GET", "/v1/thing", raises=REFUSED)

    with pytest.raises(client.QumuloUnreachable) as caught:
        QumuloClient(client_params(api_token="t")).get(THING, retry_timeout=0)

    assert caught.value.details == {"cluster_unanswered": True}


# Issue #655: a request with less than half a second to retry in, such as a wait's poll, names no retry limit: "(0s)"
# would lead a reader to raise retry_timeout, which no wait's poll uses.
@pytest.mark.parametrize(("retry_timeout", "sends"), [(0, 1), (0.4, 2)], ids=["none", "under half a second"])
def test_a_request_with_no_retry_limit_to_name_says_unreachable_alone(fake_api, fake_clock, retry_timeout, sends):
    fake = fake_api()
    for _attempt in range(sends):
        fake.expect("GET", "/v1/thing", raises=REFUSED)

    with pytest.raises(client.QumuloUnreachable) as caught:
        QumuloClient(client_params(api_token="t")).get(THING, retry_timeout=retry_timeout)

    assert str(caught.value) == "https://qumulo.example.com:8000 unreachable: [Errno 111] Connection refused"


@pytest.mark.parametrize(("method", "path"), [("GET", "/v1/node/state"), ("POST", "/v1/session/login")])
def test_retry_timeout_bounds_the_identity_check_and_the_login(fake_api, fake_clock, method, path):
    fake = fake_api()
    for _attempt in range(3):  # at t = 0, 1 and 3
        fake.expect(method, path, raises=REFUSED)

    with pytest.raises(QumuloError, match=r"unreachable at the end of its retry limit \(3s\)") as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID, retry_timeout=300)).get(THING, retry_timeout=3)

    assert fake_clock.now == 3
    assert caught.value.details["cluster_unanswered"] is True, "the identity check keeps the mark that the cluster did not answer"


def test_an_unreachable_cluster_is_named_at_the_end_of_the_whole_retry_limit(fake_api, fake_clock):
    # Issue #624: the identity read answered 503 for most of the limit, so the send had 45 s of it; the message names the
    # limit that ran out, not those 45 s, and does not say the cluster was unreachable for all of it.
    fake = fake_api()
    for _attempt in range(20):  # at t = 0, 1, 3, 7, then every 15 s to 240; the read at 255 matches
        fake.expect("GET", "/v1/node/state", status=503, response=UNAVAILABLE)
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("POST", "/v1/session/login", response={"bearer_token": "session-1"})
    for _attempt in range(10):
        fake.expect("GET", "/v1/thing", raises=REFUSED)

    with pytest.raises(client.QumuloUnreachable) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID, retry_timeout=300)).get(THING)
    fake.script.clear()

    assert fake_clock.now == 300
    assert str(caught.value).startswith("https://qumulo.example.com:8000 unreachable at the end of its retry limit (300s): ")


# Issue #624: a request's retry_timeout bounds the whole request, its identity read and its login included.
@pytest.mark.parametrize("retry_timeout", [10, None], ids=["the request's", "the connection's"])
def test_retry_timeout_bounds_the_whole_request_its_identity_read_and_login_included(fake_api, fake_clock, retry_timeout):
    fake = fake_api()
    for _attempt in range(4):  # at t = 0, 1, 3 and 7; the read at t = 10 matches
        fake.expect("GET", "/v1/node/state", status=503, response=UNAVAILABLE)
    for _attempt in range(5):
        fake.expect("POST", "/v1/session/login", status=503, response=UNAVAILABLE)
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID, retry_timeout=10))

    with pytest.raises(client.QumuloNotReady, match=r"^POST /v1/session/login failed: HTTP 503 "):
        qumulo.get(THING, retry_timeout=retry_timeout)
    fake.script.clear()  # the login is sent until the request's deadline, not a set number of times

    assert fake_clock.now == 10, "the identity read used the request's time, and the login had none left"
    assert len(_logins(fake)) == 1, "a login is still sent once"


def test_the_file_system_wait_ends_at_its_deadline_whatever_each_of_its_requests_retries(fake_api, fake_clock):
    fake = fake_api()
    for _attempt in range(7):  # at t = 0, 1, 3, 7, 15, 30 and 45; the read at t = 60 matches
        fake.expect("GET", "/v1/node/state", status=503, response=UNAVAILABLE)
    for _attempt in range(10):
        fake.expect("POST", "/v1/session/login", status=503, response=UNAVAILABLE)

    with pytest.raises(QumuloError, match=r"is ACTIVE but its file system is not ready after 60s: POST /v1/session/login failed: HTTP 503 "):
        Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60).root()
    fake.script.clear()

    assert fake_clock.now == 60, "not three times its timeout, one for each of the identity read, the login and the read"


@pytest.mark.parametrize("lost", [RESET, TimeoutError("timed out")])
def test_put_not_replayed_after_lost_connection_raises_maybe_applied(fake_api, fake_clock, lost):
    fake_api().expect("PUT", "/v1/thing", body={"x": 1}, raises=lost)

    with pytest.raises(
        QumuloMaybeApplied, match=r"PUT /v1/thing: the connection was lost after the request was sent; the change may or may not have been applied"
    ) as caught:
        QumuloClient(client_params(api_token="t")).put(WRITABLE, body={"x": 1})

    assert caught.value.details == {"changed": True, "maybe_applied": True}
    assert fake_clock.sleeps == []


def test_write_not_retried_on_503_unless_route_allows_replay(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("PUT", "/v1/thing", status=503, response=UNAVAILABLE)
    fake.expect("DELETE", "/v1/thing", raises=RESET)
    fake.expect("DELETE", "/v1/thing", status=503, response=UNAVAILABLE)
    fake.expect("DELETE", "/v1/thing")
    qumulo = QumuloClient(client_params(api_token="t"))

    with pytest.raises(QumuloApiError, match="HTTP 503"):
        qumulo.put(WRITABLE, body={})
    assert fake_clock.sleeps == []
    assert qumulo.delete(REPLAYABLE_DELETE).status == 200
    assert fake_clock.sleeps == [1, 2]


def test_post_retried_only_when_nothing_was_sent(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("POST", "/v1/thing", raises=REFUSED)
    fake.expect("POST", "/v1/thing", raises=URLError(OSError(errno.ECONNREFUSED, "Connection refused")))
    fake.expect("POST", "/v1/thing", response={"id": "1"})
    fake.expect("POST", "/v1/thing", status=503, response=UNAVAILABLE)
    fake.expect("POST", "/v1/thing", raises=RESET)
    qumulo = QumuloClient(client_params(api_token="t"))

    assert qumulo.post(WRITABLE, body={}).data == {"id": "1"}
    assert fake_clock.sleeps == [1, 2]
    with pytest.raises(QumuloApiError, match="HTTP 503"):
        qumulo.post(WRITABLE, body={})
    with pytest.raises(QumuloMaybeApplied):
        qumulo.post(WRITABLE, body={})
    assert fake_clock.sleeps == [1, 2]


@pytest.mark.parametrize("code", [errno.EHOSTUNREACH, errno.ENETUNREACH])
def test_unreachable_host_on_a_write_may_have_been_applied(fake_api, fake_clock, code):
    fake_api().expect("POST", "/v1/thing", raises=URLError(OSError(code, "unreachable")))

    with pytest.raises(QumuloMaybeApplied, match="the change may or may not have been applied"):
        QumuloClient(client_params(api_token="t")).post(WRITABLE, body={})

    assert fake_clock.sleeps == []


@pytest.mark.parametrize("status", [502, 504])
def test_gateway_error_on_a_write_may_have_been_applied(fake_api, fake_clock, status):
    fake_api().expect("PUT", "/v1/thing", status=status)

    with pytest.raises(QumuloMaybeApplied, match=rf"PUT /v1/thing: HTTP {status} from a gateway; the change may or may not have been applied"):
        QumuloClient(client_params(api_token="t")).put(WRITABLE, body={})

    assert fake_clock.sleeps == []


def test_dns_failure_fails_at_once(fake_api, fake_clock):
    fake_api().expect("GET", "/v1/thing", raises=URLError(socket.gaierror(-2, "Name or service not known")))

    with pytest.raises(QumuloError, match=r"cannot resolve qumulo\.example\.com .*; check api_host$") as raised:
        QumuloClient(client_params(api_token="t")).get(THING)

    assert not isinstance(raised.value, client.QumuloUnreachable), "a name that does not resolve is no cluster to wait for"
    assert raised.value.details == {}
    assert fake_clock.sleeps == []


def test_a_temporary_resolver_failure_is_a_cluster_not_ready(fake_api, fake_clock):
    """EAI_AGAIN can clear, so a wait polls past it; the failover does not take it for a source that is down, since the
    controller's own resolver failed (#624)."""
    fake_api().expect("GET", "/v1/thing", raises=URLError(socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")))

    with pytest.raises(
        client.QumuloNotReady, match=r"qumulo\.example\.com did not resolve for now \(.*Temporary failure in name resolution\); check api_host"
    ) as raised:
        QumuloClient(client_params(api_token="t")).get(THING)

    assert raised.value.details == {"cluster_not_ready": True}
    assert fake_clock.sleeps == []


@pytest.mark.parametrize(
    ("api_host", "netloc"),
    [
        ("fd00::5", "[fd00::5]:8000"),
        ("[fd00::5]", "[fd00::5]:8000"),
        ("10.20.0.5", "10.20.0.5:8000"),
        ("qumulo.example.com", "qumulo.example.com:8000"),
    ],
    ids=["bare IPv6 bracketed", "bracketed IPv6 kept", "IPv4 unchanged", "name unchanged"],
)
def test_requests_go_to_api_host_with_an_ipv6_address_in_brackets(fake_api, api_host, netloc):
    fake = fake_api().expect("GET", "/v1/thing")

    QumuloClient(client_params(api_host=api_host, api_token="t")).get(THING)

    [get] = fake.log
    assert get.netloc == netloc


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_certificate_error_fails_at_once(fake_api, fake_clock, method):
    error = URLError(ssl.SSLCertVerificationError(1, "certificate verify failed: self-signed certificate"))
    fake_api().expect(method, "/v1/thing", raises=error)

    with pytest.raises(QumuloError, match=r"TLS certificate verification failed .*set ca_path") as caught:
        QumuloClient(client_params(api_token="t")).request(method, WRITABLE)

    assert not isinstance(caught.value, QumuloMaybeApplied)
    assert fake_clock.sleeps == []


def test_401_relogin_once_for_session_tokens(fake_api):
    expired = {"error_class": "api_session_expired_error", "description": "expired"}
    fake = fake_api()
    fake.expect("PUT", "/v1/thing", status=401, response=expired)
    fake.expect("PUT", "/v1/thing", response={"x": 1})
    fake.expect("GET", "/v1/thing", status=401, response=expired)
    fake.expect("GET", "/v1/thing", status=401, response=expired)
    fake.expect("GET", "/v1/thing", status=401, response={"error_class": "api_auth_error", "description": "bad token"})
    qumulo = QumuloClient(client_params(api_password="secret"))

    assert qumulo.put(WRITABLE, body={"x": 1}).data == {"x": 1}
    with pytest.raises(QumuloApiError, match="HTTP 401"):
        qumulo.get(THING)

    assert [(e.path, e.headers.get("Authorization")) for e in fake.log] == [
        ("/v1/session/login", None),
        ("/v1/thing", "Bearer session-1"),
        ("/v1/session/login", None),
        ("/v1/thing", "Bearer session-2"),
        ("/v1/thing", "Bearer session-2"),
        ("/v1/session/login", None),
        ("/v1/thing", "Bearer session-3"),
    ]

    with pytest.raises(QumuloApiError, match="access tokens are bound to one cluster"):
        QumuloClient(client_params(api_token="t")).get(THING)
    assert fake.log[-1].headers["Authorization"] == "Bearer t"
    assert fake.logins == 3


def test_login_retried_after_lost_connection(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("POST", "/v1/session/login", raises=RESET)
    fake.expect("POST", "/v1/session/login", status=503, response=UNAVAILABLE)
    fake.expect("GET", "/v1/thing")

    QumuloClient(client_params(api_password="secret")).get(THING)

    assert fake_clock.sleeps == [1, 2]
    assert fake.log[-1].headers["Authorization"] == "Bearer session-1"


# Issue #599: a login answered 2xx without a session token fails as a QumuloError, which a module reports, quoting none
# of the answer, which could hold a secret.
@pytest.mark.parametrize(
    "answer",
    [
        {"response": {"token": "kept-secret"}},
        {"response": {"bearer_token": None, "note": "kept-secret"}},
        {"response": ["kept-secret"]},
        {"response": None},
    ],
    ids=["no bearer_token", "a bearer_token that is not a string", "a list", "an empty body"],
)
def test_a_login_answered_without_a_session_token_fails_quoting_nothing_of_the_answer(fake_api, answer):
    fake = fake_api().expect("POST", "/v1/session/login", **answer).expect("GET", "/v1/thing", response={"x": 1})
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    with pytest.raises(QumuloError) as caught:
        qumulo.get(THING)

    assert str(caught.value) == "POST /v1/session/login failed: its HTTP 200 answer holds no session token; the answer is not shown, as it could hold a secret"
    assert caught.value.details == {}
    assert qumulo.get(THING).data == {"x": 1}, "the next request logs in again"
    assert [path for _method, path, _auth in _requests(fake)] == [
        "/v1/node/state",
        "/v1/session/login",
        "/v1/node/state",
        "/v1/session/login",
        "/v1/thing",
    ], "the next login reads the identity first"


# Issue #554: after a 401 the client logs in again only once api_host has shown again that it is the cluster
# expected_cluster_uuid names. Without the UUID the client checks nothing, before the first login or after a 401.
EXPIRED = {"error_class": "api_session_expired_error", "description": "expired"}
OTHER_CLUSTER = {"node_id": 1, "cluster_id": OTHER_ID, "state": "ACTIVE"}
SAME_CLUSTER = {"node_id": 1, "cluster_id": CLUSTER_ID, "state": "ACTIVE"}


def _requests(fake):
    return [(e.method, e.path, e.headers.get("Authorization")) for e in fake.log]


def _logins(fake):
    return [e.body for e in fake.log if e.path == "/v1/session/login"]


def test_a_401_from_the_same_cluster_reads_its_identity_again_then_logs_in_again(fake_api):
    fake = fake_api().expect("GET", "/v1/thing", status=401, response=EXPIRED).expect("GET", "/v1/thing", response={"x": 1})

    assert QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING).data == {"x": 1}

    assert _requests(fake) == [
        ("GET", "/v1/node/state", None),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-1"),
        ("GET", "/v1/node/state", None),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-2"),
    ]


def test_a_401_without_an_expected_uuid_logs_in_again_unchecked_as_before(fake_api):
    fake = fake_api().expect("GET", "/v1/thing", status=401, response=EXPIRED).expect("GET", "/v1/thing", response={"x": 1})
    fake.node_state = OTHER_CLUSTER  # nothing reads it

    assert QumuloClient(client_params(api_password="secret", expected_cluster_uuid="")).get(THING).data == {"x": 1}

    assert _requests(fake) == [
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-1"),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-2"),
    ]


def test_a_401_from_another_cluster_sends_no_password_and_names_both_clusters(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)

    with pytest.raises(QumuloError) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert str(caught.value) == (
        f"identity guard: https://qumulo.example.com:8000 is now cluster '{OTHER_ID}' (state ACTIVE), expected '{CLUSTER_ID}'; the password was not sent again"
    )
    assert caught.value.details == {"live_cluster_uuid": OTHER_ID, "expected_cluster_uuid": CLUSTER_ID}
    assert not isinstance(caught.value, QumuloApiError)
    assert _logins(fake) == [{"username": "admin", "password": "secret"}], "one login, before the 401"
    assert _requests(fake)[-1] == ("GET", "/v1/node/state", None)


def test_a_401_from_an_unconfigured_node_sends_no_password(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", response={"node_id": 1, "cluster_id": "", "state": "UNCONFIGURED"})

    with pytest.raises(
        QumuloError, match=rf"is now cluster 'UNCONFIGURED' \(state UNCONFIGURED\), expected '{CLUSTER_ID}'; the password was not sent again$"
    ) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert caught.value.details == {"live_cluster_uuid": "", "expected_cluster_uuid": CLUSTER_ID}
    assert len(_logins(fake)) == 1


GATEWAY_404 = {"status": 404, "response": b"<html><body>404 Not Found</body></html>"}


@pytest.mark.parametrize(
    ("answer", "details"),
    [
        (
            {"status": 500, "response": {"error_class": "internal_error", "description": "boom"}},
            {"cluster_not_ready": True, "status": 500, "error_class": "internal_error"},
        ),
        ({"status": 404, "response": {"error_class": "http_not_found_error", "description": "gateway"}}, {"cluster_not_ready": True}),
        (GATEWAY_404, {"cluster_not_ready": True}),
        ({"status": 429, "response": {"error_class": "unknown", "description": "slow down"}}, {"cluster_not_ready": True}),
        ({"status": 401, "response": PROXY_PAGE}, {"status": 401, "error_class": "unknown"}),
        (
            {"status": 403, "response": {"error_class": "api_access_denied_error", "description": "proxy"}},
            {"status": 403, "error_class": "api_access_denied_error"},
        ),
        ({"status": 407, "response": PROXY_PAGE}, {"status": 407, "error_class": "unknown"}),
        ({"response": {"state": "ACTIVE"}}, {}),
    ],
    ids=["a 5xx", "a 404", "a gateway's 404", "a 429", "a 401", "a 403", "a 407", "a malformed node state"],
)
def test_a_401_then_a_failed_identity_read_sends_no_password(fake_api, answer, details):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", **answer)

    with pytest.raises(
        QumuloError,
        match=r"^identity guard: (cannot read the node state of|unexpected node-state response from) https://qumulo\.example\.com:8000\b.*; "
        r"the password was not sent again$",
    ) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get_or_none(THING)

    assert not isinstance(caught.value, QumuloApiError), "get_or_none must not take a failed identity read for a missing object"
    assert caught.value.details == details, (
        "cluster_not_ready, which a role's wait polls on, but no cluster_unanswered, which replication_failover takes for a "
        "source that is gone, since the cluster answered; a 401, a 403 or a 407 keeps its status, and it and a malformed node "
        "state end a role's wait"
    )
    assert isinstance(caught.value, client.QumuloUnreachable) == ("cluster_not_ready" in details), "a wait polls through any status but 401, 403 or 407"
    assert len(_logins(fake)) == 1


def test_a_401_then_an_unanswered_identity_read_is_unanswered_so_a_wait_keeps_polling(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", raises=REFUSED)

    with pytest.raises(
        client.QumuloUnreachable,
        match=r"^identity guard: https://qumulo\.example\.com:8000 unreachable: .*; the password was not sent again$",
    ) as caught:
        QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)).get(THING, retry_timeout=0)

    assert caught.value.details == {"cluster_unanswered": True}
    assert fake_clock.now == 0, "the identity read keeps the request's retry_timeout"
    assert len(_logins(fake)) == 1


def test_a_wait_polls_past_a_gateways_404_to_the_identity_read_after_a_401(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", **GATEWAY_404)
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", response={"x": 1})
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    assert waits.poll(THING) is UNANSWERED, "a gateway answers 404 while a node restarts"
    assert waits.poll(THING) == {"x": 1}

    assert _requests(fake) == [
        ("GET", "/v1/node/state", None),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-1"),
        ("GET", "/v1/node/state", None),
        ("GET", "/v1/node/state", None),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-2"),
    ]


@pytest.mark.parametrize("answer", [GATEWAY_404, {"status": 500, "response": {"error_class": "internal_error", "description": "starting"}}], ids=["404", "500"])
def test_the_file_system_wait_polls_past_a_failed_identity_read_after_a_401(fake_api, fake_clock, answer):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/files/%2F/info/attributes", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", **answer)
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/files/%2F/info/attributes", response={"id": "2"})

    Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60).root()

    assert [path for _method, path, _auth in _requests(fake)] == [
        "/v1/node/state",
        "/v1/session/login",
        "/v1/files/%2F/info/attributes",
        "/v1/node/state",
        "/v1/node/state",
        "/v1/session/login",
        "/v1/files/%2F/info/attributes",
    ]


def test_a_wait_that_polls_past_a_failed_identity_read_reads_the_identity_before_its_next_login(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", status=500, response={"error_class": "internal_error", "description": "starting"})
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    assert waits.poll(THING) is UNANSWERED
    with pytest.raises(QumuloError, match=rf"is now cluster '{OTHER_ID}'"):
        waits.poll(THING)

    assert len(_logins(fake)) == 1, "no login until api_host has shown again that it is the expected cluster"


def test_a_login_lost_after_a_matching_identity_read_reads_the_identity_again_before_the_next(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("POST", "/v1/session/login", raises=REFUSED)
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    with pytest.raises(client.QumuloUnreachable):
        qumulo.get(THING, retry_timeout=0)
    with pytest.raises(QumuloError, match=rf"is now cluster '{OTHER_ID}'"):
        qumulo.get(THING, retry_timeout=0)

    assert len(_logins(fake)) == 2, "the first login and the refused one after a matching read; none after the other cluster's"


# A matching read covers one login: whatever ends a login without a session token, the next login reads the node state
# again first, the first login of a task included.
LOST_LOGINS = [{"raises": REFUSED}, {"status": 503, "response": UNAVAILABLE}, GATEWAY_404]
LOST_LOGIN_IDS = ["refused", "a 503", "a gateway's 404"]


def test_with_no_401_or_lost_login_the_identity_is_read_once_however_many_requests_follow(fake_api):
    fake = fake_api()
    for _request in range(4):
        fake.expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    for _request in range(4):
        qumulo.get(THING)

    paths = [path for _method, path, _auth in _requests(fake)]
    assert (paths.count("/v1/node/state"), paths.count("/v1/session/login")) == (1, 1)


@pytest.mark.parametrize("lost", LOST_LOGINS, ids=LOST_LOGIN_IDS)
def test_a_wait_that_polls_past_a_lost_first_login_reads_the_identity_before_the_next(fake_api, lost):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("POST", "/v1/session/login", **lost)
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", response={"x": 1})
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    assert waits.poll(THING) is UNANSWERED
    assert waits.poll(THING) == {"x": 1}

    assert _requests(fake) == [
        ("GET", "/v1/node/state", None),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/node/state", None),
        ("POST", "/v1/session/login", None),
        ("GET", "/v1/thing", "Bearer session-1"),
    ]


@pytest.mark.parametrize("lost", LOST_LOGINS, ids=LOST_LOGIN_IDS)
def test_a_wait_that_polls_past_a_lost_first_login_sends_no_password_to_another_cluster(fake_api, lost):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("POST", "/v1/session/login", **lost)
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    assert waits.poll(THING) is UNANSWERED
    with pytest.raises(
        QumuloError, match=rf"is now cluster '{OTHER_ID}' \(state ACTIVE\), expected '{CLUSTER_ID}'; the password was not sent again$"
    ) as caught:
        waits.poll(THING)

    assert caught.value.details == {"live_cluster_uuid": OTHER_ID, "expected_cluster_uuid": CLUSTER_ID}
    assert len(_logins(fake)) == 1, "only the lost login"


def test_the_file_system_wait_reads_the_identity_again_after_a_first_login_answered_500(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("POST", "/v1/session/login", status=500, response={"error_class": "internal_error", "description": "starting"})
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)

    with pytest.raises(QumuloError, match=rf"is now cluster '{OTHER_ID}'"):
        Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60).root()

    assert len(_logins(fake)) == 1, "only the login answered 500"


def test_a_wait_polls_past_an_unanswered_first_identity_read(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", raises=REFUSED)
    fake.expect("GET", "/v1/thing", response={"x": 1})
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    assert waits.poll(THING) is UNANSWERED, "the first read keeps the class of a cluster that did not answer"
    assert waits.poll(THING) == {"x": 1}

    assert [path for _method, path, _auth in _requests(fake)] == ["/v1/node/state", "/v1/node/state", "/v1/session/login", "/v1/thing"]


# Issue #599: before the first login, as after it, a status to the identity read is a cluster that is not ready, which a
# wait polls past until its own deadline.
FIRST_READ_ANSWERS = [GATEWAY_404, {"status": 500, "response": {"error_class": "internal_error", "description": "starting"}}]


@pytest.mark.parametrize("answer", FIRST_READ_ANSWERS, ids=["404", "500"])
def test_the_file_system_wait_polls_past_a_status_to_the_first_identity_read(fake_api, fake_clock, answer):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", **answer)
    fake.expect("GET", "/v1/files/%2F/info/attributes", response={"id": "2"})

    Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60).root()

    assert [path for _method, path, _auth in _requests(fake)] == [
        "/v1/node/state",
        "/v1/node/state",
        "/v1/session/login",
        "/v1/files/%2F/info/attributes",
    ]
    assert fake_clock.sleeps == [5]


def test_the_file_system_wait_fails_at_its_deadline_when_the_first_identity_read_keeps_failing(fake_api, fake_clock):
    fake = fake_api()
    for _read in range(3):
        fake.expect("GET", "/v1/node/state", **GATEWAY_404)

    with pytest.raises(
        QumuloError,
        match=r"^qumulo\.example\.com is ACTIVE but its file system is not ready after 10s: identity guard: cannot read the node state .*; "
        r"no credentials were sent$",
    ):
        Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 10).root()

    assert fake.logins == 0


@pytest.mark.parametrize("node_state", [OTHER_CLUSTER, {"state": "ACTIVE"}], ids=["another cluster", "a malformed node state"])
def test_the_file_system_wait_fails_at_once_on_a_first_identity_read_that_answers_but_does_not_match(fake_api, fake_clock, node_state):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=node_state)

    with pytest.raises(QumuloError, match=r"^identity guard: .*; no credentials were sent$"):
        Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60).root()

    assert (fake_clock.sleeps, fake.logins) == ([], 0)


@pytest.mark.parametrize("status", [401, 403, 407])
def test_the_file_system_wait_fails_at_once_on_a_first_identity_read_answered_401_403_or_407(fake_api, fake_clock, status):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", status=status, response=PROXY_PAGE)

    with pytest.raises(QumuloError, match=rf"^identity guard: .*HTTP {status} unknown: \); {IDENTITY_READ_REFUSED}; no credentials were sent$") as caught:
        Readiness(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60).root()

    assert caught.value.details == {"status": status, "error_class": "unknown"}
    assert (fake_clock.sleeps, fake.logins) == ([], 0)


@pytest.mark.parametrize("status", [401, 403, 407])
def test_a_module_wait_fails_at_once_on_a_first_identity_read_answered_401_403_or_407(fake_api, status):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", status=status, response=PROXY_PAGE)
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    with pytest.raises(QumuloError, match=rf"^identity guard: .*HTTP {status} unknown: \); {IDENTITY_READ_REFUSED}; no credentials were sent$") as caught:
        waits.poll(THING)

    assert caught.value.details == {"status": status, "error_class": "unknown"}
    assert (waits.misses, fake.logins) == (0, 0)


@pytest.mark.parametrize("answer", FIRST_READ_ANSWERS, ids=["404", "500"])
def test_any_other_wait_polls_past_a_status_to_the_first_identity_read(fake_api, answer):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", **answer)
    fake.expect("GET", "/v1/thing", response={"x": 1})
    waits = Waits(QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID)), 60)

    assert waits.poll(THING) is UNANSWERED
    assert waits.poll(THING) == {"x": 1}

    assert [path for _method, path, _auth in _requests(fake)] == ["/v1/node/state", "/v1/node/state", "/v1/session/login", "/v1/thing"]


def test_a_login_after_the_expected_uuid_changes_checks_the_new_one(fake_api):
    # cluster_guard's mode=rebuilt and unprotected_edge_create set expected_uuid during a task.
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing")
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))

    qumulo.get(THING)
    qumulo.expected_uuid = OTHER_ID
    with pytest.raises(QumuloError, match=rf"is now cluster '{CLUSTER_ID}' \(state ACTIVE\), expected '{OTHER_ID}'"):
        qumulo.get(THING)

    assert len(_logins(fake)) == 1


# Review of #618 (M1): network_config moves the client to api_host_after after its write. The first request there reads
# the node state at the new address before an access token or the session token goes to it, as a first request does.
CREDENTIALS = [({"api_password": "secret"}, "Bearer session-1"), ({"api_token": "access-1", "api_password": ""}, "Bearer access-1")]
CREDENTIAL_IDS = ["session token", "access token"]
MOVED = "10.20.0.7"


@pytest.mark.parametrize(("credential", "bearer"), CREDENTIALS, ids=CREDENTIAL_IDS)
def test_after_a_move_the_first_request_reads_the_node_state_at_the_new_address_first(fake_api, credential, bearer):
    fake = fake_api().expect("GET", "/v1/thing").expect("GET", "/v1/thing").expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(expected_cluster_uuid=CLUSTER_ID, **credential))
    qumulo.get(THING)
    before = len(fake.log)

    qumulo.move_to(MOVED, "api_host_after")
    qumulo.get(THING)
    qumulo.get(THING)

    moved = fake.log[before:]
    assert [(e.netloc, e.method, e.path, e.headers.get("Authorization")) for e in moved] == [
        (f"{MOVED}:8000", "GET", "/v1/node/state", None),
        (f"{MOVED}:8000", "GET", "/v1/thing", bearer),
        (f"{MOVED}:8000", "GET", "/v1/thing", bearer),
    ]
    assert len(_logins(fake)) == (1 if credential.get("api_password") else 0), "the session token is kept"


# Issue #640: after a move the client is on api_host_after, so a message that asks the user to check the address names
# that option, as the resolver's messages do.
@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        pytest.param({"status": 301, "headers": {"location": "https://other.example.com/v1/thing"}}, "; set api_host_after to the address", id="a redirect"),
        pytest.param(
            {"status": 404, "response": b"<html></html>"}, "an address that is not a Qumulo cluster; check api_host_after)", id="a 404 without a class"
        ),
        pytest.param({"response": b"<html></html>"}, "an address that is not a Qumulo cluster; check api_host_after)", id="a 2xx that is not JSON"),
    ],
)
def test_after_a_move_a_message_about_the_address_names_api_host_after(fake_api, answer, expected):
    fake_api().expect("GET", "/v1/thing", **answer)
    qumulo = QumuloClient(client_params(api_token="access-1"))
    qumulo.move_to(MOVED, "api_host_after")

    with pytest.raises(QumuloError) as caught:
        qumulo.get(THING)

    assert expected in str(caught.value)
    assert "api_host " not in str(caught.value) and not str(caught.value).endswith("api_host)")


@pytest.mark.parametrize("credential", [credential for credential, _bearer in CREDENTIALS], ids=CREDENTIAL_IDS)
def test_after_a_move_to_another_cluster_no_credential_goes_to_it(fake_api, credential):
    fake = fake_api().expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(expected_cluster_uuid=CLUSTER_ID, **credential))
    qumulo.get(THING)
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)
    before = len(fake.log)

    qumulo.move_to(MOVED, "api_host_after")
    with pytest.raises(QumuloError) as caught:
        qumulo.get(THING)

    # Second look (R2-4): no credential was due at the new address, so the message is a first request's, for a password
    # client too, which logged in at the old one.
    assert str(caught.value) == (
        f"identity guard: https://{MOVED}:8000 is cluster '{OTHER_ID}' (state ACTIVE), expected '{CLUSTER_ID}'; no credentials were sent"
    )
    assert caught.value.details == {"live_cluster_uuid": OTHER_ID, "expected_cluster_uuid": CLUSTER_ID}
    assert [(e.netloc, e.path, e.headers.get("Authorization")) for e in fake.log[before:]] == [(f"{MOVED}:8000", "/v1/node/state", None)]


@pytest.mark.parametrize("status", [401, 403, 407])
def test_after_a_move_an_identity_read_answered_401_403_or_407_names_api_host_after(fake_api, status):
    fake = fake_api().expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(api_token="access-1", api_password="", expected_cluster_uuid=CLUSTER_ID))
    qumulo.get(THING)
    fake.expect("GET", "/v1/node/state", status=status, response=PROXY_PAGE)
    before = len(fake.log)

    qumulo.move_to(MOVED, "api_host_after")
    with pytest.raises(QumuloError) as caught:
        qumulo.get(THING)

    assert caught.value.details == {"status": status, "error_class": "unknown"}
    assert str(caught.value) == (
        f"identity guard: cannot read the node state of https://{MOVED}:8000 (GET /v1/node/state failed: HTTP {status} unknown: ); "
        f"{IDENTITY_READ_REFUSED.replace('api_host', 'api_host_after')}; no credentials were sent"
    )
    assert [(e.netloc, e.path, e.headers.get("Authorization")) for e in fake.log[before:]] == [(f"{MOVED}:8000", "/v1/node/state", None)]


def test_after_a_move_without_an_expected_uuid_nothing_is_read_and_the_warning_is_given_once(fake_api):
    fake = fake_api().expect("GET", "/v1/thing").expect("GET", "/v1/thing")
    qumulo = QumuloClient(client_params(api_token="access-1", api_password="", expected_cluster_uuid=""))
    qumulo.get(THING)

    qumulo.move_to(MOVED, "api_host_after")
    qumulo.get(THING)

    assert [(e.netloc, e.path) for e in fake.log] == [("qumulo.example.com:8000", "/v1/thing"), (f"{MOVED}:8000", "/v1/thing")]
    assert len(qumulo.warnings) == 1


def test_a_401_from_another_cluster_after_a_write_reports_the_write(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("PUT", "/v1/thing", response={"x": 1})
    fake.expect("PUT", "/v1/thing", status=401, response=EXPIRED)
    fake.expect("GET", "/v1/node/state", response=OTHER_CLUSTER)
    qumulo = QumuloClient(client_params(api_password="secret", expected_cluster_uuid=CLUSTER_ID))
    done = []

    with pytest.raises(QumuloError) as caught, client.after_writes(done):
        qumulo.put(WRITABLE, body={"x": 1})
        done.append("set the thing")
        qumulo.put(WRITABLE, body={"x": 2})

    assert not isinstance(caught.value, QumuloMaybeApplied), "the cluster that answered 401 applied nothing"
    assert str(caught.value).endswith("; the password was not sent again; this task had already set the thing")
    assert caught.value.details == {"live_cluster_uuid": OTHER_ID, "expected_cluster_uuid": CLUSTER_ID, "changed": True}
    assert len(_logins(fake)) == 1


def test_an_access_token_rejected_after_the_guard_fails_as_before_with_no_identity_read(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/node/state", response=SAME_CLUSTER)
    fake.expect("GET", "/v1/thing", status=401, response=EXPIRED)

    with pytest.raises(QumuloApiError, match="access tokens are bound to one cluster"):
        QumuloClient(client_params(api_token="access-1", expected_cluster_uuid=CLUSTER_ID)).get(THING)

    assert _requests(fake) == [("GET", "/v1/node/state", None), ("GET", "/v1/thing", "Bearer access-1")]


QUOTAS = Route("/v1/files/quotas/", ("GET",))
PRECONDITION_FAILED = {"error_class": "http_precondition_failed_error", "description": "etag mismatch"}


# QUIRK-004: quota lists end with an empty-string next, possibly after an empty page.
def test_paginate_stops_on_empty_string_next_and_empty_page(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/files/quotas/?limit=2", response={"quotas": [{"id": "1"}, {"id": "2"}], "paging": {"next": "/v1/files/quotas/?after=2&limit=2"}})
    fake.expect("GET", "/v1/files/quotas/?after=2&limit=2", response={"quotas": [{"id": "3"}], "paging": {"next": ""}})
    fake.expect("GET", "/v1/files/quotas/?limit=2", response={"quotas": [{"id": "1"}], "paging": {"next": "/v1/files/quotas/?after=1&limit=2"}})
    fake.expect("GET", "/v1/files/quotas/?after=1&limit=2", response={"quotas": [], "paging": {"next": "/v1/files/quotas/?after=9&limit=2"}})
    qumulo = QumuloClient(client_params(api_token="t"))

    assert qumulo.paginate(QUOTAS, "quotas", limit=2) == [{"id": "1"}, {"id": "2"}, {"id": "3"}]
    assert qumulo.paginate(QUOTAS, "quotas", limit=2) == [{"id": "1"}]


def test_iterate_reads_a_page_only_when_its_items_are_wanted(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/files/quotas/?limit=2", response={"quotas": [{"id": "1"}, {"id": "2"}], "paging": {"next": "/v1/files/quotas/?after=2&limit=2"}})

    items = QumuloClient(client_params(api_token="t")).iterate(QUOTAS, "quotas", limit=2)

    assert [next(items), next(items)] == [{"id": "1"}, {"id": "2"}]
    assert [e.path for e in fake.log if not e.background] == ["/v1/files/quotas/?limit=2"]


def test_paginate_refuses_repeated_cursor(fake_api):
    fake = fake_api()
    fake.expect("GET", "/v1/files/quotas/?limit=1000", response={"quotas": [{"id": "1"}], "paging": {"next": "/v1/files/quotas/?after=1"}})
    fake.expect("GET", "/v1/files/quotas/?after=1", response={"quotas": [{"id": "2"}], "paging": {"next": "/v1/files/quotas/?after=1"}})

    with pytest.raises(QumuloError, match=r"pagination loop at /v1/files/quotas/\?after=1"):
        QumuloClient(client_params(api_token="t")).paginate(QUOTAS, "quotas")


JOBS = Route("/v1/frozen/bridges/{uuid}/jobs/", ("GET",))
JOBS_PAGE = "/v1/frozen/bridges/u-1/jobs/"


# A Frozen job list stops a page at 100 matches or after visiting 400 records, so a filtered page can be empty, or short,
# and still not be the last.
@pytest.mark.parametrize("last_next", ["absent", None, ""], ids=["no next", "a null next", "an empty next"])
def test_iterate_that_reads_through_empty_pages_stops_only_on_a_page_without_a_next(fake_api, last_next):
    fake = fake_api()
    fake.expect("GET", f"{JOBS_PAGE}?state=IN_PROGRESS&limit=100", response={"entries": [{"id": "1"}], "paging": {"next": f"{JOBS_PAGE}?after=a"}})
    fake.expect("GET", f"{JOBS_PAGE}?after=a", response={"entries": [], "paging": {"next": f"{JOBS_PAGE}?after=b"}})
    last = {"entries": [{"id": "9"}]} | ({} if last_next == "absent" else {"paging": {"next": last_next}})
    fake.expect("GET", f"{JOBS_PAGE}?after=b", response=last)

    found = QumuloClient(client_params(api_token="t")).paginate(
        JOBS, "entries", params={"uuid": "u-1"}, query={"state": "IN_PROGRESS"}, limit=100, empty_page_ends=False
    )

    assert found == [{"id": "1"}, {"id": "9"}]


def test_iterate_that_reads_through_empty_pages_still_refuses_a_repeated_cursor(fake_api):
    fake = fake_api()
    fake.expect("GET", f"{JOBS_PAGE}?limit=100", response={"entries": [], "paging": {"next": f"{JOBS_PAGE}?after=a"}})
    fake.expect("GET", f"{JOBS_PAGE}?after=a", response={"entries": [], "paging": {"next": f"{JOBS_PAGE}?after=a"}})

    with pytest.raises(QumuloError, match=r"pagination loop at /v1/frozen/bridges/u-1/jobs/\?after=a"):
        QumuloClient(client_params(api_token="t")).paginate(JOBS, "entries", params={"uuid": "u-1"}, limit=100, empty_page_ends=False)


TUNABLE_HINT = (
    "the cluster refuses every portal and bridge create while the fs_api_file_id_omit_fs_id tunable is set; Qumulo support can say whether it may be cleared"
)
TUNABLE = {
    "error_class": "portal_creation_disabled_by_api_id_format_error",
    "description": "Cannot create new portal while `fs_api_file_id_omit_fs_id` tunable is set",
}


@pytest.mark.parametrize(
    ("path", "status", "body", "hint"),
    [
        (
            "/v1/object-portal/bridges/",
            403,
            {"error_class": "object_bridges_api_license_forbids_error", "description": "This cluster's license permits only READ_ONLY bridges"},
            "the cluster's license permits only READ_ONLY bridges",
        ),
        ("/v1/object-portal/bridges/", 412, TUNABLE, TUNABLE_HINT),
        ("/v2/portal/spokes/", 412, TUNABLE, TUNABLE_HINT),
    ],
    ids=["the license permits only READ_ONLY", "the file ID tunable on a bridge create", "the file ID tunable on a portal spoke create"],
)
def test_a_create_refusal_carries_its_class_hint_over_the_status_hint(fake_api, path, status, body, hint):
    route = Route(path, ("POST",))
    fake_api().expect("POST", path, status=status, response=body)

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="t")).post(route, body={})

    assert str(caught.value) == f"POST {path} failed: HTTP {status} {body['error_class']}: {body['description']} ({hint})"


@pytest.mark.parametrize(("etag_policy", "attempts"), [("send", 3), ("drift", 5)])
def test_rmw_gives_up_after_3_attempts_or_5_on_drift_routes(fake_api, fake_clock, etag_policy, attempts):
    route = Route("/v1/settings", ("GET", "PUT"), etag=etag_policy, why="test")
    fake = fake_api()
    for n in range(attempts):
        fake.expect("GET", "/v1/settings", response={"x": n}, etag=f'"{n}"')
        fake.expect("PUT", "/v1/settings", body={"x": n + 100}, if_match=f'"{n}"', status=412, response=PRECONDITION_FAILED)

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="t")).read_modify_write(route, lambda data: {"x": data["x"] + 100}, method="PUT")

    assert caught.value.status == 412
    assert len(fake_clock.sleeps) == attempts - 1


def test_rmw_retries_after_412_and_skips_the_write_when_nothing_changes(fake_api):
    route = Route("/v1/settings", ("GET", "PATCH"))
    fake = fake_api()
    fake.expect("GET", "/v1/settings", response={"x": 1}, etag='"1"')
    fake.expect("PATCH", "/v1/settings", if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", "/v1/settings", response={"x": 1}, etag='"2"')
    fake.expect("PATCH", "/v1/settings", body={"x": 2}, if_match='"2"', response={"x": 2}, etag='"3"')
    fake.expect("GET", "/v1/settings", response={"x": 2}, etag='"3"')
    qumulo = QumuloClient(client_params(api_token="t"))

    def build(data):
        return None if data["x"] == 2 else {"x": 2}

    assert qumulo.read_modify_write(route, build, method="PATCH").etag == '"3"'
    assert qumulo.read_modify_write(route, build, method="PATCH") is None


def test_rmw_omits_if_match_for_omit_routes(fake_api):
    route = Route("/v1/settings", ("GET", "PATCH"), etag="omit", why="test")
    current = Response(200, {"x": 1}, '"1"')
    fake = fake_api()
    fake.expect("PATCH", "/v1/settings", body={"x": 2}, if_match=NO_HEADER)

    QumuloClient(client_params(api_token="t")).read_modify_write(route, lambda data: {"x": 2}, method="PATCH", first=current)

    assert [e.method for e in fake.log] == ["PATCH"]


DELETABLE = Route("/v1/things/{id}", ("GET", "DELETE"))
NO_THING = {"error_class": "thing_not_found_error", "description": "no thing"}


def delete_if_match(check, first_etag='"1"'):
    QumuloClient(client_params(api_token="t")).delete_if_match(DELETABLE, check, params={"id": 7}, first=Response(200, {"x": 1}, first_etag))


def test_delete_if_match_rereads_after_a_412_checks_the_reread_and_deletes_with_its_etag(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("DELETE", "/v1/things/7", if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", "/v1/things/7", response={"x": 2}, etag='"2"')
    fake.expect("DELETE", "/v1/things/7", if_match='"2"')
    checked = []

    delete_if_match(checked.append)

    assert checked == [{"x": 2}]  # the first read is the caller's to check
    assert len(fake_clock.sleeps) == 1


def test_delete_if_match_sends_no_delete_after_a_reread_its_check_refuses(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("DELETE", "/v1/things/7", if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", "/v1/things/7", response={"x": 2}, etag='"2"')

    def check(data):
        raise QumuloError("refused")

    with pytest.raises(QumuloError, match="^refused$"):
        delete_if_match(check)

    assert [e.method for e in fake.log if not e.background] == ["DELETE", "GET"]


def test_delete_if_match_gives_up_after_3_attempts(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("DELETE", "/v1/things/7", if_match='"0"', status=412, response=PRECONDITION_FAILED)
    for n in (1, 2):
        fake.expect("GET", "/v1/things/7", response={}, etag=f'"{n}"')
        fake.expect("DELETE", "/v1/things/7", if_match=f'"{n}"', status=412, response=PRECONDITION_FAILED)

    with pytest.raises(QumuloApiError) as caught:
        delete_if_match(lambda data: None, first_etag='"0"')

    assert caught.value.status == 412


def test_delete_if_match_raises_deleted_when_the_reread_finds_the_object_gone(fake_api, fake_clock):
    fake = fake_api()
    fake.expect("DELETE", "/v1/things/7", if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", "/v1/things/7", status=404, response=NO_THING)

    with pytest.raises(QumuloDeleted, match="^HTTP 404 thing_not_found_error: no thing$"):
        delete_if_match(lambda data: None)


def test_delete_if_match_passes_the_deletes_own_404_on(fake_api):
    """The caller decides whether a DELETE's 404 is another client's delete, as Resource._delete does."""
    fake = fake_api()
    fake.expect("DELETE", "/v1/things/7", if_match='"1"', status=404, response=NO_THING)

    with pytest.raises(QumuloApiError) as caught:
        delete_if_match(lambda data: None)

    assert caught.value.status == 404
    assert [e.method for e in fake.log if not e.background] == ["DELETE"]


def test_delete_if_match_passes_a_not_ready_login_during_its_reread_on_as_not_ready(fake_api, fake_clock):
    """A gateway's answer to the login a re-read needs is a cluster not ready, never the object's 404: not deleted."""
    fake = fake_api()
    fake.expect("DELETE", "/v1/things/7", if_match='"1"', status=412, response=PRECONDITION_FAILED)
    fake.expect("GET", "/v1/things/7", status=401, response={"error_class": "session_expired", "description": "expired"})
    fake.expect("POST", "/v1/session/login", status=404, response={"error_class": "http_not_found_error", "description": "gateway"})

    with pytest.raises(client.QumuloNotReady, match="^POST /v1/session/login failed: HTTP 404 "):
        QumuloClient(client_params(api_password="secret")).delete_if_match(DELETABLE, lambda data: None, params={"id": 7}, first=Response(200, {}, '"1"'))


def test_path_ref_is_one_percent_encoded_component(fake_api):
    route = Route("/v1/files/{ref}/info/attributes", ("GET", "POST"))
    fake = fake_api()
    fake.expect("GET", "/v1/files/%2Fhome%2Fa%20b%2F%3F%25/info/attributes")
    fake.expect("POST", "/v1/files/7/info/attributes?allow-fs-path-create=false&name=x%2Fy")

    qumulo = QumuloClient(client_params(api_token="t"))
    qumulo.get(route, params={"ref": "/home/a b/?%"})
    qumulo.post(route, params={"ref": 7}, query={"allow-fs-path-create": False, "skip": None, "name": "x/y"})


def test_server_returned_path_takes_no_params_or_query(fake_api):
    fake = fake_api()

    with pytest.raises(ValueError, match="params and query apply to a Route"):
        QumuloClient(client_params(api_token="t")).get("/v1/files/quotas/?after=1", query={"limit": 2})

    assert fake.log == []


def test_connection_argument_spec_defaults_secrets_and_env_fallbacks():
    spec = client.connection_argument_spec()

    assert spec["api_host"]["required"] is True
    assert spec["api_port"]["default"] == 8000
    assert spec["api_username"]["default"] == "admin"
    assert spec["validate_certs"]["default"] is True
    assert (spec["request_timeout"]["default"], spec["retry_timeout"]["default"]) == (60, 300)
    assert spec["api_password"]["no_log"] is True
    assert spec["api_token"]["no_log"] is True
    assert not {"username", "password", "access_token"} & set(spec)  # free for resource options such as a user's password
    for name, option in spec.items():
        if name != "cluster":
            assert option["fallback"][1] == [f"QUMULO_{name.upper()}"], name
    assert spec["cluster"] == {"type": "str"}  # no default and no environment variable


class FakeRequest:
    """Stands in for ansible.module_utils.urls.Request."""

    outcomes: ClassVar[list] = []  # what each open() returns, or raises when it is an exception

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    opened: ClassVar[list] = []  # the keyword arguments of each open()

    def open(self, method, url, data=None, headers=None, **kwargs):
        self.opened.append(kwargs)
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeHttpResponse:
    status = 200

    def __init__(self):
        self.headers = {"ETag": '"7"', "Content-Type": "application/json"}

    def read(self):
        return b'{"x": 1}'


def test_urls_transport_returns_status_lowercase_headers_and_body(monkeypatch):
    monkeypatch.setattr(client, "Request", FakeRequest)
    transport = client.UrlsTransport(client_params(api_token="t", validate_certs=False, ca_path="/ca.pem", request_timeout=5))

    assert transport._request.kwargs == {
        "validate_certs": False,
        "ca_path": "/ca.pem",
        "timeout": 5,
        "follow_redirects": "none",
        "use_netrc": False,
        "http_agent": "qumulo.cluster",
    }

    FakeRequest.outcomes.append(FakeHttpResponse())
    assert transport("GET", "https://h:8000/v1/x", None, {}) == (200, {"etag": '"7"', "content-type": "application/json"}, b'{"x": 1}')

    headers = Message()
    headers["ETag"] = '"8"'
    FakeRequest.outcomes.append(HTTPError("https://h:8000/v1/x", 412, "Precondition Failed", headers, io.BytesIO(b'{"error_class": "e"}')))
    assert transport("PUT", "https://h:8000/v1/x", b"{}", {}) == (412, {"etag": '"8"'}, b'{"error_class": "e"}')


UPGRADE = Route("/v2/upgrade/prepare", ("POST",))


def test_a_requests_own_timeout_reaches_the_transport_for_that_request_only(fake_api):
    fake = fake_api().expect("POST", "/v2/upgrade/prepare").expect("GET", "/v1/thing")
    api = QumuloClient(client_params(api_token="access-1"))

    api.post(UPGRADE, body={"image_path": "/upgrade.qimg"}, timeout=2700)
    api.get(THING)

    assert [(e.path, e.timeout) for e in fake.log if not e.background] == [("/v2/upgrade/prepare", 2700), ("/v1/thing", None)]


def test_the_transport_keeps_request_timeout_unless_a_request_gives_its_own(monkeypatch):
    monkeypatch.setattr(client, "Request", FakeRequest)
    FakeRequest.opened.clear()
    transport = client.UrlsTransport(client_params(api_token="t", request_timeout=60))

    FakeRequest.outcomes.extend([FakeHttpResponse(), FakeHttpResponse()])
    transport("POST", "https://h:8000/v2/upgrade/prepare", b"{}", {}, timeout=4500)
    transport("GET", "https://h:8000/v1/x", None, {})

    assert transport._request.kwargs["timeout"] == 60
    assert FakeRequest.opened == [{"timeout": 4500}, {}]


def test_an_error_that_quotes_a_url_quotes_it_redacted(fake_api):
    url = "https://user:pw@mirror.example.com/qumulo_core_7.11.0.qimg?X-Amz-Signature=abc"
    fake_api().expect(
        "POST", "/v2/upgrade/prepare", status=500, response={"error_class": "os_error_ENOENT", "description": f"exec([ verify.py, --path, {url} ])"}
    )

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="access-1")).post(UPGRADE, body={"image_path": url})

    assert "X-Amz-Signature" not in str(caught.value) and "user:pw" not in str(caught.value)
    assert "https://mirror.example.com/qumulo_core_7.11.0.qimg" in str(caught.value)
    assert "X-Amz-Signature" not in caught.value.description


def test_an_error_replaces_a_url_the_module_handed_over_exactly_before_any_other(fake_api):
    url = "https://mirror.example.com/qumulo_core_7.11.0.qimg?sig=ab,cd"
    fake_api().expect("POST", "/v2/upgrade/prepare", status=500, response={"error_class": "upgrade_error", "description": f"Download from {url},retrying"})
    qumulo = QumuloClient(client_params(api_token="access-1"))
    qumulo.redact_urls.append(url)

    with pytest.raises(QumuloApiError) as caught:
        qumulo.post(UPGRADE, body={"image_path": url})

    assert caught.value.description == "Download from https://mirror.example.com/qumulo_core_7.11.0.qimg,retrying"
    assert "sig=" not in str(caught.value) and "cd" not in caught.value.description


@pytest.mark.parametrize(
    ("url", "redacted"),
    [
        ("https://mirror.example.com/qumulo_core_7.11.0.qimg?sig=ab,cd", "https://mirror.example.com/qumulo_core_7.11.0.qimg"),
        ("https://user:p(w)@mirror.example.com/qumulo_core_7.11.0.qimg", "https://mirror.example.com/qumulo_core_7.11.0.qimg"),
        ("https://[::1]:8443/qumulo_core_7.11.0.qimg?q=1", "https://[::1]:8443/qumulo_core_7.11.0.qimg"),
    ],
)
def test_an_error_quotes_a_url_it_was_not_handed_redacted_whatever_its_secret_or_host_holds(fake_api, url, redacted):
    fake_api().expect(
        "POST", "/v2/upgrade/prepare", status=500, response={"error_class": "os_error_ENOENT", "description": f"exec([ verify.py, --path, {url} ])"}
    )

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="access-1")).post(UPGRADE, body={"image_path": url})

    assert caught.value.description == f"exec([ verify.py, --path, {redacted} ])"


def test_a_redirects_location_is_quoted_redacted(fake_api):
    fake_api().expect("GET", "/v1/thing", status=302, response=None, headers={"location": "https://u:p@elsewhere.example.com/v1/thing?token=1"})

    with pytest.raises(QumuloApiError) as caught:
        QumuloClient(client_params(api_token="access-1")).get(THING)

    assert "redirected to https://elsewhere.example.com/v1/thing;" in str(caught.value)
    assert "token=1" not in str(caught.value) and "u:p" not in str(caught.value)


TERM_CLASSES = frozenset({"decode_error"})


def test_a_400_of_a_terms_class_is_that_terms_error():
    e = QumuloApiError("GET", "/v1/files/x/info/attributes", 400, {"error_class": "decode_error", "description": "cannot decode 'x'"})

    assert client.term_error(e, TERM_CLASSES) == {"class": "decode_error", "description": "cannot decode 'x'"}


@pytest.mark.parametrize(
    ("status", "error_class"),
    [(400, "api_bad_request_error"), (401, "decode_error"), (403, "decode_error"), (404, "decode_error"), (409, "decode_error"), (503, "decode_error")],
    ids=["a 400 of another class", "401", "403", "404", "409", "503"],
)
def test_any_other_api_error_is_not_a_terms_error(status, error_class):
    e = QumuloApiError("GET", "/v1/files/x/info/attributes", status, {"error_class": error_class, "description": "test"})

    assert client.term_error(e, TERM_CLASSES) is None


def test_an_error_that_is_not_an_api_error_is_not_a_terms_error():
    assert client.term_error(QumuloError("unreachable"), TERM_CLASSES) is None


@pytest.mark.parametrize(
    ("terms", "warning"),
    [
        ([], None),
        (["sid:S-1-5-21-9-9-9-1104"], "find_trustees: 1 term had an error: 'sid:S-1-5-21-9-9-9-1104'"),
        (["sid:S-1-5-21-9-9-9-1104", "ad:CORP\\alice"], "find_trustees: 2 terms had errors: 'sid:S-1-5-21-9-9-9-1104', 'ad:CORP\\alice'"),
    ],
    ids=["no term", "one term", "two terms"],
)
def test_a_lookup_warns_once_naming_its_terms_with_errors(terms, warning):
    assert client.term_warning("find_trustees", terms) == warning
