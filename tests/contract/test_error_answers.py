# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""How a live cluster answers a route or an object that does not exist: each 404 is JSON with an error class, and
every route the client reads as JSON answers JSON; the metrics text route is the one exception.

The client relies on both: request() takes a 404 without Qumulo Core's error class, and a 2xx answer that is not JSON,
for an answer from something in front of the cluster, a cluster that is not ready (#623, #624). These tests check that
premise on each build. They send through UrlsTransport, the client's own sender, and read the answers raw: through
QumuloClient.request() such a 404 would arrive as QumuloNotReady, and the check would see nothing.

They need a live cluster, and skip without one or with --spec-file. The lanes run them on their own with
-m error_answers, as a step that blocks nothing (#636), and the blocking contract step with -m "not error_answers".
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field

import pytest
from ansible_collections.qumulo.cluster.plugins.module_utils.auth import ROLE
from ansible_collections.qumulo.cluster.plugins.module_utils.client import JSON, LOGIN, NODE_STATE, UrlsTransport
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import FILE_ATTRIBUTES, METRICS
from ansible_collections.qumulo.cluster.plugins.module_utils.nfs import EXPORT
from ansible_collections.qumulo.cluster.plugins.module_utils.smb import SHARE
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy import TENANT

pytestmark = pytest.mark.error_answers

MISSING_ID = 999999


@dataclass(frozen=True)
class Probe:
    label: str
    path: str
    session: bool = True  # sent with a session token, as the modules send all but the node-state and version reads


# Each must answer 404 with an error class. The routes a version up stand for a route the build lacks; a later build
# that adds one answers its missing object's 404 instead, which carries a class too.
NOT_FOUND = [
    Probe("a made-up route", "/v1/no-such-route"),
    Probe("a made-up route, without a session", "/v1/no-such-route", session=False),
    # Core's own 404 has a class off the API's routes too; /openapi.json, the client's one read there, the blocking
    # contract check reads through request().
    Probe("a path outside the API", "/no-such-path"),
    Probe("a route the build lacks: the share route a version up", f"/v4/smb/shares/{MISSING_ID}"),
    Probe("a route the build lacks: the node-state route a version up, without a session", "/v2/node/state", session=False),
    Probe("a missing file", FILE_ATTRIBUTES.url({"ref": "/no-such-file"})),
    Probe("a missing share", SHARE.url({"id": MISSING_ID})),
    Probe("a missing export", EXPORT.url({"id": MISSING_ID})),
    Probe("a missing tenant", TENANT.url({"tenant_id": MISSING_ID})),
    # QUIRK-030: http_not_found_error, the class of a missing route.
    Probe("a missing role", ROLE.url({"name": "no-such-role"})),
]


class NotJson:
    def __repr__(self):
        return "<not JSON>"


NOT_JSON = NotJson()


@dataclass(frozen=True)
class Answer:
    status: int
    content_type: str
    # Never shown, not even by pytest's explanation of a failed assertion: a build's error text is not this check's to
    # publish.
    body: bytes = field(repr=False)

    def json(self):
        """The body parsed, or None for an empty body, as the client reads them; NOT_JSON when it is not JSON."""
        if not self.body:
            return None
        try:
            return json.loads(self.body)
        except ValueError:
            return NOT_JSON

    def error_class(self):
        parsed = self.json()
        return parsed.get("error_class") if isinstance(parsed, dict) else None

    def is_node_state(self):
        """Whether node_state() reads the body: a JSON object with a string cluster_id, empty on an UNCONFIGURED node."""
        parsed = self.json()
        return isinstance(parsed, dict) and isinstance(parsed.get("cluster_id"), str)

    def __str__(self):
        return f"HTTP {self.status} ({self.content_type or 'no content type'})"


class RawCluster:
    """Sends GETs to the cluster with the client's transport and returns each answer as it came."""

    def __init__(self, client):
        self._client = client
        self._send = UrlsTransport(client.params)
        self._token = client.params.get("api_token") or None

    def __repr__(self):
        return "<raw cluster>"  # names neither the address nor the token

    def get(self, probe, accept=JSON):
        headers = {"Accept": accept}
        if probe.session:
            headers["Authorization"] = "Bearer " + self._session()
        status, response_headers, body = self._send("GET", self._client.base + probe.path, None, headers)
        return Answer(status, response_headers.get("content-type", ""), body)

    def _session(self):
        if self._token is None:
            credentials = {"username": self._client.params["api_username"], "password": self._client.params["api_password"]}
            self._token = self._client.post(LOGIN, body=credentials, auth=False).data["bearer_token"]
        return self._token


@pytest.fixture(scope="module")
def cluster(request, live_client):
    if live_client is None:
        pytest.skip("needs a live cluster" if request.config.getoption("--spec-file") else "no cluster")
    return RawCluster(live_client)


@pytest.mark.parametrize("probe", NOT_FOUND, ids=lambda probe: probe.label)
def test_a_404_is_json_with_an_error_class(cluster, probe):
    # The assertions keep no part of the body in a local or an expression pytest explains: -l or a failure would show it.
    answer = cluster.get(probe)
    assert answer.status == 404, f"GET {probe.path} ({probe.label}) answered {answer}, not 404"
    assert answer.json() is not NOT_JSON, f"GET {probe.path} ({probe.label}) answered {answer} with a body that is not JSON"
    assert answer.error_class(), f"GET {probe.path} ({probe.label}) answered {answer} with no error_class"


def test_the_node_state_answers_json(cluster):
    probe = Probe("the node state", NODE_STATE.path, session=False)
    answer = cluster.get(probe)
    assert 200 <= answer.status < 300, f"GET {probe.path} answered {answer}"
    assert answer.is_node_state(), f"GET {probe.path} answered {answer} with a body that is not a JSON object with a string cluster_id"


def test_the_metrics_route_answers_its_text(cluster):
    """The one route the client asks for as text; it never reads its answer as JSON."""
    probe = Probe("the metrics text", METRICS.path)
    answer = cluster.get(probe, accept="text/plain")
    assert 200 <= answer.status < 300, f"GET {probe.path} answered {answer}"
    assert answer.body, f"GET {probe.path} answered {answer} with no text"
