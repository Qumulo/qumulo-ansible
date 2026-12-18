# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The only HTTP path from qumulo.cluster to a Qumulo cluster's REST API."""

from __future__ import annotations

import errno
import ipaddress
import json
import socket
import ssl
import time
from contextlib import contextmanager
from dataclasses import dataclass
from http.client import HTTPException
from urllib.error import HTTPError
from urllib.parse import quote, urlencode

from ansible.module_utils.basic import env_fallback
from ansible.module_utils.urls import Request
from ansible_collections.qumulo.cluster.plugins.module_utils.redaction import redact_text

try:
    from ansible.module_utils.secrets import register_secret
except ImportError:  # before ansible-core 2.22, no_log on the options is the only masking

    def register_secret(value):
        pass


def connection_argument_spec():
    def option(type_, env, **kw):
        return {"type": type_, "fallback": (env_fallback, [env]), **kw}

    return {
        "api_host": option("str", "QUMULO_API_HOST", required=True),
        "api_port": option("int", "QUMULO_API_PORT", default=8000),
        "api_username": option("str", "QUMULO_API_USERNAME", default="admin"),
        "api_password": option("str", "QUMULO_API_PASSWORD", no_log=True),
        "api_token": option("str", "QUMULO_API_TOKEN", no_log=True),
        "validate_certs": option("bool", "QUMULO_VALIDATE_CERTS", default=True),
        "ca_path": option("path", "QUMULO_CA_PATH"),
        "request_timeout": option("int", "QUMULO_REQUEST_TIMEOUT", default=60),
        "retry_timeout": option("int", "QUMULO_RETRY_TIMEOUT", default=300),
        "expected_cluster_uuid": option("str", "QUMULO_EXPECTED_CLUSTER_UUID"),
        # An inventory host, which the action plugin reads and removes; QumuloClient refuses it. No environment
        # variable may point a task at another cluster.
        "cluster": {"type": "str"},
    }


class QumuloError(Exception):
    """A failure common.run() reports as fail_json(msg=str(error), **error.details)."""

    def __init__(self, msg, **details):
        super().__init__(msg)
        self.details = details


class QumuloMaybeApplied(QumuloError):
    """A write that must not be replayed lost its connection after it was sent; re-read to decide."""

    def __init__(self, msg, **details):
        super().__init__(msg, **{"changed": True, "maybe_applied": True, **details})


class QumuloDeleted(QumuloError):
    """A read by the object's id found it missing: another client deleted it after the caller read it.

    read_existing raises it, for read_modify_write's read before a write, its re-read after a write answered 404, and
    delete_if_match's re-read after a 412; of() gives it the 404's status, class and description, without the request
    or a hint, and the 404's status and error_class as details. Resource names the object in the message it fails with,
    or takes it from a delete as another client's. A delete's check may raise it with a message of its own, as role's,
    tenant's and replication_relationship's do, which only that delete's caller reads.
    """

    @classmethod
    def of(cls, error):
        return cls(f"HTTP {error.status} {error.error_class}: {error.description}", **error.details)


class QumuloUnreachable(QumuloError):
    """The cluster did not answer before the retry deadline; a caller with a deadline of its own may try again.

    Its result carries cluster_unanswered: true, so that a caller can tell a cluster that did not answer from one that
    refused. The key is not unreachable, which Ansible would take for the host's connection failing and end the host's play.
    """

    unanswered = True  # the cluster did not answer, so the result carries cluster_unanswered

    def __init__(self, msg, **details):
        super().__init__(msg, **{**({"cluster_unanswered": True} if self.unanswered else {}), **details})


class QumuloNotReady(QumuloUnreachable):
    """The cluster answered, but not as a node that serves requests, as a gateway does while a node restarts; or the
    controller's own resolver failed for now (EAI_AGAIN), before any request left it.

    A caller that waits takes it as it takes QumuloUnreachable and polls on. Its result carries cluster_not_ready: true,
    which a role's wait polls on, and no cluster_unanswered: replication_failover reads that key as a source that is
    gone, which neither case shows, since the cluster answered or the controller could not ask. A 502, 503 or 504 status
    in its details is what that reader takes for a cluster that did not answer.
    """

    unanswered = False

    def __init__(self, msg, **details):
        super().__init__(msg, **{"cluster_not_ready": True, **details})


def answered(error):
    """Whether error, one a wait polls past, is one a wait's timeout calls not ready rather than not answering: an answer from
    api_host, such as a 5xx or a gateway's 404, or the controller's temporary resolver failure (QumuloNotReady)."""
    return isinstance(error, (QumuloNotReady, QumuloApiError))


@contextmanager
def reading_back(lost, then=""):
    """The reads and waits that decide whether lost, a write whose answer was lost, took effect; the block sends no write,
    but for kerberos_keytab's turn-back-on PUT in Resource._delete's settle_absent, which says why.

    A QumuloError in the block fails as "<lost>; reading back failed: <error>", then "; <then>" when then names what to
    do, with the failure's details and changed and maybe_applied set over them; anything else passes through untouched.
    It is a plain QumuloError on purpose: an outer except QumuloMaybeApplied must not read back a second time, and an
    outer except QumuloApiError must not take it for the write's refusal, as nexus_registration's rotate once did,
    minting another key and rotating again.
    """
    try:
        yield
    except QumuloError as e:
        step = f"; {then}" if then else ""
        raise QumuloError(f"{lost}; reading back failed: {e}{step}", **{**e.details, "changed": True, "maybe_applied": True}) from None


@contextmanager
def after_writes(done):
    """A request that fails after an earlier write of this task still leaves the cluster changed: done names what the
    task's writes have changed so far, and the failure names them and carries changed, set over its own details.

    done is read when the request fails, so a list the caller appends to as its writes land covers each later request. A
    lost write passes through untouched, for the caller to read back or to fail with as it is.
    """
    try:
        yield
    except QumuloMaybeApplied:
        raise
    except QumuloError as e:
        if not done:
            raise
        raise QumuloError(f"{e}; this task had already {', '.join(done)}", **{**e.details, "changed": True}) from None


def not_sent(writes):
    """The ending a lost write's failed read-back adds when writes, the writes the task would have sent after the lost one,
    were never sent: the read-back cannot confirm the task's change without them, and a rerun reads afresh and sends them.
    It is "" when writes is empty."""
    return f"; not sent after the lost write: {', '.join(writes)}; run the task again" if writes else ""


JSON = "application/json"
OCTET_STREAM = "application/octet-stream"
RETRYABLE_STATUS = frozenset({502, 503, 504})
FORWARDING_STATUS = frozenset({502, 504})  # a gateway answered, perhaps after forwarding the request
MAX_BACKOFF = 15.0

ERROR_HINTS = {
    "http_not_found_error": "this route does not exist on this Qumulo Core version",
    "fs_access_denied_error": "the file system's permissions deny the API user this access",
    "object_bridges_api_license_forbids_error": "the cluster's license permits only READ_ONLY bridges",
    "portal_creation_disabled_by_api_id_format_error": (
        "the cluster refuses every portal and bridge create while the fs_api_file_id_omit_fs_id tunable is set; Qumulo support can say whether it "
        "may be cleared"
    ),
}
STATUS_HINTS = {
    403: "the API user lacks the RBAC privilege for this call",
    412: "the resource changed between read and write; re-run the task",
}
# Qumulo Core answers every 404, a missing route's and a missing object's alike, with its error class, and every route
# the client reads as JSON with JSON.
# {option} is the module option that gives the address the client is on: api_host, or api_host_after once it moved.
NOT_CORE_AT = (
    "not Qumulo Core's answer: a gateway in front of a restarting node answers so, and so does an address that is not a Qumulo cluster; check {option}"
)
NOT_CORE = NOT_CORE_AT.format(option="api_host")
# The answers to GET /v1/node/state, which needs no login, of a proxy or a load balancer that wants its own
# authentication. No node gives them while it restarts, so the identity guard does not take them for a cluster not ready.
IDENTITY_READ_REFUSALS = frozenset({401, 403, 407})


def _guard_details(error):
    """What a node-state read the identity guard takes for a cluster not ready passes on, and a login answered 404 or
    5xx through _login_failure: whether the cluster did not answer, and a 5xx status, so a caller can tell a cluster that
    is down or starting from one that refused. A 4xx is left out: the failure is not the request's own refusal, and the
    QumuloNotReady it becomes carries cluster_not_ready, which a role's wait polls on."""
    details = {key: error.details[key] for key in ("cluster_unanswered",) if key in error.details}
    if error.details.get("status", 0) >= 500:
        details.update({key: error.details[key] for key in ("status", "error_class") if key in error.details})
    return details


class QumuloApiError(QumuloError):
    def __init__(self, method, path, status, body, hint=None, urls=()):
        """hint is the client's for the status, which the error class's own replaces. urls are full URLs to replace by
        their redacted form before any other URL in the description is redacted."""
        error = body if isinstance(body, dict) else {}
        self.status = status
        self.error_class = str(error.get("error_class") or "unknown")
        self.description = redact_text(str(error.get("description") or ""), *urls)
        hint = ERROR_HINTS.get(self.error_class) or hint
        msg = f"{method} {path} failed: HTTP {status} {self.error_class}: {self.description}"
        super().__init__(f"{msg} ({hint})" if hint else msg, status=status, error_class=self.error_class)

    def is_(self, *error_classes):
        return self.error_class in error_classes


def missing_object(error, missing_route_is_deleted=False):
    """Whether error is the 404 of an object that does not exist: any class but http_not_found_error, a missing route,
    unless missing_route_is_deleted, for a route every supported release has whose missing object answers that class."""
    return isinstance(error, QumuloApiError) and error.status == 404 and (missing_route_is_deleted or not error.is_("http_not_found_error"))


def write_attempts(route):
    """How many times a write with If-Match is sent before a 412 stands: 3, or 5 where the route's ETag drifts."""
    return 5 if route.etag == "drift" else 3


def term_error(error, classes):
    """A lookup term's own error, {class, description}, when error is a 400 whose class is one of classes; None otherwise."""
    if isinstance(error, QumuloApiError) and error.status == 400 and error.error_class in classes:
        return {"class": error.error_class, "description": error.description}
    return None


def term_warning(lookup, terms):
    """The one warning a lookup gives, naming its terms whose entries hold an error; None when there are none."""
    if not terms:
        return None
    had = "1 term had an error" if len(terms) == 1 else f"{len(terms)} terms had errors"
    quoted = ", ".join(f"'{term}'" for term in terms)
    return f"{lookup}: {had}: {quoted}"


ETAG_POLICIES = frozenset({"send", "omit", "drift"})
# The why of a POST that only reads, such as a lookup or a preview, which a route then declares replayable.
READ_ONLY_WHY = "a read sent as a POST writes nothing, so one lost to a 5xx or a dropped connection is sent again"


@dataclass(frozen=True)
class Route:
    path: str  # "/v3/smb/shares/{id}"
    methods: tuple[str, ...]
    etag: str = "send"  # send | omit (the GET ETag is unusable for writes) | drift (spurious 412s)
    replay: frozenset[str] | None = None  # methods safe to resend after a 5xx or a lost connection; GET if declared
    why: str = ""  # the observed server behaviour behind a non-default etag or a replayable write

    def __post_init__(self):
        replay = frozenset({"GET"}) & frozenset(self.methods) if self.replay is None else frozenset(self.replay)
        object.__setattr__(self, "replay", replay)
        if self.etag not in ETAG_POLICIES:
            raise ValueError(f"{self.path}: etag must be send, omit or drift, not {self.etag!r}")
        if not self.replay <= frozenset(self.methods):
            raise ValueError(f"{self.path}: replay names {', '.join(sorted(self.replay - set(self.methods)))}, which the route does not declare")
        if (self.etag != "send" or self.replay - {"GET"}) and not self.why:
            raise ValueError(f"{self.path}: a non-default etag policy or a replayable write needs a why")

    def url(self, params=None, query=None):
        # Each parameter is one path component: a file path ref keeps its slashes only as %2F.
        path = self.path.format(**{name: quote(str(value), safe="") for name, value in (params or {}).items()})
        if query:
            path += "?" + urlencode({name: _query_value(value) for name, value in query.items() if value is not None})
        return path


def _query_value(value):
    if isinstance(value, bool):
        return "true" if value else "false"
    return value


@dataclass
class Response:
    status: int
    data: object
    etag: str | None


class UrlsTransport:
    """Sends one request. Unit tests replace this class with FakeQumulo."""

    def __init__(self, params):
        self._request = Request(
            validate_certs=params["validate_certs"],
            ca_path=params.get("ca_path"),
            timeout=params["request_timeout"],
            follow_redirects="none",
            use_netrc=False,
            http_agent="qumulo.cluster",
        )

    def __call__(self, method, url, data, headers, timeout=None):
        """timeout, when given, replaces request_timeout for this request only."""
        try:
            response = self._request.open(method, url, data=data, headers=headers, **({} if timeout is None else {"timeout": timeout}))
            return response.status, _lower_keys(response.headers), response.read()
        except HTTPError as e:  # every status >= 300, since redirects are not followed
            return e.code, _lower_keys(e.headers or {}), e.read()


def base_url(host, port):
    """https://host:port, with an IPv6 address in the brackets a URL needs around it."""
    try:
        bracket = ipaddress.ip_address(host).version == 6
    except ValueError:  # a name, an IPv4 address, or an IPv6 address already in brackets
        bracket = False
    return f"https://[{host}]:{port}" if bracket else f"https://{host}:{port}"


def _lower_keys(headers):
    return {name.lower(): value for name, value in headers.items()}


@dataclass(frozen=True)
class RetryLimit:
    """One request's retries: seconds, its retry_timeout, and the deadline they end at, which its identity read and login
    share with it."""

    seconds: float
    deadline: float


LOGIN = Route("/v1/session/login", ("POST",), replay=frozenset({"POST"}), why="logging in again has no side effect")
NODE_STATE = Route("/v1/node/state", ("GET",))  # needs no authentication


class QumuloClient:
    sleep = staticmethod(time.sleep)  # unit tests replace both with a virtual clock
    clock = staticmethod(time.monotonic)

    def __init__(self, params):
        if params.get("cluster") is not None:
            raise QumuloError("cluster is read by the qumulo.cluster action plugin, which did not run for this task, so the module connects to no cluster")
        self.params = params
        self._transport = UrlsTransport(params)
        # '' counts as unset because the action plugin, and a module_defaults header, pass both keys, the unset one as ''.
        token, password = params.get("api_token") or None, params.get("api_password") or None
        if (token is None) == (password is None):
            raise QumuloError(f"set exactly one of api_password or api_token for {params['api_host']}")
        self._token = token
        self._uses_token = token is not None  # an access token cannot be renewed by logging in
        if token:
            register_secret(token)
        self.warnings = []
        self.redact_urls = []  # full URLs a module hands over, which every error replaces exactly before any other URL
        self.memo = {}  # facts read once per module run, such as the cluster version
        self.expected_uuid = (params.get("expected_cluster_uuid") or "").strip() or None
        self._guarded = False
        # A login has been tried at this address: the identity guard's messages then say the password was not sent again.
        self._login_sent = False
        self.move_to(params["api_host"], "api_host")

    def move_to(self, host, option):
        """Send every later request to host; option names the module option that gives it, for an error that asks the
        user to check it. With an expected UUID, the next request reads the node state on host before a token goes there."""
        self.base = base_url(host, self.params["api_port"])
        self.host, self.host_option = host, option
        if self.expected_uuid:
            self._guarded = False
            self._login_sent = False  # so a refusal at host says, as a first request's does, that nothing was sent there

    def get(self, route, **kw):
        return self.request("GET", route, **kw)

    def post(self, route, **kw):
        return self.request("POST", route, **kw)

    def put(self, route, **kw):
        return self.request("PUT", route, **kw)

    def patch(self, route, **kw):
        return self.request("PATCH", route, **kw)

    def delete(self, route, **kw):
        return self.request("DELETE", route, **kw)

    def get_or_none(self, route, **kw):
        """None when the object is missing; a missing route still raises, and so does a 404 without Qumulo Core's error
        class, which request() raises as QumuloNotReady."""
        try:
            return self.get(route, **kw)
        except QumuloApiError as e:
            if e.status == 404 and not e.is_("http_not_found_error"):
                return None
            raise

    def node_state(self, retry_timeout=None):
        """(cluster_id, state) from GET /v1/node/state, which needs no login; cluster_id is "" on an UNCONFIGURED node."""
        live = self.request("GET", NODE_STATE, auth=False, retry_timeout=retry_timeout).data
        if not isinstance(live, dict) or not isinstance(live.get("cluster_id"), str):
            raise QumuloError(f"unexpected node-state response from {self.base}: {live!r}")
        return live["cluster_id"], live.get("state", "unknown")

    def request(self, method, route, *, params=None, query=None, body=None, raw=None, if_match=None, auth=True, accept=JSON, retry_timeout=None, timeout=None):
        """route is a Route, or a path the server returned (paging.next), which is sent verbatim with GET only.

        body is sent as JSON; raw, bytes such as a file a route takes as it is, is sent as application/octet-stream.

        The server answers 406 when a route does not offer the Accept type. With an accept other than JSON,
        a successful response's data is its body as text. retry_timeout overrides the connection option for
        this request, so that a caller polling against its own deadline is not held for the whole retry_timeout. It
        bounds the whole request: the identity read and the login it makes first are given its RetryLimit as their
        retry_timeout, so they share it with the request itself, and each is still sent once when the time is up.
        timeout overrides request_timeout for this request only, for a request the server answers only after long work.
        """
        if isinstance(route, str):
            if params or query:
                raise ValueError(f"params and query apply to a Route, not to the server-returned path {route}")
            route, path = Route(route, ("GET",)), route
        else:
            path = route.url(params, query)
        if method not in route.methods:
            raise ValueError(f"{method} is not declared for {route.path}")
        if raw is not None and body is not None:
            raise ValueError(f"{method} {route.path}: send raw or body, not both")
        data, content_type = (raw, OCTET_STREAM) if raw is not None else (None if body is None else json.dumps(body).encode(), JSON)
        limit = retry_timeout
        if not isinstance(limit, RetryLimit):
            seconds = self.params["retry_timeout"] if retry_timeout is None else retry_timeout
            limit = RetryLimit(seconds, self.clock() + seconds)
        for attempt in (1, 2):
            headers = {"Accept": accept}
            if data is not None:
                headers["Content-Type"] = content_type
            if if_match is not None:
                headers["If-Match"] = if_match
            if auth:
                self._guard(limit)
                headers["Authorization"] = "Bearer " + self._bearer(limit)
            status, response_headers, response_body = self._send(method, path, data, headers, method in route.replay, limit, timeout)
            if status == 401 and auth and attempt == 1 and not self._uses_token:
                self._token = None  # session tokens expire: log in again, once
                continue
            break
        if status < 300 and accept == JSON and response_body:
            try:
                return Response(status, json.loads(response_body), response_headers.get("etag"))
            except ValueError:
                # Not shown: a page can be long, and a login's answer could hold a secret.
                raise QumuloNotReady(
                    f"{method} {path} failed: HTTP {status} with a body that is not JSON, not shown ({NOT_CORE_AT.format(option=self.host_option)})"
                ) from None
        payload = _decode(response_body) if accept == JSON or status >= 300 else response_body.decode(errors="replace")
        if status >= 300:
            hint = self._hint(status, response_headers, credentials=auth or route is LOGIN)
            if status == 404 and not (isinstance(payload, dict) and payload.get("error_class")):
                # Not the object's or the route's 404, so no caller may read it as one; nothing of its body is shown.
                raise QumuloNotReady(f"{method} {path} failed: HTTP 404 with no error class ({NOT_CORE_AT.format(option=self.host_option)})")
            raise QumuloApiError(method, path, status, payload, hint=hint, urls=self.redact_urls)
        return Response(status, payload, response_headers.get("etag"))

    def paginate(self, route, items_key, *, params=None, query=None, limit=1000, empty_page_ends=True):
        """All items of a paged list, as iterate() reads them."""
        return list(self.iterate(route, items_key, params=params, query=query, limit=limit, empty_page_ends=empty_page_ends))

    def iterate(self, route, items_key, *, params=None, query=None, limit=1000, empty_page_ends=True):
        """The items of a paged list, one page read at a time, so a caller that stops early reads no further page.

        Stops on an empty next (some lists end with "") or, unless empty_page_ends is False, an empty page; fails on a
        repeated cursor. A list that stops a page after visiting a number of records, as a Frozen job list does, can
        answer an empty page that is not the last, so its reader passes False.
        """
        url, seen = route.url(params, {**(query or {}), "limit": limit}), set()
        while url:
            if url in seen:
                raise QumuloError(f"pagination loop at {url}")
            seen.add(url)
            page = self.get(url).data
            batch = page.get(items_key) or []
            if not batch and empty_page_ends:
                break
            yield from batch
            url = (page.get("paging") or {}).get("next")

    def read_modify_write(self, route, build, *, method, params=None, first=None, missing_route_is_deleted=False):
        """GET, then write build(current data) with If-Match per route.etag; build returns None when nothing changes.

        first is a Response the caller already read. A 412 re-reads and rebuilds, write_attempts(route) in all. A read
        answered with the 404 of a missing object (missing_object) raises QumuloDeleted, and a write answered with one
        follows deleted_on_404.
        """

        retries = write_attempts(route) - 1
        current = first
        while True:
            current = current or self.read_existing(route, params=params, missing_route_is_deleted=missing_route_is_deleted)
            body = build(current.data)
            if body is None:
                return None
            if_match = None if route.etag == "omit" else current.etag
            try:
                with self.deleted_on_404(route, params=params, missing_route_is_deleted=missing_route_is_deleted):
                    return self.request(method, route, params=params, body=body, if_match=if_match)
            except QumuloApiError as e:
                if e.status != 412 or retries == 0:
                    raise
            retries -= 1
            current = None
            self.sleep(0.5)

    def delete_if_match(self, route, check, *, params, first, missing_route_is_deleted=False):
        """DELETE with If-Match of the ETag of first, a Response the caller read and checked.

        A 412 reads the object again by route and calls check(data) on that read, which raises to refuse the delete, then
        deletes again with the new ETag: write_attempts(route) in all. A re-read answered with the 404 of a missing object
        (missing_object, with missing_route_is_deleted) raises QumuloDeleted. The DELETE's own errors, a 404 too, pass to
        the caller as they are.
        """
        retries = write_attempts(route) - 1
        current = first
        while True:
            try:
                return self.delete(route, params=params, if_match=current.etag)
            except QumuloApiError as e:
                if e.status != 412 or retries == 0:
                    raise
            retries -= 1
            self.sleep(0.5)
            current = self.read_existing(route, params=params, missing_route_is_deleted=missing_route_is_deleted)
            check(current.data)

    def read_existing(self, route, *, params=None, missing_route_is_deleted=False):
        """GET route; QumuloDeleted when it answers the 404 of a missing object (missing_object says which)."""
        try:
            return self.get(route, params=params)
        except QumuloApiError as e:
            if missing_object(e, missing_route_is_deleted):
                raise QumuloDeleted.of(e) from None
            raise

    @contextmanager
    def deleted_on_404(self, route, *, params=None, missing_route_is_deleted=False):
        """A write in the block answered with the 404 of a missing object reads route again: QumuloDeleted when the
        object is gone, else the write's own 404, which then names another object the write refers to. A re-read that
        fails another way, such as a 403 or a cluster that stops answering, tells nothing about the object, so the
        write's own 404 stands then too."""
        try:
            yield
        except QumuloApiError as e:
            if not missing_object(e, missing_route_is_deleted):
                raise
            try:
                self.read_existing(route, params=params, missing_route_is_deleted=missing_route_is_deleted)
            except QumuloDeleted:
                raise
            except QumuloError:
                pass
            raise

    def _hint(self, status, response_headers, credentials):
        """The hint for a request answered with status. A request sent without credentials, such as the node-state read,
        gets no status hint: its refusal is of neither a login nor a privilege, and it sends no If-Match."""
        if 300 <= status < 400:
            location = redact_text(response_headers.get("location", "an unnamed location"), *self.redact_urls)
            return f"redirected to {location}; set {self.host_option} to the address that serves the REST API"
        if not credentials:
            return None
        if status == 401 and self._uses_token:
            return "api_token was rejected; access tokens are bound to one cluster and do not survive a rebuild"
        if status == 401:
            return "check api_username and api_password"
        return STATUS_HINTS.get(status)

    def _send(self, method, path, data, headers, replayable, limit, timeout=None):
        """Send until an answer that is not to be retried, or until limit's deadline, which the request may have begun
        spending on its identity read and login. Each request is sent at least once."""
        deadline = limit.deadline
        delay = 1.0
        while True:
            try:
                sent = (method, self.base + path, data, headers)
                status, response_headers, raw = self._transport(*sent) if timeout is None else self._transport(*sent, timeout=timeout)
            except (OSError, HTTPException) as e:
                reason = getattr(e, "reason", e)  # URLError wraps the socket error
                if isinstance(reason, ssl.SSLCertVerificationError):
                    raise QumuloError(
                        f"{self.base}: TLS certificate verification failed ({reason}); set ca_path to the cluster's CA, "
                        "or validate_certs: false for a lab cluster"
                    ) from None
                if isinstance(reason, socket.gaierror) and reason.errno == socket.EAI_AGAIN:
                    # The controller's resolver failed for now, so a wait polls on, and the failover does not take the
                    # cluster for down.
                    raise QumuloNotReady(f"{self.base}: {self.host} did not resolve for now ({reason}); check {self.host_option} if it goes on") from None
                if isinstance(reason, socket.gaierror):
                    raise QumuloError(f"{self.base}: cannot resolve {self.host} ({reason}); check {self.host_option}") from None
                if not replayable and not _refused(reason):
                    raise QumuloMaybeApplied(
                        f"{method} {path}: the connection was lost after the request was sent; the change may or may not have been applied"
                    ) from None
                if self.clock() >= deadline:
                    # A wait's poll is sent with retry_timeout 0, and "(0s)" would read as a retry_timeout to raise.
                    named = f" at the end of its retry limit ({limit.seconds:.0f}s)" if round(limit.seconds) > 0 else ""
                    raise QumuloUnreachable(f"{self.base} unreachable{named}: {reason}") from None
            else:
                if not replayable and status in FORWARDING_STATUS:
                    raise QumuloMaybeApplied(f"{method} {path}: HTTP {status} from a gateway; the change may or may not have been applied")
                if not replayable or status not in RETRYABLE_STATUS or self.clock() >= deadline:
                    return status, response_headers, raw
            self.sleep(max(0.0, min(delay, MAX_BACKOFF, deadline - self.clock())))
            delay *= 2

    def _guard(self, limit):
        """Before the first credentials leave this process, and with an expected UUID again after each move_to: warn when
        no expected UUID is set, or check that the address of a token held, an access token or a session token kept across
        a move_to, is the expected cluster. A password goes out only through _bearer, which checks before each login.

        limit is the request's RetryLimit, so a caller's deadline also bounds the read.
        """
        if self._guarded:
            return
        if not self.expected_uuid:
            # Warned here, not when the client is made, so that a module that never logs in does not warn.
            self.warnings.append(
                "identity guard disabled: expected_cluster_uuid is empty; credentials, and a login again after a 401, go to whatever cluster answers"
            )
        elif self._token is not None:
            self._check_identity(limit)
        self._guarded = True

    def _check_identity(self, limit):
        """Fail unless GET /v1/node/state shows that api_host is the cluster expected_uuid names; an UNCONFIGURED node
        reports an empty cluster_id, which never matches.

        A read that got no answer is QumuloUnreachable. A read answered 401, 403 or 407 is a plain QumuloError with its
        status: the route needs no login, so the answer is that of a proxy or a load balancer that wants its own
        authentication, which polling cannot clear. A read answered with any other status is QumuloNotReady, as while a
        node restarts, so a wait polls on; every release serves the route, so its 404 is a gateway's. It carries no
        cluster_unanswered, which replication_failover takes for a source that is gone, and keeps only a 5xx status
        (_guard_details), so that no caller takes a 4xx for the request's own refusal. A 2xx answer that is not JSON is not
        ready too (request() raises it so); JSON that is not a node state is a plain QumuloError.
        """
        again = self._login_sent
        then = "the password was not sent again" if again else "no credentials were sent"
        failed = f"identity guard: cannot read the node state of {self.base}"
        try:
            live_id, state = self.node_state(limit)
        except QumuloNotReady as e:  # before its base class, so that it gains no cluster_unanswered
            raise QumuloNotReady(f"{failed} ({e}); {then}", **e.details) from None
        except QumuloUnreachable as e:
            raise QumuloUnreachable(f"identity guard: {e}; {then}") from None
        except QumuloApiError as e:
            if e.status in IDENTITY_READ_REFUSALS:
                # Not a QumuloApiError, which a caller could take for the request's own refusal.
                refused = f"Qumulo Core serves this read without a login, so something in front of {self.host_option}, such as a proxy, refused it"
                raise QumuloError(f"{failed} ({e}); {refused}; {then}", **e.details) from None
            raise QumuloNotReady(f"{failed} ({e}); {then}", **_guard_details(e)) from None
        except QumuloError as e:
            raise QumuloError(f"identity guard: {e}; {then}") from None
        if live_id.lower() != self.expected_uuid.lower():
            raise QumuloError(
                f"identity guard: {self.base} {'is now' if again else 'is'} cluster '{live_id or 'UNCONFIGURED'}' (state {state}), "
                f"expected '{self.expected_uuid}'; {then}",
                live_cluster_uuid=live_id,
                expected_cluster_uuid=self.expected_uuid,
            )

    def _bearer(self, limit):
        """The session token, logging in when there is none: at first, after a 401, and after a login that got none.

        With an expected UUID, each such login reads the node state first, as a wait may try again much later, when
        api_host may answer for another cluster. The read covers the login it precedes, and the resends _send makes of
        that login until the request's RetryLimit, limit, runs out; it is not read again between them.
        """
        if self._token is None:
            if self.expected_uuid:
                self._check_identity(limit)
            self._login_sent = True
            credentials = {"username": self.params["api_username"], "password": self.params["api_password"]}
            try:
                answer = self.request("POST", LOGIN, body=credentials, auth=False, retry_timeout=limit)
            except QumuloApiError as e:
                raise _login_failure(e) from None
            token = answer.data.get("bearer_token") if isinstance(answer.data, dict) else None
            if not isinstance(token, str) or not token:
                raise QumuloError(
                    f"POST {LOGIN.path} failed: its HTTP {answer.status} answer holds no session token; the answer is not shown, as it could hold a secret"
                )
            self._token = token
            register_secret(self._token)
        return self._token


def _login_failure(error):
    """A refused login, sent inside the request that needed a session, as an error no caller can take for that request's
    own answer, as get_or_none would take a 404 for a missing object.

    A 404 or a 5xx is a starting node's, as while a node restarts: QumuloNotReady, which a wait polls past, with the
    details of a failed identity read. Only Qumulo Core's own 404 comes here: request() raises one without its error class
    as not ready itself. Any other status, such as a 401 to a wrong password, is a plain QumuloError with the message and
    details it had.
    """
    if error.status == 404 or error.status >= 500:
        # Without the error class's hint: every release serves the login, so a missing-route hint would mislead.
        answer = f"POST {LOGIN.path} failed: HTTP {error.status} {error.error_class}: {error.description}"
        return QumuloNotReady(answer, **_guard_details(error))
    return QumuloError(str(error), **error.details)


def _refused(reason):
    """A refused connection is the one failure that proves nothing was sent, so any method may be resent after it."""
    return isinstance(reason, ConnectionRefusedError) or (isinstance(reason, OSError) and reason.errno == errno.ECONNREFUSED)


def _decode(raw):
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError:  # a proxy's HTML error page, for example
        return raw.decode(errors="replace")
