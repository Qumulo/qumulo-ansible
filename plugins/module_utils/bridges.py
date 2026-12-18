# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The bridges area: object portal bridges and Frozen bridges, their jobs and their deletes.

No bridge request or response carries a credential, and nothing a later release adds to a response may reach a result or
a diff, so every result is built from a fixed list of keys and never by copying a response.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import ClassVar
from urllib.parse import unquote

from ansible_collections.qumulo.cluster.plugins.module_utils.client import QumuloApiError, QumuloError, QumuloMaybeApplied, Route, after_writes, reading_back
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import OBJECT_BACKED, PROTECTION, get_offered
from ansible_collections.qumulo.cluster.plugins.module_utils.common import SubsetUnavailable
from ansible_collections.qumulo.cluster.plugins.module_utils.files import (
    AGGREGATES,
    ENTRIES,
    FIND_FILES_MISSES,
    attributes,
    canonical_path,
    inside,
    parent,
    require_directory,
)
from ansible_collections.qumulo.cluster.plugins.module_utils.resource import Action, Current, Resource, note_reconciled
from ansible_collections.qumulo.cluster.plugins.module_utils.version import GATES, cluster_version, require, supports

NO_ETAG = "no bridge or Frozen GET is known to answer an ETag"
# The list is unpaged and holds every bridge, Frozen ones included. Each POST picks a new filesystem UUID, and its commit
# ends the quorum.
BRIDGES = Route("/v1/object-portal/bridges/", ("GET", "POST"), etag="omit", why=NO_ETAG)
# Sent with force only by frozen_bridge under allow_data_loss; force skips only a Frozen bridge's holds.
BRIDGE = Route("/v1/object-portal/bridges/{filesystem_uuid}", ("DELETE",), etag="omit", why=NO_ETAG)
AVAILABILITY = Route("/v1/object-portal/bridge-availability", ("GET",), etag="omit", why=NO_ETAG)
# The refresh runs inside the request; its 503 means the bucket refused, which a replay would resend until retry_timeout.
REFRESH = Route("/v1/object-portal/refresh", ("POST",), etag="omit", why=NO_ETAG)
FROZEN_BRIDGES = Route("/v1/frozen/bridges/", ("GET", "POST"), etag="omit", why=NO_ETAG)
FROZEN_BRIDGE = Route("/v1/frozen/bridges/{filesystem_uuid}", ("DELETE",), etag="omit", why=NO_ETAG)
# Each POST starts a new job or Frozen delete; a repeated DELETE of one answers 404.
FROZEN_JOBS = Route("/v1/frozen/bridges/{filesystem_uuid}/jobs/", ("GET", "POST"), etag="omit", why=NO_ETAG)
FROZEN_JOB = Route("/v1/frozen/bridges/{filesystem_uuid}/jobs/{id}", ("GET", "DELETE"), etag="omit", why=NO_ETAG)
CANCEL_WHY = f"{NO_ETAG}; canceling a CANCELED job or Frozen delete succeeds, so a cancel is safe to send again"
FROZEN_JOB_CANCEL = Route("/v1/frozen/bridges/{filesystem_uuid}/jobs/{id}/cancel", ("POST",), etag="omit", replay=frozenset({"POST"}), why=CANCEL_WHY)
FROZEN_DELETES = Route("/v1/frozen/bridges/{filesystem_uuid}/deletes/", ("GET", "POST"), etag="omit", why=NO_ETAG)
FROZEN_DELETE = Route("/v1/frozen/bridges/{filesystem_uuid}/deletes/{id}", ("GET", "DELETE"), etag="omit", why=NO_ETAG)
FROZEN_DELETE_CANCEL = Route("/v1/frozen/bridges/{filesystem_uuid}/deletes/{id}/cancel", ("POST",), etag="omit", replay=frozenset({"POST"}), why=CANCEL_WHY)

# Qumulo Core refuses a limit above 100 on the job and delete lists.
PAGE_LIMIT = 100

# A create, a bridge's delete and a refresh run inside their request, and a create or a delete pauses file access across
# the cluster, so each is sent with at least this request timeout.
LONG_REQUEST_SECONDS = 300
# How often a read-back after a lost write reads the list again.
READ_BACK_SECONDS = 5
# Qumulo Core's provisioning answer, after which a create is sent again: the first wait, which doubles up to the last.
PROVISIONING_FIRST_WAIT = 5
PROVISIONING_LONGEST_WAIT = 30
# A create that did not commit and may succeed when sent again (fs/bridge/api/object_bridges_impl.h): Qumulo Core answers
# it when the cluster's storage for bridges is not ready yet, and when an AWS Frozen create ran out of time.
PROVISIONING_IN_PROGRESS = "object_bridges_api_provisioning_in_progress_error"
# The object portal routes' answer for no such bridge; the Frozen routes answer their own class.
BRIDGE_NOT_FOUND = "object_bridges_api_not_found_error"
# The misses of a path's attributes read: nothing at the path, or a path through a file.
PATH_MISSES = frozenset({"fs_no_such_entry_error", "fs_no_such_path_error"})
# The aggregates read of a path alone, a file's as a folder's. Qumulo Core reads the parameter only by this name; without
# it the read lists the path's entries, which a file answers with 400 fs_not_a_directory_error.
AGGREGATES_OF_PATH_ALONE = {"max-entries": 0}

AWS, AZURE = "AWS", "AZURE"
FROZEN = "FROZEN"
AWS_HOST_SUFFIX = ".amazonaws.com"
AZURE_HOST_SUFFIXES = (".windows.net", ".azure.net", ".usgovcloudapi.net", ".microsoftazure.de")

# Qumulo Core's patterns (object/types/bucket_uri.c), matched against a URI whose scheme and host are lower-cased. The
# virtual-hosted one also takes the form without the host's slash and the form with a path after it, as a sent URI may.
AWS_VIRTUAL_HOSTED = re.compile(r"^https://([^.:/]+)\.s3\.([^.]+)\.amazonaws\.com(?:/(.*))?$")
AWS_PATH_STYLE = re.compile(r"^https://s3\.([^.]+)\.amazonaws\.com/([^/]+)(/.*)?$")
AZURE_CONTAINER = re.compile(r"^https://([^:/]+)(?::(\d+))?/?(?:([^/]+)(/.*)?)?$")
SQS_QUEUE = re.compile(r"^https://sqs\.([^.]+)\.amazonaws\.com/", re.IGNORECASE)


def lower_scheme_and_host(uri):
    """uri with everything before its third slash lower-cased, as Qumulo Core folds a sent https URI; any other URI, such
    as a memory:// store's, as given."""
    if not uri.lower().startswith("https://"):
        return uri
    end = uri.find("/", len("https://"))
    return uri.lower() if end < 0 else uri[:end].lower() + uri[end:]


def fold_bucket_uri(uri):
    """The form a stored and a declared bucket_uri are compared in: scheme and host lower-cased, one trailing slash dropped,
    the path's case kept. Qumulo Core stores a virtual-hosted AWS URI with its slash; dropping one on both sides makes a
    task that leaves it out match, and require_bucket_only keeps any other form from reaching the comparison with one."""
    folded = lower_scheme_and_host(uri)
    return folded.removesuffix("/")


def uri_to_send(uri):
    """uri as a create sends it: a virtual-hosted AWS URI with the slash 7.11.0 needs and 7.11.1 adds, added to the URI as
    declared; any other as given."""
    match = AWS_VIRTUAL_HOSTED.match(lower_scheme_and_host(uri))
    return uri + "/" if match and match.group(3) is None else uri


def refuse_credential_parts(uri):
    """Refuse, without quoting it, a URI with a query, fragment or user name, which can carry a credential, as Qumulo Core
    refuses one."""
    if any(mark in uri for mark in "?#@"):
        raise QumuloError("bucket_uri has a query, fragment or user name, which can carry a credential; give the bucket's URI without it")


def _host(uri):
    """The host of an https URI, lower-cased and without its port; None for any other URI."""
    folded = lower_scheme_and_host(uri)
    if not folded.startswith("https://"):
        return None
    return folded[len("https://") :].partition("/")[0].partition(":")[0]


def _azure_host(host):
    """host as Qumulo Core reads an Azure URI's host, through a URL parser that folds its percent-encoding and case."""
    return unquote(host).lower()


def provider_of(uri):
    """AWS, AZURE, or None for a store neither is, for which no provider rule applies."""
    host = _host(uri)
    if host is None:
        return None
    if host.endswith(AWS_HOST_SUFFIX):
        return AWS
    if _azure_host(host).endswith(AZURE_HOST_SUFFIXES):
        return AZURE
    return None


def bucket_identity(uri):
    """The bucket as Qumulo Core identifies it (object/types/external_bucket.c): on AWS its name alone, whatever form and
    region's endpoint name it; on Azure the storage account's host, with a port other than 443, and the container; None
    for any other store, or a URI of neither form."""
    folded = lower_scheme_and_host(uri)
    provider = provider_of(uri)
    if provider == AWS:
        virtual = AWS_VIRTUAL_HOSTED.match(folded)
        if virtual:
            return (AWS, virtual.group(1))
        path_style = AWS_PATH_STYLE.match(folded)
        return (AWS, path_style.group(2)) if path_style else None
    if provider == AZURE:
        match = AZURE_CONTAINER.match(folded)
        if not match or not match.group(3):
            return None
        port = match.group(2)
        # As Qumulo Core reads it: no port, or one that reads 443 without its leading zeros, is the default.
        default_port = not port or port.lstrip("0") == "443"
        authority = _azure_host(match.group(1)) + ("" if default_port else f":{port}")
        return (AZURE, authority, match.group(3))
    return None


def prefixes_overlap(a, b):
    """Whether two bridges' key prefixes overlap, None being the whole bucket, as a Frozen bridge's always is."""
    return a is None or b is None or a.startswith(b) or b.startswith(a)


def _trailing_path(uri):
    """What follows the bucket in an AWS or Azure URI, as Qumulo Core reads it: "/" for a lone slash after an Azure
    container or a path-style bucket, a virtual-hosted host's slash not counted; "" for none, or another store."""
    folded = lower_scheme_and_host(uri)
    provider = provider_of(uri)
    if provider == AWS:
        virtual = AWS_VIRTUAL_HOSTED.match(folded)
        if virtual:
            return "/" + virtual.group(3) if virtual.group(3) else ""
        path_style = AWS_PATH_STYLE.match(folded)
        return (path_style.group(3) or "") if path_style else ""
    if provider == AZURE:
        match = AZURE_CONTAINER.match(folded)
        return (match.group(4) or "") if match and match.group(3) else ""
    return ""


def require_bucket_only(uri, frozen=False):
    """Refuse a URI with anything after its bucket, as Qumulo Core does, quoting it with its scheme and host lower-cased
    as Core does. frozen gives Core's words for a Frozen bridge, which covers its whole bucket and takes no key prefix."""
    path = _trailing_path(uri)
    if not path:
        return
    shown = lower_scheme_and_host(uri)
    if frozen:
        raise QumuloError(f"bucket_uri '{shown}' must name only the bucket, since a Frozen bridge covers its whole bucket")
    if path == "/":
        raise QumuloError(f"bucket_uri '{shown}' must name only the bucket; remove the trailing '/'")
    raise QumuloError(f"bucket_uri '{shown}' must name only the bucket; put '{path}' in key_prefix")


def _aws_region(uri):
    folded = lower_scheme_and_host(uri)
    virtual = AWS_VIRTUAL_HOSTED.match(folded)
    if virtual:
        return virtual.group(2)
    path_style = AWS_PATH_STYLE.match(folded)
    return path_style.group(1) if path_style else None


def require_queue_in_bucket_region(uri, queue_url):
    """Refuse a queue in another region than the bucket's, as Qumulo Core does; a URL whose region is not known passes."""
    queue = SQS_QUEUE.match(queue_url)
    bucket_region = _aws_region(uri)
    if queue and bucket_region and queue.group(1).lower() != bucket_region:
        raise QumuloError(
            f"notification_queue_url is in region {queue.group(1).lower()}, but bucket_uri is in region {bucket_region}; "
            "SQS delivers a bucket's events only to a queue in the bucket's region"
        )


def require_known_store(client, uri):
    """Before 7.11.1, refuse a store that is neither AWS nor Azure: 7.11.0 stores a READ_ONLY bridge over an S3-compatible
    endpoint without a credential, or over a memory:// store, and the cluster can then start no quorum to delete it."""
    if provider_of(uri) is None and not supports(client, "bridges.store_check"):
        raise QumuloError("bucket_uri names neither an AWS S3 bucket nor an Azure Blob container; before 7.11.1 this collection sends only those")


def require_can_create(client, provider, kind):
    """The checks on the way to a create of a kind (READ_ONLY, READ_WRITE_EXPORT or FROZEN) over a provider's bucket: the
    cluster is object-backed, and from 7.11.1, for an AWS bucket only, its license permits the kind. On 7.11.0 and for
    every Azure container the license is Qumulo Core's to refuse, since a cluster Qumulo set up lifts it for its own vault."""
    host = client.params["api_host"]
    kind_of_protection = (client.get(PROTECTION).data or {}).get("protection_system_type")
    if kind_of_protection not in OBJECT_BACKED:
        raise QumuloError(
            f"{host} cannot hold bridges: Qumulo Core holds them only on an object-backed cluster, such as Cloud Native Qumulo, "
            f"and its protection system is {kind_of_protection}"
        )
    if provider != AWS or not supports(client, "bridges.availability"):
        return
    level = client.get(AVAILABILITY).data.get("level")
    if kind == FROZEN:
        if level != "READ_WRITE":
            raise QumuloError(f"a Frozen bridge on AWS needs a license that permits READ_WRITE bridges; the license of {host} permits {level}")
    elif level == "OFF":
        raise QumuloError(f"the license of {host} does not include bridges (bridge availability reads OFF); Qumulo adds them on request")
    elif level == "READ_ONLY" and kind == "READ_WRITE_EXPORT":
        raise QumuloError(f"the license of {host} permits only READ_ONLY bridges")


def _count(value):
    """A u64 as an integer; Qumulo Core writes some as strings."""
    return None if value in (None, "") else int(value)


def _cluster_path(mount_path, bridge_path):
    """A bridge-relative path, "/" being the bridge itself, as a cluster path."""
    return mount_path if bridge_path in (None, "", "/") else mount_path.rstrip("/") + bridge_path


def _paths(record, mount_path):
    """The cluster paths of a job's or a Frozen delete's subtree or files."""
    found = [record["subtree"]] if record.get("subtree") is not None else list(record.get("files") or [])
    return [_cluster_path(mount_path, path) for path in found]


def bridge_options(entry):
    """A bridge in object_portal_bridge's option shape."""
    return {
        "mount_path": entry.get("mount_path"),
        "bucket_uri": entry.get("bucket_uri"),
        "key_prefix": entry.get("key_prefix"),
        "delimiter": entry.get("delimiter"),
        "protocol_access": entry.get("protocol_access"),
        "metadata_import": entry.get("metadata_import"),
        "key_vault_hostname": entry.get("key_vault_hostname"),
        "notification_queue_url": entry.get("notification_queue_url"),
        "filesystem_uuid": entry.get("filesystem_uuid"),
    }


def frozen_options(frozen, portal):
    """A Frozen bridge in frozen_bridge's option shape, from its Frozen list entry and its object portal list entry, which
    alone holds its bucket and queue."""
    return {
        "mount_path": frozen.get("mount_path"),
        "allow_archived_metadata_changes": frozen.get("allow_archived_metadata_changes"),
        "provider": frozen.get("provider"),
        "bucket_uri": portal.get("bucket_uri"),
        "notification_queue_url": portal.get("notification_queue_url"),
        "archive_class": frozen.get("archive_class"),
        "restore_days_max": _count(frozen.get("restore_days_max")),
        "filesystem_uuid": frozen.get("filesystem_uuid"),
    }


JOB_COUNTS = ("files_started", "bytes_started", "files_done", "bytes_done", "files_deleted", "bytes_deleted")
JOB_SKIPS = ("symlinks", "busy", "already_frozen", "not_frozen", "key_too_long", "key_holds_archive", "changed_while_archived", "key_holds_online_object")
ESTIMATE = ("files", "cluster_bytes", "bucket_bytes")
# Qumulo Core asks a reader to take a reason it does not know as OTHER, since a later release can add reasons.
FAILURE_REASONS = frozenset({"OTHER", "CAPACITY_UNAVAILABLE"})


def job_options(job, mount_path):
    """A freeze or thaw job of the Frozen bridge at mount_path in frozen_job's shape."""
    estimate, reason = job.get("estimate"), job.get("failure_reason")
    return {
        "mount_path": mount_path,
        "id": str(job.get("id")),
        "kind": job.get("kind"),
        "paths": _paths(job, mount_path),
        "exclude": [_cluster_path(mount_path, path) for path in job.get("exclude") or []],
        "state": job.get("state"),
        "priority": job.get("priority"),
        "tier": job.get("tier"),
        "restore_days": _count(job.get("restore_days")),
        "all_files_started": job.get("all_files_started"),
        "estimate": None if estimate is None else {key: _count(estimate.get(key)) for key in ESTIMATE},
        "counts": {key: _count((job.get("counts") or {}).get(key)) for key in JOB_COUNTS},
        "skipped": {key: _count((job.get("skipped") or {}).get(key)) for key in JOB_SKIPS},
        "failure_message": job.get("failure_message"),
        "failure_reason": None if reason is None else (reason if reason in FAILURE_REASONS else "OTHER"),
        "start_time": job.get("start_time"),
        "end_time": job.get("end_time"),
        "copies_readable_until": job.get("copies_readable_until"),
    }


def delete_options(delete, mount_path):
    """A Frozen delete of the Frozen bridge at mount_path in frozen_delete's shape."""
    return {
        "mount_path": mount_path,
        "id": str(delete.get("id")),
        "paths": _paths(delete, mount_path),
        "state": delete.get("state"),
        "failure_message": delete.get("failure_message"),
        "start_time": delete.get("start_time"),
        "end_time": delete.get("end_time"),
        "files_deleted": _count(delete.get("files_deleted")),
        "bytes_deleted": _count(delete.get("bytes_deleted")),
    }


def _require_bridges_readable(client):
    """Below the support floor every bridge_info subset is unavailable, and the module still succeeds."""
    if not supports(client, "bridges"):
        since = ".".join(str(part) for part in GATES["bridges"].since)
        raise SubsetUnavailable(f"reading bridges requires Qumulo Core {since} or later; {client.params['api_host']} runs {cluster_version(client)}")


def object_portal_entries(client):
    """Every bridge, Frozen ones included, as GET /v1/object-portal/bridges/ lists them, read once per module run."""
    if "bridges.object_portal" not in client.memo:
        client.memo["bridges.object_portal"] = client.get(BRIDGES).data.get("entries") or []
    return client.memo["bridges.object_portal"]


def frozen_entries(client):
    """Every Frozen bridge, as GET /v1/frozen/bridges/ lists them, read once per module run."""
    if "bridges.frozen" not in client.memo:
        client.memo["bridges.frozen"] = client.get(FROZEN_BRIDGES).data.get("entries") or []
    return client.memo["bridges.frozen"]


def _by_mount_path(found):
    return sorted(found, key=lambda bridge: bridge["mount_path"])


def _object_portal_bridges(client):
    _require_bridges_readable(client)
    return {"object_portal_bridges": _by_mount_path(bridge_options(entry) for entry in object_portal_entries(client) if entry.get("protocol_access") != FROZEN)}


def _frozen_bridges(client):
    _require_bridges_readable(client)
    frozen = frozen_entries(client)
    portal = {entry.get("filesystem_uuid"): entry for entry in object_portal_entries(client)}
    # A Frozen bridge the object portal list no longer holds was deleted between the two reads.
    found = (frozen_options(entry, portal[entry.get("filesystem_uuid")]) for entry in frozen if entry.get("filesystem_uuid") in portal)
    return {"frozen_bridges": _by_mount_path(found)}


def _availability(client):
    _require_bridges_readable(client)
    data = get_offered(client, AVAILABILITY)
    return {"availability": {"level": data.get("level"), "frozen": data.get("frozen")}}


def _records(client, routes, normalize, mount_path, record_id):
    """The jobs or the Frozen deletes of every Frozen bridge, or of the one at mount_path, sorted by path, then by ID as a
    number; with record_id, only the one of that ID. routes is the list route and the route of one record."""
    wanted = None if mount_path is None else canonical_path(mount_path, "mount_path")
    list_route, one_route = routes
    found = []
    for bridge in frozen_entries(client):
        if wanted is not None and bridge.get("mount_path") != wanted:
            continue
        params = {"filesystem_uuid": bridge.get("filesystem_uuid")}
        try:
            if record_id is None:
                records = client.paginate(list_route, "entries", params=params, limit=PAGE_LIMIT, empty_page_ends=False)
            else:
                records = [client.get(one_route, params={**params, "id": record_id}).data]
        except QumuloApiError as e:
            # The bridge was deleted since the Frozen list was read, or it holds no record of that ID: jobs and deletes
            # take their IDs from one sequence, and each route answers only its own kind.
            if e.status == 404 and e.is_("frozen_api_not_found_error"):
                continue
            raise
        found += [normalize(record, bridge.get("mount_path")) for record in records]
    return sorted(found, key=lambda record: (record["mount_path"], int(record["id"])))


def bridge_info_subsets(mount_path=None, job_id=None):
    """bridge_info's subsets, the Frozen jobs and deletes limited to the Frozen bridge at mount_path and the ID job_id."""

    def frozen_jobs(client):
        _require_bridges_readable(client)
        return {"frozen_jobs": _records(client, (FROZEN_JOBS, FROZEN_JOB), job_options, mount_path, job_id)}

    def frozen_deletes(client):
        _require_bridges_readable(client)
        return {"frozen_deletes": _records(client, (FROZEN_DELETES, FROZEN_DELETE), delete_options, mount_path, job_id)}

    return {
        "object_portal_bridges": _object_portal_bridges,
        "frozen_bridges": _frozen_bridges,
        "availability": _availability,
        "frozen_jobs": frozen_jobs,
        "frozen_deletes": frozen_deletes,
    }


BRIDGE_INFO_SUBSETS = bridge_info_subsets()


# Writes


def long_timeout(client):
    """The request timeout of a create, a bridge's delete and a refresh: request_timeout, and never below
    LONG_REQUEST_SECONDS."""
    return max(client.params["request_timeout"], LONG_REQUEST_SECONDS)


def list_bridges(client):
    """Every bridge, Frozen ones included, read afresh: a writer reads the list again after its writes."""
    client.memo["bridges.object_portal"] = client.get(BRIDGES).data.get("entries") or []
    return client.memo["bridges.object_portal"]


def poll(client, read, window):
    """read()'s first answer that is not None, read every READ_BACK_SECONDS until window seconds from now end; None when it
    gives none by then."""
    deadline = client.clock() + window
    while True:
        found = read()
        if found is not None or client.clock() >= deadline:
            return found
        client.sleep(min(READ_BACK_SECONDS, deadline - client.clock()))


def poll_after_lost(client, lost, read):
    """poll() for retry_timeout from now, after lost, a write whose answer was lost: a read that fails fails the task as
    maybe applied. The window starts when the loss is detected, as the collection's other read-backs do."""
    with reading_back(lost):
        return poll(client, read, client.params["retry_timeout"])


class NotCommitted(QumuloError):
    """A create that Qumulo Core answered with PROVISIONING_IN_PROGRESS on its last send, which committed nothing; sends
    counts every send."""

    def __init__(self, msg, sends, **details):
        super().__init__(msg, **details)
        self.sends = sends


def send_create(client, route, body, held_back, most_sends=None):
    """POST body to route with the long request timeout. It is sent again only after Qumulo Core's answer that the create
    did not commit, a 503 PROVISIONING_IN_PROGRESS, after PROVISIONING_FIRST_WAIT seconds, doubling up to
    PROVISIONING_LONGEST_WAIT, until retry_timeout from the first send ends or most_sends sends were made, and only when
    held_back(), read after the wait and just before the resend, finds nothing in its way. Either end raises NotCommitted.

    held_back() reads the cluster: it raises to refuse the create, returns True when another client has made what the
    create would make, and False otherwise. Returns (the create's response or None when held_back() found it made, the
    number of sends). A lost answer raises QumuloMaybeApplied, its sends set to the number of sends, for the caller to read
    back: a create is never sent again after one.
    """
    retry_timeout = client.params["retry_timeout"]
    deadline = client.clock() + retry_timeout
    wait, sends = PROVISIONING_FIRST_WAIT, 0
    while True:
        sends += 1
        try:
            return client.post(route, body=body, timeout=long_timeout(client)), sends
        except QumuloMaybeApplied as lost:
            # Earlier sends committed nothing, but each may have done work Qumulo Core bills, as an AWS Frozen create's probe.
            lost.sends = sends
            raise
        except QumuloApiError as e:
            if e.status != 503 or not e.is_(PROVISIONING_IN_PROGRESS):
                raise
            if most_sends is not None and sends >= most_sends:
                raise NotCommitted(str(e), sends, **e.details) from None
            if client.clock() + wait > deadline:
                raise NotCommitted(f"{e}; retry_timeout ({retry_timeout}s) ended after {sends} send{'s' if sends > 1 else ''}", sends, **e.details) from None
        client.sleep(wait)
        wait = min(wait * 2, PROVISIONING_LONGEST_WAIT)
        if held_back():
            return None, sends


def _mount(entry):
    """A bridge's mount path as canonical_path writes a task's."""
    return (entry.get("mount_path") or "").rstrip("/") or "/"


def _prefix(entry):
    """A bridge's key prefix, None being the whole bucket, which a Frozen bridge always covers."""
    return None if entry.get("protocol_access") == FROZEN else entry.get("key_prefix")


def _shown(value):
    if value is None:
        return "(none)"
    return f"'{str(value).lower()}'" if isinstance(value, bool) else f"'{value}'"


PAUSED = "file access across the cluster paused while the bridge was deleted"


def _times(count):
    return f"{count} time{'s' if count > 1 else ''}"


class BridgeAtPath(Resource):
    """A bridge, by its mount path, as object_portal_bridge and frozen_bridge manage one. Every field is fixed at creation
    and no route changes one, so a difference is refused (G-BRIDGE-FIXED), and the bridge is never deleted and created
    again. A subclass names its compared FIELDS in option order and the FIXED clause its refusal ends with."""

    READ_ONLY = frozenset({"filesystem_uuid"})
    FIELDS: ClassVar[tuple[str, ...]] = ()
    FIXED = ""
    # What the notes say of Qumulo Core's answer that a create did not commit, and of the wait before the create is sent
    # again.
    NOT_COMMITTED = "Qumulo Core answered that it was still preparing storage for bridges"
    WAITED = "while the create waited for the cluster to prepare storage for bridges"
    # The most sends of one create in a task; None for as many as retry_timeout allows.
    most_sends = None

    def __init__(self, module, client):
        super().__init__(module, client)
        self.mount_path = canonical_path(self.params["mount_path"], "mount_path")
        self.entries = []
        self.checked = False
        self.delete_lost = False
        # A bridge at the path, in the option shape, that another client made while the create waited out the
        # provisioning answer.
        self.made_by_another = None

    def describe(self):
        return f"the bridge at {self.mount_path}"

    def same(self, key, a, b):
        if key == "bucket_uri" and a is not None and b is not None:
            return fold_bucket_uri(a) == fold_bucket_uri(b)
        return super().same(key, a, b)

    def before_for_diff(self, first):
        if self.made_by_another is not None:
            return self.made_by_another
        return super().before_for_diff(first)

    def settle(self, after):
        if self.made_by_another is not None:
            # Another client's bridge, which matches the task: as a bridge found at the first read, nothing to verify.
            return self.made_by_another
        observed = super().settle(after)
        if attributes(self.client, self.mount_path, PATH_MISSES) is None:
            raise QumuloError(f"{self.describe()} is listed, but no directory answers at {self.mount_path} yet")
        return observed

    def settle_absent(self):
        """After a lost delete, list until no bridge is at the path, for retry_timeout from the loss. A bridge still there
        then is for the read after it to report."""
        if not self.delete_lost:
            return
        window = self.client.params["retry_timeout"]
        if poll(self.client, lambda: True if self._at_path(list_bridges(self.client)) is None else None, window) is not None:
            self.deleted()

    def deleted(self):
        """Note what a delete that took effect did."""
        self.notes.append(PAUSED)

    # Hooks of the subclasses

    def options_of(self, found):
        """found, a bridge at the path in the object portal list, in the module's option shape; a refusal when that shape
        cannot be read. Called only for a bridge of the module's kind."""
        raise NotImplementedError

    def refuse_other_kind(self, found):
        """Refuse found, a bridge at the path in the object portal list, when the module does not manage its kind."""
        raise NotImplementedError

    def wanted(self):
        """The bridge the task declares, in the option shape, its bucket URI as given."""
        raise NotImplementedError

    def overlapping(self, entries):
        """The first bridge of entries at another path that the task's bucket would overlap, or None."""
        raise NotImplementedError

    def overlap(self, entry):
        """The refusal of a create that entry overlaps."""
        raise NotImplementedError

    def read_back_lost_create(self, lost):
        """After lost, a create whose answer was lost: list until a bridge is at the path, for retry_timeout from the
        loss, and fail as maybe applied when none appears. A bridge found is for the settle to compare."""
        if poll_after_lost(self.client, lost, lambda: self._at_path(list_bridges(self.client))) is None:
            raise QumuloError(
                f"the create's answer was lost and no bridge has appeared at {self.mount_path} within retry_timeout; Qumulo Core may "
                "still be creating it. Run the task again: it reads first and never creates a second bridge",
                changed=True,
                maybe_applied=True,
            ) from None

    # The create

    def send(self, route, body):
        """Send the create through the provisioning resend, and read a lost answer back. Returns None when another client
        made the bridge while the create waited, which a match leaves as no change of this task's."""
        try:
            response, sends = send_create(self.client, route, body, self._held_back, self.most_sends)
        except QumuloMaybeApplied as lost:
            self.read_back_lost_create(lost)
            raise  # a bridge is at the path: the settle compares it with the create, as after any lost write
        resends = sends - 1
        if resends:
            self.notes.append(f"{self.NOT_COMMITTED}, so the create waited and was sent again {_times(resends)}")
        if response is None:
            # The provisioning answer commits nothing, so the bridge is another client's: a match is no change of this
            # task's, and a difference is refused as on any existing bridge.
            self.wrote = False
            self.refuse_changes(self.made_by_another, self.wanted())
            self.notes.append(f"another client made the bridge at {self.mount_path} {self.WAITED}; this task did not send the create again")
        return response

    def _held_back(self):
        """Just before a resend after the provisioning answer: True when another client has made a bridge at the path, which
        it keeps in made_by_another, and a refusal when the bridge there is of another kind or one elsewhere overlaps."""
        entries = list_bridges(self.client)
        found = self._at_path(entries)
        if found is not None:
            self.refuse_other_kind(found)
            self.made_by_another = self.options_of(found)
            return True
        overlapping = self.overlapping(entries)
        if overlapping is not None:
            raise self.overlap(overlapping)
        return False

    # Checks

    def _at_path(self, entries):
        return next((entry for entry in entries if _mount(entry) == self.mount_path), None)

    def declared_view(self, before):
        """before, the bridge in the option shape, as a task that declares it gives each of FIELDS."""
        return before

    def refuse_changes(self, before, wanted):
        """Refuse each of FIELDS that wanted gives another value than before, the bridge in the option shape."""
        before = self.declared_view(before)
        differing = [field for field in self.FIELDS if not self.same(field, before.get(field), wanted[field])]
        if not differing:
            return
        clauses = "; ".join(f"{field} {_shown(before.get(field))}, and the task gives {_shown(wanted[field])}" for field in differing)
        message = f"{self.describe()} was created with {clauses}"
        stored, declared = before.get("bucket_uri"), wanted.get("bucket_uri")
        identity = None if declared is None else bucket_identity(declared)
        if "bucket_uri" in differing and identity is not None and identity == bucket_identity(stored or ""):
            message += f"; give bucket_uri as the cluster spells it, '{stored}'"
        raise QumuloError(f"{message}; {self.FIXED}")

    def refuse_inside_another(self):
        """Refuse a mount path inside another bridge, from the list fetch read."""
        for entry in self.entries:
            if _mount(entry) != self.mount_path and inside(self.mount_path, _mount(entry)):
                raise QumuloError(f"{self.mount_path} lies inside the bridge at {_mount(entry)}; a bridge cannot be mounted inside another")

    def require_free_mount_path(self):
        """Refuse something at the mount path, and a parent that is missing, which check mode only notes, or is not a
        directory."""
        if attributes(self.client, self.mount_path, PATH_MISSES) is not None:
            raise QumuloError(
                f"{self.mount_path} already exists and is not a bridge; a bridge's create makes its directory, so give a path where nothing exists"
            )
        above = parent(self.mount_path)
        found = attributes(self.client, above, PATH_MISSES)
        if found is not None:
            require_directory(above, found.data)
        elif self.module.check_mode:
            self.notes.append(f"the parent {above} of mount_path does not exist yet; an earlier task must create it before this one runs")
        else:
            raise QumuloError(f"the parent {above} of mount_path does not exist; create it first, for example with qumulo.cluster.directory")


# The fields of an object portal bridge's create, in option order; mount_path is its key.
BRIDGE_FIELDS = ("bucket_uri", "key_prefix", "delimiter", "protocol_access", "metadata_import", "key_vault_hostname", "notification_queue_url")
KEY_PREFIX_MAX_BYTES = 4096


class ObjectPortalBridge(BridgeAtPath):
    """A READ_ONLY or READ_WRITE_EXPORT bridge, by its mount path."""

    RETURN_KEY = "bridge"
    FIELDS = BRIDGE_FIELDS
    FIXED = (
        "a bridge's configuration is fixed when it is created, and this module never deletes and recreates one: delete it "
        "with state=absent (allow_data_loss=true for a READ_WRITE_EXPORT bridge) and create it again"
    )

    def fetch(self):
        if not self.checked:
            require(self.client, "bridges", "managing bridges")
            if self.params["state"] == "present":
                self._check_declared()
            self.checked = True
        self.entries = list_bridges(self.client)
        found = self._at_path(self.entries)
        if found is None:
            return None
        self.refuse_other_kind(found)
        return Current(found.get("filesystem_uuid"), found)

    def normalize(self, current):
        return bridge_options(current.data)

    def desired(self, before):
        wanted = self.wanted()
        if before:
            self.refuse_changes(before, wanted)
            return dict(before)
        self._check_create()
        return {**wanted, "bucket_uri": uri_to_send(wanted["bucket_uri"]), "filesystem_uuid": None}

    def same(self, key, a, b):
        if key == "key_vault_hostname" and a is not None and b is not None:
            return a.lower() == b.lower()
        return super().same(key, a, b)

    def create(self, after):
        self.send(BRIDGES, {key: value for key, value in after.items() if value is not None})

    def check_delete(self, current):
        if current.data.get("protocol_access") == "READ_WRITE_EXPORT" and not self.params["allow_data_loss"]:
            raise QumuloError(
                f"deleting the READ_WRITE_EXPORT bridge at {self.mount_path} loses every change clients made on it that is not written "
                "back to the bucket, which without export to the bucket is every change; set allow_data_loss=true to delete it"
            )

    def delete(self, current):
        # Never with force, which only frozen_bridge sends.
        try:
            self.client.delete(BRIDGE, params={"filesystem_uuid": current.id}, timeout=long_timeout(self.client))
        except QumuloMaybeApplied:
            self.delete_lost = True
            raise
        self.deleted()

    def _gone_after(self, error):
        # Only the object portal routes' class for no such bridge reads as another client's delete.
        return error.status == 404 and error.is_(BRIDGE_NOT_FOUND) and self._gone()

    # Hooks

    def options_of(self, found):
        return bridge_options(found)

    def refuse_other_kind(self, found):
        if found.get("protocol_access") == FROZEN:
            raise QumuloError(f"{self.describe()} is a Frozen bridge; manage it with qumulo.cluster.frozen_bridge")

    def wanted(self):
        return {"mount_path": self.mount_path, **{field: self.params[field] for field in BRIDGE_FIELDS}}

    def overlapping(self, entries):
        """The first bridge at another path on the task's bucket whose prefix overlaps the task's, a Frozen bridge's being
        the whole bucket; None for a store whose identity the module does not know, which Qumulo Core checks."""
        identity = bucket_identity(self.params["bucket_uri"])
        if identity is None:
            return None
        for entry in entries:
            elsewhere = _mount(entry) != self.mount_path
            if elsewhere and bucket_identity(entry.get("bucket_uri") or "") == identity and prefixes_overlap(self.params["key_prefix"], _prefix(entry)):
                return entry
        return None

    def overlap(self, entry):
        other, theirs, prefix = _mount(entry), _prefix(entry), self.params["key_prefix"]
        return QumuloError(
            f"bucket_uri {self.params['bucket_uri']} with key_prefix {prefix or '(none)'} overlaps the bridge at {other} (key_prefix "
            f"{theirs or '(none)'}); a bridge moves when a directory above it is renamed, so give mount_path={other}, or a key prefix "
            "that does not overlap"
        )

    # Checks

    def _check_declared(self):
        """The refusals that mirror Qumulo Core's 400s, before any request but the version read."""
        uri, vault, queue = self.params["bucket_uri"], self.params["key_vault_hostname"], self.params["notification_queue_url"]
        refuse_credential_parts(uri)
        require_known_store(self.client, uri)
        require_bucket_only(uri)
        provider = provider_of(uri)
        if vault is not None and queue is not None:
            raise QumuloError("key_vault_hostname is for an Azure container and notification_queue_url for an AWS bucket; give at most one")
        if vault is not None and provider == AWS:
            raise QumuloError("key_vault_hostname applies only to an Azure container")
        if queue is not None and provider == AZURE:
            raise QumuloError("notification_queue_url applies only to an AWS S3 bucket")
        if vault is None and provider == AZURE:
            raise QumuloError("an Azure container needs key_vault_hostname")
        if queue is None and provider == AWS and self.params["protocol_access"] == "READ_WRITE_EXPORT":
            raise QumuloError("a READ_WRITE_EXPORT bridge over an AWS S3 bucket needs notification_queue_url")
        delimiter, prefix = self.params["delimiter"], self.params["key_prefix"]
        if len(delimiter) != 1:
            raise QumuloError(f"delimiter '{delimiter}' must be exactly one character")
        if delimiter.encode()[0] <= 0x20:
            raise QumuloError("delimiter must not begin with a space or a control character")
        if prefix == "":
            raise QumuloError("key_prefix must not be empty; leave it unset to cover the whole bucket")
        if prefix is not None and not prefix.endswith(delimiter):
            raise QumuloError(f"key_prefix '{prefix}' must end with the delimiter '{delimiter}'")
        if prefix is not None and len(prefix.encode()) > KEY_PREFIX_MAX_BYTES:
            raise QumuloError(f"key_prefix is {len(prefix.encode())} bytes; a bridge takes at most {KEY_PREFIX_MAX_BYTES}")
        if queue is not None and provider == AWS:
            require_queue_in_bucket_region(uri, queue)

    def _check_create(self):
        """The refusals on the way to a create, in check mode too: the mount path and the overlap, from the list fetch read;
        the cluster's kind and license; then the path's attributes and its parent's."""
        self.refuse_inside_another()
        overlapping = self.overlapping(self.entries)
        if overlapping is not None:
            raise self.overlap(overlapping)
        require_can_create(self.client, provider_of(self.params["bucket_uri"]), self.params["protocol_access"])
        self.require_free_mount_path()


# Qumulo Core gives up on an AWS Frozen create 180 seconds after it starts handling it, which is no earlier than the send
# (fs/bridge/api/frozen_create.c); a lost one is polled this long from the loss, the last 60 seconds a margin of the
# module's own for a request that reached Qumulo Core late.
FROZEN_LOST_CREATE_SECONDS = 240
# The most sends of an AWS Frozen create in one task: each send that passes Qumulo Core's checks writes a probe object at
# the archive class, which AWS bills for the class's minimum storage duration.
FROZEN_AWS_CREATE_MOST_SENDS = 2
# The fields of a Frozen bridge's create, in option order; mount_path is its key.
FROZEN_FIELDS = ("bucket_uri", "notification_queue_url", "archive_class", "allow_archived_metadata_changes")
AWS_OPTIONS = ("bucket_uri", "notification_queue_url", "archive_class")
IN_PROGRESS = {"state": "IN_PROGRESS"}
# Qumulo Core's answer to a create from its queue whose bridge was deleted before the create returned
# (fs/bridge/api/bridge_lifecycle.c).
CREATED_AND_DELETED = "The bridge this request created has since been deleted."
# Each way out of FR-046's refusals through allow_data_loss names what the forced delete loses.
LOSES_THE_REST = "loses every file still on the bridge, with the data of those not yet frozen and the attributes of the frozen ones"


def _probes(sends):
    """The note of an AWS Frozen create that ends after sends sends, none of which made a bridge."""
    return (
        f"the create was sent {_times(sends)}; each send may have written one probe object at the archive class, which AWS bills for the "
        "class's minimum storage duration; running the task again sends the create again"
    )


def list_frozen(client):
    """Every Frozen bridge, read afresh: a writer reads the list again after its writes."""
    client.memo["bridges.frozen"] = client.get(FROZEN_BRIDGES).data.get("entries") or []
    return client.memo["bridges.frozen"]


def _ids(records):
    return ", ".join(str(record.get("id")) for record in records) or "none"


def _bucket_bytes(aggregates):
    """The bytes of the external objects behind a directory, over every tier; 0 when nothing is backed by one."""
    tiers = aggregates.get("total_external_objects") or {}
    return sum(_count((tier or {}).get("bytes")) or 0 for tier in tiers.values())


class FrozenBridge(BridgeAtPath):
    """A Frozen bridge, by its mount path. On AWS the task gives the bucket, its queue and the archive class; without
    them Qumulo Core makes a Frozen bridge on Azure over a container it picks, with no queue or class (spec 028, Decision
    3). A delete goes through the Frozen route, which deletes only an empty bridge, or with allow_data_loss through the
    object portal route with force, which deletes it whatever it holds."""

    RETURN_KEY = "frozen_bridge"
    READ_ONLY = frozenset({"filesystem_uuid", "restore_days_max"})
    FIELDS = FROZEN_FIELDS
    # A forced delete would leave the frozen files' objects in the bucket, so the same bucket cannot take the changed bridge.
    FIXED = (
        "a bridge's configuration is fixed when it is created, and this module never deletes and recreates one: create the changed Frozen "
        "bridge over a new empty bucket, since Qumulo Core refuses a Frozen create over a bucket that holds objects or that another bridge "
        "uses (G-BRIDGE-FIXED)"
    )
    NOT_COMMITTED = "Qumulo Core answered that the create did not commit, as storage for bridges was not ready or the create ran out of time"
    WAITED = "while the create waited to be sent again after Qumulo Core's answer"

    def __init__(self, module, client):
        super().__init__(module, client)
        self.forced = module.params["allow_data_loss"]
        self.aws = self.params["bucket_uri"] is not None
        if self.aws:
            self.most_sends = FROZEN_AWS_CREATE_MOST_SENDS
        # What a forced delete's note counts, read before the delete.
        self.held = None
        # The 404 classes that read as another client's delete: a read's before the delete, then the delete's route's.
        self.gone_classes = PATH_MISSES | {"frozen_api_not_found_error"}

    def fetch(self):
        if not self.checked:
            require(self.client, "bridges", "managing bridges")
            if self.params["state"] == "present":
                self._check_declared()
            self.checked = True
        self.entries = list_bridges(self.client)
        found = self._at_path(self.entries)
        if found is None:
            return None
        self.refuse_other_kind(found)
        frozen = self._frozen_entry(found)
        # A bridge the Frozen list no longer holds was deleted between the two reads.
        return None if frozen is None else Current(found.get("filesystem_uuid"), {"frozen": frozen, "portal": found})

    def normalize(self, current):
        return frozen_options(current.data["frozen"], current.data["portal"])

    def desired(self, before):
        wanted = self.wanted()
        if before:
            self.refuse_changes(before, wanted)
            return dict(before)
        self._check_create()
        return {
            "mount_path": self.mount_path,
            "allow_archived_metadata_changes": wanted["allow_archived_metadata_changes"],
            "provider": AWS if self.aws else AZURE,
            "bucket_uri": uri_to_send(wanted["bucket_uri"]) if self.aws else None,
            "notification_queue_url": wanted["notification_queue_url"],
            "archive_class": wanted["archive_class"],
            "restore_days_max": None,
            "filesystem_uuid": None,
        }

    def verified(self, after):
        wanted = super().verified(after)
        if after.get("provider") == AZURE:
            # The cluster picks the container of a bridge created without the AWS options, so its URI is not compared.
            return {key: value for key, value in wanted.items() if key != "bucket_uri"}
        return wanted

    def create(self, after):
        body = {"mount_path": self.mount_path, "allow_archived_metadata_changes": after["allow_archived_metadata_changes"]}
        if self.aws:
            body.update({option: after[option] for option in AWS_OPTIONS})
        try:
            self.send(FROZEN_BRIDGES, body)
        except NotCommitted as e:
            if not self.aws:
                raise
            raise QumuloError(str(e), **{**e.details, "changed": False, "notes": [_probes(e.sends)]}) from None
        except QumuloApiError as e:
            if self.aws or e.status != 409 or not e.is_("object_bridges_api_conflict_error") or e.description != CREATED_AND_DELETED:
                raise
            # A bridge was made, and its storage used, before another client deleted it.
            note = f"a Frozen bridge was created at {self.mount_path} and deleted before the create returned"
            raise QumuloError(str(e), **{**e.details, "changed": True, "notes": [note]}) from None

    def read_back_lost_create(self, lost):
        if not self.aws:
            super().read_back_lost_create(lost)
            return
        with reading_back(lost):
            found = poll(self.client, lambda: self._at_path(list_bridges(self.client)), FROZEN_LOST_CREATE_SECONDS)
        if found is None:
            sends = lost.sends
            raise QumuloError(
                f"the create's answer was lost, and no Frozen bridge appeared at {self.mount_path} within {FROZEN_LOST_CREATE_SECONDS} seconds; "
                "Qumulo Core gives up on an AWS Frozen create 180 seconds after it starts handling it, so none was likely made. Its checks may "
                "have written and removed a probe object in the bucket. Run the task again: it reads the list first, and a new create bills one "
                "more probe object",
                changed=False,
                # A send before the lost one was answered that the create did not commit, after its probe may have run.
                **({"notes": [_probes(sends)]} if sends > 1 else {}),
            ) from None

    def check_delete(self, current):
        params = {"filesystem_uuid": current.id}
        if self.forced:
            self._read_what_the_bridge_holds(params)
            if self.module.check_mode:
                self.notes.append(self._forced_note(would=True))
            return
        running = self._first_in_progress(FROZEN_DELETES, params)
        if running is not None:
            raise QumuloError(
                f"Frozen delete {running.get('id')} is in progress on {self.mount_path}; wait for it to finish (qumulo.cluster.bridge_info with "
                "gather_subset frozen_deletes) and run this task again, then again until the cluster has removed the deleted files' data, which usually takes "
                "up to a few hours; or set allow_data_loss=true to delete the bridge now, which leaves in the bucket the objects of every file not "
                f"yet removed from it, and {LOSES_THE_REST}"
            )
        running = self._first_in_progress(FROZEN_JOBS, params)
        if running is not None:
            raise QumuloError(
                f"{str(running.get('kind')).capitalize()} job {running.get('id')} is in progress on {self.mount_path}; wait for it to finish "
                "(qumulo.cluster.bridge_info with gather_subset frozen_jobs), or cancel it with qumulo.cluster.frozen_job state=canceled and wait for it "
                "to stop, and run this task again; or set allow_data_loss=true to delete the bridge anyway, which can leave objects the job wrote in "
                f"the bucket, and {LOSES_THE_REST}"
            )
        if self.client.get(ENTRIES, params={"ref": self.mount_path}, query={"limit": 1}).data.get("files"):
            raise QumuloError(
                f"the Frozen bridge at {self.mount_path} still holds files or folders, and Qumulo Core deletes a Frozen bridge without force only "
                "when it is empty. Either delete them with qumulo.cluster.frozen_delete, wait for the delete to finish and for the cluster to "
                "delete their data, which usually takes up to a few hours, and run this task again; or set allow_data_loss=true to delete the "
                "bridge with them, which loses every file not yet frozen and the owners, permissions and other attributes of the frozen ones, and "
                "leaves the frozen files' objects in the bucket, still billed, where no new bridge can take them back"
            )

    def delete(self, current):
        params = {"filesystem_uuid": current.id}
        try:
            if self.forced:
                # The one request that sends force: it skips only a Frozen bridge's holds.
                self.gone_classes = frozenset({BRIDGE_NOT_FOUND})
                self.client.delete(BRIDGE, params=params, query={"force": True}, timeout=long_timeout(self.client))
            else:
                self.gone_classes = frozenset({"frozen_api_not_found_error"})
                self.client.delete(FROZEN_BRIDGE, params=params, timeout=long_timeout(self.client))
        except QumuloMaybeApplied:
            self.delete_lost = True
            raise
        except QumuloApiError as e:
            if self.forced or e.status != 409 or not e.is_("frozen_api_conflict_error"):
                raise
            raise QumuloError(
                f"{str(e).rstrip('.')}. Run the task again later; allow_data_loss=true deletes the bridge now, leaving in the bucket the objects "
                f"the cluster had not yet removed, and {LOSES_THE_REST.replace('loses', 'losing', 1)}",
                **e.details,
            ) from None
        self.deleted()

    def deleted(self):
        if self.forced:
            self.notes.append(self._forced_note(would=False))
        super().deleted()

    def _gone_after(self, error):
        return error.status == 404 and error.error_class in self.gone_classes and self._gone()

    # Hooks

    def options_of(self, found):
        frozen = self._frozen_entry(found)
        if frozen is None:
            # The Frozen list, read after the object portal list, no longer holds it: it was deleted between the reads, so
            # nothing shows whether it matched the task, and the create is not sent again.
            raise QumuloError(
                f"another client made a Frozen bridge at {self.mount_path} {self.WAITED}, and it was deleted before this task could read "
                "it; this task did not send the create again. Run the task again"
            )
        return frozen_options(frozen, found)

    def refuse_other_kind(self, found):
        kind = found.get("protocol_access")
        if kind != FROZEN:
            raise QumuloError(f"{self.describe()} is not a Frozen bridge (protocol_access {kind}); manage it with qumulo.cluster.object_portal_bridge")

    def wanted(self):
        return {"mount_path": self.mount_path, **{field: self.params[field] for field in FROZEN_FIELDS}}

    def declared_view(self, before):
        # A bridge without the AWS options holds none of them as a task declares them, though the object portal list
        # reports the container the cluster took for it as its bucket.
        if before.get("provider") == AZURE:
            return {**before, **dict.fromkeys(AWS_OPTIONS)}
        return before

    def overlapping(self, entries):
        """The first bridge at another path on the task's bucket: a Frozen bridge covers its whole bucket. None for a create
        without the AWS options, and for a store whose identity the module does not know, which Qumulo Core checks."""
        identity = bucket_identity(self.params["bucket_uri"]) if self.aws else None
        if identity is None:
            return None
        return next((entry for entry in entries if _mount(entry) != self.mount_path and bucket_identity(entry.get("bucket_uri") or "") == identity), None)

    def overlap(self, entry):
        return QumuloError(f"bucket_uri {self.params['bucket_uri']} is already used by the bridge at {_mount(entry)}; a Frozen bridge covers its whole bucket")

    # Reads

    def _frozen_entry(self, found):
        uuid = found.get("filesystem_uuid")
        return next((entry for entry in list_frozen(self.client) if entry.get("filesystem_uuid") == uuid), None)

    def _in_progress(self, route, params):
        """The IN_PROGRESS records of route, page after page: a filtered page can be empty and not the last."""
        return self.client.iterate(route, "entries", params=params, query=IN_PROGRESS, limit=PAGE_LIMIT, empty_page_ends=False)

    def _first_in_progress(self, route, params):
        return next(self._in_progress(route, params), None)

    def _read_what_the_bridge_holds(self, params):
        """What a forced delete's note counts: the bridge's aggregates, and its running jobs and Frozen deletes."""
        totals = self.client.get(AGGREGATES, params={"ref": self.mount_path}, query=AGGREGATES_OF_PATH_ALONE).data
        self.held = {
            "files": _count(totals.get("total_files")) or 0,
            "folders": _count(totals.get("total_directories")) or 0,
            "bytes": _bucket_bytes(totals),
            "jobs": _ids(self._in_progress(FROZEN_JOBS, params)),
            "deletes": _ids(self._in_progress(FROZEN_DELETES, params)),
        }

    def _forced_note(self, would):
        held = self.held
        if would:
            return (
                f"would delete the Frozen bridge at {self.mount_path} with force: it holds {held['files']} files and {held['folders']} folders "
                f"({held['bytes']} bytes in the bucket) by its aggregates; jobs {held['jobs']} and deletes {held['deletes']} are in progress. "
                "The frozen files' objects, and those of files deleted before whose removal has not finished, would stay in the bucket"
            )
        return (
            f"deleted the Frozen bridge at {self.mount_path} with force: it held {held['files']} files and {held['folders']} folders "
            f"({held['bytes']} bytes in the bucket) by its aggregates; jobs {held['jobs']} and deletes {held['deletes']} were in progress. "
            "The frozen files' objects, and those of files deleted before whose removal had not finished, stay in the bucket"
        )

    # Checks

    def _check_declared(self):
        """The refusals before any request but the version read: a partial set of the AWS options, and those that mirror
        Qumulo Core's 400s for an AWS create."""
        given = [option for option in AWS_OPTIONS if self.params[option] is not None]
        if given and len(given) < len(AWS_OPTIONS):
            raise QumuloError("bucket_uri, notification_queue_url and archive_class go together: give all three for a Frozen bridge on AWS")
        if not given:
            return
        uri = self.params["bucket_uri"]
        refuse_credential_parts(uri)
        if provider_of(uri) == AWS:
            require_bucket_only(uri, frozen=True)
            require_queue_in_bucket_region(uri, self.params["notification_queue_url"])

    def _check_create(self):
        """The refusals on the way to a create, in check mode too: the mount path and the bucket, from the list fetch read;
        the cluster's kind and, for an AWS create, its license; then the path's attributes and its parent's."""
        self.refuse_inside_another()
        overlapping = self.overlapping(self.entries)
        if overlapping is not None:
            raise self.overlap(overlapping)
        # The AWS options make an AWS Frozen create, whatever store bucket_uri names.
        require_can_create(self.client, AWS if self.aws else None, FROZEN)
        if not self.aws and self.module.check_mode:
            self._predict_create_from_the_cluster()
        self.require_free_mount_path()

    def _predict_create_from_the_cluster(self):
        """Check mode's reading of whether Qumulo Core will accept a create without the AWS options: the availability's
        frozen, which only some releases report and which refuses the create only when false (spec 028, Decision 3 and
        FR-053)."""
        frozen = None
        if supports(self.client, "bridges.availability"):
            frozen = self.client.get(AVAILABILITY).data.get("frozen")
        if frozen is False:
            raise QumuloError(
                f"Qumulo Core would refuse this create: bridge availability on {self.client.params['api_host']} reports frozen false. For a Frozen "
                "bridge on AWS give bucket_uri, notification_queue_url and archive_class"
            )
        # True does not settle it either: an object-backed cluster on AWS reports true and refuses a create without the AWS
        # options.
        self.notes.append("check mode cannot see whether Qumulo Core will accept a Frozen bridge on this cluster; a real run reports Qumulo Core's refusal")


# How a resent MERGE's failure ends.
RESENT = "this was the MERGE refresh's second send, after the first answer was lost"
RERUN_SAFE = "running the task again is safe"


class ObjectPortalRefresh(Action):
    """One refresh of one object of the bridge at its mount path. Qumulo Core answers it with no body, so whether the
    file changed cannot be known, and every run reports a change (G-ACTIONS)."""

    def __init__(self, module, client):
        super().__init__(module, client)
        self.mount_path = canonical_path(self.params["mount_path"], "mount_path")
        self.notes = []

    def plan(self):
        require(self.client, "bridges", "managing bridges")
        key = self.params["key"]
        if not key:
            raise QumuloError("key must not be empty; give the object's full name in the bucket, its key prefix included")
        found = next((entry for entry in list_bridges(self.client) if _mount(entry) == self.mount_path), None)
        if found is None:
            raise QumuloError(f"no bridge is at {self.mount_path}")
        # Qumulo Core decides what a refresh under a Frozen bridge does, whatever key prefix the list gives it.
        if found.get("protocol_access") != FROZEN:
            _refuse_key_naming_nothing(key, found.get("key_prefix"), found.get("delimiter") or "/")
        # The stored spelling always reaches the bridge: Qumulo Core folds a refresh's URI as a create's.
        return {"mount_path": self.mount_path, "bucket_uri": found.get("bucket_uri"), "key": key, "mode": self.params["mode"]}

    def run(self):
        result = super().run()
        if self.notes:
            result["notes"] = self.notes
        return result

    def perform(self, plan):
        body = {"bucket_uri": plan["bucket_uri"], "key": plan["key"], "mode": plan["mode"]}
        try:
            self._send(body)
        except QumuloMaybeApplied as lost:
            if plan["mode"] != "MERGE":
                raise QumuloError(
                    "the OVERWRITE refresh may have been applied; running it again discards any attribute edit made since", **lost.details
                ) from None
            # A MERGE keeps what clients changed on the cluster, so a second one leaves the file as the first does.
            self.notes.append("the refresh's answer was lost, so the MERGE refresh was sent once more")
            self._resend(body)

    def _send(self, body):
        # The refresh runs inside its request.
        self.client.post(REFRESH, body=body, timeout=long_timeout(self.client))

    def _resend(self, body):
        """The one resend of a MERGE whose answer was lost: any failure of it carries changed and maybe_applied, since the
        first may have been applied."""
        try:
            self._send(body)
        except QumuloMaybeApplied as lost:
            # The client's message already says that the refresh may have been applied.
            raise QumuloError(f"{lost}; {RESENT} too; {RERUN_SAFE}", **lost.details) from None
        except QumuloError as e:
            raise QumuloError(f"{e}; {RESENT}, so it may have been applied; {RERUN_SAFE}", **{**e.details, "changed": True, "maybe_applied": True}) from None


def _refuse_key_naming_nothing(key, prefix, delimiter):
    """Refuse a key that names no file or directory of a bridge with prefix. Qumulo Core answers a key outside every
    bridge's prefix with 404, and strips the prefix from one inside it (fs/bridge/key.c, bridge_key_classify): when the
    rest is empty, the key names the bridge's own directory, and when it begins with the delimiter, an empty name; Qumulo
    Core drops either and answers 200 having done nothing."""
    if prefix is not None and not key.startswith(prefix):
        raise QumuloError(f"key '{key}' lies outside the bridge's key prefix '{prefix}'")
    rest = key[len(prefix or "") :]
    if not rest:
        raise QumuloError(f"key '{key}' is the bridge's key prefix, which names the bridge's own directory; a refresh of it changes nothing")
    if not rest.startswith(delimiter):
        return
    if prefix is None:
        raise QumuloError(
            f"key '{key}' begins with the delimiter '{delimiter}', so its first name is empty and it names no file or directory on the bridge; "
            "a refresh of it changes nothing"
        )
    raise QumuloError(
        f"key '{key}' has an empty name where the bridge's key prefix ends, so it names no file or directory on the bridge; a refresh of it changes nothing"
    )


# Frozen deletes: frozen_delete's action.

# A Frozen delete covers 1 to this many paths, Qumulo Core's limit for a start's files (fs/bridge/api/frozen_impl.c).
FROZEN_DELETE_MOST_PATHS = 256
# The longest path inside a bridge, in bytes from the bridge's root without its leading slash, as Qumulo Core counts it.
FROZEN_DELETE_PATH_MAX_BYTES = 2008
# A start that Qumulo Core answered "no such Frozen bridge", as it does just after the bridge's create, and the removal of
# a stopped delete's record that it answered "still ending it", are sent again this often until retry_timeout ends.
FROZEN_DELETE_RESEND_SECONDS = 5
FROZEN_DELETE_ENDED = ("FINISHED", "FAILED")
# The keys of a Frozen delete in frozen_delete's shape, as delete_options builds it.
FROZEN_DELETE_KEYS = ("mount_path", "id", "paths", "state", "failure_message", "start_time", "end_time", "files_deleted", "bytes_deleted")
FROZEN_DELETE_CONSENT = (
    "frozen_delete removes the files and folders at paths and everything under them, whether their data is online or archived, "
    "without checking file permissions, and the delete cannot be undone; set allow_data_loss=true to start it"
)


class FrozenDelete(Action):
    """Starts a Frozen delete over paths on one Frozen bridge, which deletes them whether their data is online or archived,
    or cancels the deletes a task names, or removes their records. A start needs allow_data_loss, and is sent only over the
    paths that are not done: a path is done when nothing exists there, a running delete covers it, or with reuse_existing
    a finished one does (G-ACTIONS). A lost start is read back by the deletes' IDs, which only grow, and never sent again."""

    def __init__(self, module, client):
        super().__init__(module, client)
        self.state = self.params["state"]
        self.reuse = self.params["reuse_existing"]
        self.notes = []
        # What this task's writes changed, for a later failure to name.
        self.done = []
        self.paths = []
        self.mount_path = None
        # The Frozen bridge the paths lie on, its deletes as last read, the paths found gone and those of them on no Frozen
        # bridge, and each path to delete's aggregates.
        self.bridge = None
        self.records = []
        self.gone = set()
        self.off_bridge = set()
        self.estimates = {}
        # The file id each path's first read found. Qumulo Core deletes whatever is at a path when the start arrives, so
        # a path whose id changes before the module's last read was replaced while the task read it, and is refused.
        self.ids = {}

    def run(self):
        self._refuse_before_any_request()
        require(self.client, "bridges", "managing bridges")
        bridges = list_frozen(self.client)
        result = self._started(bridges) if self.state == "started" else self._ended(bridges)
        if self.notes:
            result["notes"] = self.notes
        return result

    # Helpers

    @staticmethod
    def _id_number(record):
        return int(record["id"])

    @classmethod
    def _highest(cls, records):
        """The record of highest ID, IDs compared as numbers, or None."""
        return max(records, key=cls._id_number, default=None)

    @staticmethod
    def _same_id(listed, given):
        """Whether a listed ID is the one a task gives, compared as numbers where both are."""
        listed, given = str(listed).strip(), str(given).strip()
        return int(listed) == int(given) if listed.isdigit() and given.isdigit() else listed == given

    @staticmethod
    def _bridge_relative(path, mount_path):
        """A cluster path on the bridge at mount_path as the Frozen routes take it, from the bridge's root."""
        return path[len(mount_path.rstrip("/")) :] or "/"

    # Refusals before any request

    def _refuse_before_any_request(self):
        paths, delete_id, mount_path = self.params["paths"], self.params["delete_id"], self.params["mount_path"]
        if self.state == "started" and delete_id is not None:
            raise QumuloError(
                "delete_id names a delete to cancel or remove, so it applies only to state=canceled and state=absent; give paths to start a delete"
            )
        if self.state == "started" and paths is None:
            raise QumuloError("state=started needs paths, the files and folders to delete")
        if paths is None and delete_id is None:
            raise QumuloError(f"state={self.state} needs delete_id, with mount_path, or paths")
        if delete_id is not None and mount_path is None:
            raise QumuloError("delete_id needs mount_path, the Frozen bridge whose delete it is, since each Frozen bridge numbers its own deletes")
        if self.state == "started" and not self.params["allow_data_loss"]:
            raise QumuloError(FROZEN_DELETE_CONSENT)
        if paths is not None:
            self.paths = self._canonical_paths(paths)
        if mount_path is not None:
            self.mount_path = canonical_path(mount_path, "mount_path")

    @staticmethod
    def _canonical_paths(paths):
        """paths as cluster paths, refusing in Qumulo Core's words a count it refuses, a path given twice, and a path
        under another."""
        if not 1 <= len(paths) <= FROZEN_DELETE_MOST_PATHS:
            raise QumuloError(f"Give 1 to {FROZEN_DELETE_MOST_PATHS} paths to cover, not {len(paths)}")
        found = []
        for path in (canonical_path(given, "paths") for given in paths):
            for earlier in found:
                if path == earlier:
                    raise QumuloError(f"The path {path} appears twice")
                if inside(path, earlier) or inside(earlier, path):
                    inner, outer = (path, earlier) if inside(path, earlier) else (earlier, path)
                    raise QumuloError(f"The path {inner} lies under {outer}, which is also in the list")
            found.append(path)
        return found

    # Placing the paths

    def _place(self, bridges):
        """Each path with the Frozen bridge it lies on, or None; refuses paths on two bridges, and with mount_path a path on
        another bridge than the one there."""
        placed = [(path, next((bridge for bridge in bridges if inside(path, _mount(bridge))), None)) for path in self.paths]
        on = [(path, bridge) for path, bridge in placed if bridge is not None]
        for path, bridge in on:
            if _mount(bridge) != _mount(on[0][1]):
                raise QumuloError(f"{on[0][0]} and {path} lie on two Frozen bridges; give paths on one")
        if self.mount_path is not None:
            for path, bridge in on:
                if _mount(bridge) != self.mount_path:
                    raise QumuloError(f"{path} lies on the Frozen bridge at {_mount(bridge)}, not at {self.mount_path}")
        return placed, (on[0][1] if on else None)

    def _deletes(self, bridge):
        """Every Frozen delete of bridge, page after page: a page can be empty and not the last."""
        params = {"filesystem_uuid": bridge.get("filesystem_uuid")}
        found = self.client.paginate(FROZEN_DELETES, "entries", params=params, limit=PAGE_LIMIT, empty_page_ends=False)
        return [delete_options(record, _mount(bridge)) for record in found]

    # state=started

    def _started(self, bridges):
        placed, bridge = self._place(bridges)
        for path, on in placed:
            if on is None:
                continue
            if path == _mount(on):
                raise QumuloError(
                    f"{path} is the whole Frozen bridge, which a Frozen delete cannot cover; give its top-level files and folders in paths, "
                    f"up to {FROZEN_DELETE_MOST_PATHS}, or delete the bridge with its files with qumulo.cluster.frozen_bridge state=absent "
                    "allow_data_loss=true"
                )
            if len(self._bridge_relative(path, _mount(on)).lstrip("/").encode()) > FROZEN_DELETE_PATH_MAX_BYTES:
                raise QumuloError(f"The path {path} is too long; a path inside a bridge can be up to {FROZEN_DELETE_PATH_MAX_BYTES} bytes")
        for path, on in placed:
            found = attributes(self.client, path, FIND_FILES_MISSES)
            if found is not None:
                if on is None:
                    raise QumuloError(f"{path} is not on any Frozen bridge")
                self.ids[path] = found.data.get("id")
                continue
            self.gone.add(path)
            if on is None:
                self.off_bridge.add(path)
                self.notes.append(f"nothing exists at {path}, and no Frozen bridge holds it")
        if bridge is None:
            return self._nothing_to_delete([])
        self.bridge = bridge
        self.records = self._deletes(bridge)
        to_delete = self._not_done([path for path, on in placed if on is not None and path not in self.gone], note=True)
        if not to_delete:
            return self._nothing_to_delete(self.records)
        self._refuse_running_jobs(to_delete)
        self.estimates = self._estimates(to_delete)
        to_delete = [path for path in to_delete if path not in self.gone]
        if not to_delete:
            return self._nothing_to_delete(self.records)
        for path in self.paths:
            self._note_left_out(path, to_delete)
        if self.module.check_mode:
            predicted = {**dict.fromkeys(FROZEN_DELETE_KEYS), "mount_path": _mount(bridge), "paths": to_delete}
            return self._result(True, predicted, False, to_delete)
        found, sent = self._start(to_delete)
        if found is None:
            return self._nothing_to_delete(self.records)
        return self._result(True, found, False, sent)

    def _covering(self, path, records):
        """The delete that makes path done, a running one before a finished one, the higher ID of either; None."""
        covering = [record for record in records if any(inside(path, covered) for covered in record["paths"])]
        running = self._highest(record for record in covering if record["state"] == "IN_PROGRESS")
        if running is not None or not self.reuse:
            return running
        return self._highest(record for record in covering if record["state"] == "FINISHED")

    def _not_done(self, paths, note=False):
        """The paths of paths that no delete of self.records covers, noting one that exists again after a finished delete."""
        left = []
        for path in paths:
            covering = self._covering(path, self.records)
            if covering is None:
                left.append(path)
            elif note and covering["state"] == "FINISHED":
                self.notes.append(
                    f"{path} exists again after delete {covering['id']} FINISHED at {covering['end_time']}; the module does not delete what was "
                    "made after a delete over it finished. Set reuse_existing=false, or remove that delete's record with state=absent, to delete it"
                )
        return left

    def _note_left_out(self, path, to_delete):
        if path in to_delete or path in self.off_bridge:
            return
        if path in self.gone:
            self.notes.append(f"{path} is not in the delete: nothing exists there")
            return
        covering = self._covering(path, self.records)
        self.notes.append(f"{path} is not in the delete: delete {covering['id']}, {covering['state']}, covers it")

    def _refuse_running_jobs(self, to_delete):
        """Refuse a running freeze or thaw any of whose paths is equal to, under or above a path to delete, unless that path
        lies at or under one of the job's exclusions, as Qumulo Core refuses the start."""
        params = {"filesystem_uuid": self.bridge.get("filesystem_uuid")}
        running = self.client.iterate(FROZEN_JOBS, "entries", params=params, query=IN_PROGRESS, limit=PAGE_LIMIT, empty_page_ends=False)
        for found in running:
            if found.get("state") != "IN_PROGRESS":
                continue
            job = job_options(found, _mount(self.bridge))
            for path in to_delete:
                if any(inside(path, excluded) for excluded in job["exclude"]):
                    continue
                if any(inside(path, covered) or inside(covered, path) for covered in job["paths"]):
                    raise QumuloError(
                        f"{str(job['kind']).capitalize()} job {job['id']} is in progress over {', '.join(job['paths'])}, which overlap {path}; "
                        "Qumulo Core starts no Frozen delete over files a freeze or thaw is working on. Wait for it to finish, or cancel it "
                        "with qumulo.cluster.frozen_job state=canceled and wait for it to stop"
                    )

    def _estimates(self, to_delete):
        """Each path's own aggregates, a file's as a folder's, read with max-entries=0 as qq frozen_delete reads them; a path
        they find missing, deleted since its attributes were read, is gone."""
        found = {}
        for path in to_delete:
            try:
                totals = self.client.get(AGGREGATES, params={"ref": path}, query=AGGREGATES_OF_PATH_ALONE).data
            except QumuloApiError as e:
                if e.status == 404 and e.error_class in FIND_FILES_MISSES:
                    self.gone.add(path)
                    continue
                if e.status == 400 and e.error_class == "fs_not_a_directory_error":
                    raise QumuloError(
                        f"{path} could not be read as its first read found it: its aggregates read answered fs_not_a_directory_error, "
                        "so something at or above it may have changed while this task read it. Nothing was deleted; look at what is at "
                        f"{path} now and run the task again"
                    ) from None
                raise
            last = totals.get("id")
            if last is None:
                # No file id to compare in this answer: read the path's attributes again, the last read before the start.
                again = attributes(self.client, path, FIND_FILES_MISSES)
                if again is None:
                    self.gone.add(path)
                    continue
                last = again.data.get("id")
            self._refuse_replaced(path, last)
            found[path] = {
                "files": _count(totals.get("total_files")) or 0,
                "directories": _count(totals.get("total_directories")) or 0,
                "cluster_bytes": _count(totals.get("total_capacity")) or 0,
                "bucket_bytes": _bucket_bytes(totals),
            }
        return found

    def _refuse_replaced(self, path, last):
        """Refuse a start over path when last, the file id a later read found there, is not the one its first read found:
        something replaced the path while the task read it, and the start would delete that instead."""
        first = self.ids.get(path)
        if first is not None and last is not None and str(first) != str(last):
            raise QumuloError(
                f"{path} was replaced while this task read it: its first read found file ID {first}, and its last read before the start "
                f"found file ID {last}. Nothing was deleted; look at what is at {path} now and run the task again"
            )

    def _start(self, to_delete):
        """Send the start over to_delete, again after Qumulo Core's 404 for a bridge it does not serve yet, and once after its
        400 when a path is done since the reads; both answers come before the start's transaction commits, so nothing
        started. Returns (the delete, the paths of the start that made it), or (None, []) when every path is done."""
        params = {"filesystem_uuid": self.bridge.get("filesystem_uuid")}
        deadline = self.client.clock() + self.params["retry_timeout"]
        paths, not_found, refused = to_delete, 0, False
        while True:
            noted = self._highest(self.records)
            relative = [self._bridge_relative(path, _mount(self.bridge)) for path in paths]
            body = {"subtree": relative[0]} if len(relative) == 1 else {"files": relative}
            try:
                response = self.client.post(FROZEN_DELETES, params=params, body=body)
            except QumuloMaybeApplied as lost:
                return self._read_back_start(lost, paths, noted), paths
            except QumuloApiError as e:
                if e.status == 404 and e.is_("frozen_api_not_found_error") and self.client.clock() + FROZEN_DELETE_RESEND_SECONDS <= deadline:
                    not_found += 1
                    self.client.sleep(FROZEN_DELETE_RESEND_SECONDS)
                    # The resend comes a while after the paths were read, so each is read and compared again first.
                    left = self._read_present(paths)
                    if len(left) < len(paths):
                        gone = ", ".join(path for path in paths if path not in left)
                        self.notes.append(f"read again before the start was sent again, {gone} was gone")
                    if not left:
                        return None, []
                    paths = left
                    continue
                if e.status != 400 or not e.is_("frozen_api_bad_request_error") or refused:
                    raise
                refused = True
                left = self._read_again(paths)
                if len(left) == len(paths):
                    raise
                done = ", ".join(path for path in paths if path not in left)
                if not left:
                    self.notes.append(
                        f"Qumulo Core answered the start 400; read again, {done} was gone or covered by another delete, which left nothing to delete"
                    )
                    return None, []
                self.notes.append(
                    f"Qumulo Core answered the start 400; read again, {done} was gone or covered by another delete, so the start was sent once "
                    "more over the rest"
                )
                paths = left
                continue
            if not_found:
                self.notes.append(
                    f"Qumulo Core answered that the bridge was not found, as just after its create, so the start was sent again {_times(not_found)}"
                )
            delete_id = str(response.data.get("id"))
            with after_writes([f"started Frozen delete {delete_id}"]):
                found = self.client.get(FROZEN_DELETE, params={**params, "id": delete_id}).data
            return delete_options(found, _mount(self.bridge)), paths

    def _read_present(self, paths):
        """Read each of paths again just before a start is sent again: refuse one replaced since its first read, and
        return those still there, marking the others gone."""
        left = []
        for path in paths:
            found = attributes(self.client, path, FIND_FILES_MISSES)
            if found is None:
                self.gone.add(path)
                continue
            self._refuse_replaced(path, found.data.get("id"))
            left.append(path)
        return left

    def _read_again(self, paths):
        """After Qumulo Core refused a start's paths: read each path and the bridge's deletes again, and return the paths
        still to delete."""
        present = self._read_present(paths)
        self.records = self._deletes(self.bridge)
        return self._not_done(present)

    def _read_back_start(self, lost, paths, noted):
        """After a start whose answer was lost: list the deletes until one above the noted ID over the same path set
        appears, for retry_timeout from the loss. IDs only grow, so such a delete started after the list."""
        sent = set(paths)

        def new_deletes():
            records = self._deletes(self.bridge)
            above = [record for record in records if (noted is None or self._id_number(record) > self._id_number(noted)) and set(record["paths"]) == sent]
            return above or None

        found = poll_after_lost(self.client, lost, new_deletes)
        if found is None:
            raise QumuloError(
                "the delete's start answer was lost, and no new Frozen delete over these paths was listed within retry_timeout; the start "
                "may not have reached the cluster. Run the task again: it lists first, and starts no delete over paths that are gone or "
                "that a running delete covers",
                changed=True,
                maybe_applied=True,
            ) from None
        newest = self._highest(found)
        others = [record["id"] for record in found if record is not newest]
        if others:
            self.client.warnings.append(
                f"Frozen delete{'s' if len(others) > 1 else ''} {', '.join(others)} also started over the same paths after this task read "
                f"the deletes; this task reports {newest['id']}, the newest"
            )
        self.notes.append("write reconciled after a lost connection")
        return newest

    def _nothing_to_delete(self, records):
        """The result when every path is done: the delete of highest ID that counts for a path, if any."""
        counting = [found for found in (self._covering(path, records) for path in self.paths) if found is not None]
        found = self._highest(counting)
        return self._result(False, found or {}, found is not None, [])

    def _result(self, changed, delete, reused, to_delete):
        result = {
            "changed": changed,
            "delete": delete,
            "reused": reused,
            "gone": [path for path in self.paths if path in self.gone],
            "estimate": self._estimate(to_delete) if to_delete else None,
        }
        if self.module._diff:
            result["diff"] = {"before": {"present": list(to_delete)}, "after": {"present": []}}
        return result

    def _estimate(self, paths):
        return {key: sum(self.estimates[path][key] for path in paths) for key in ("files", "directories", "cluster_bytes", "bucket_bytes")}

    # state=canceled and state=absent

    def _ended(self, bridges):
        if self.mount_path is not None and not any(_mount(bridge) == self.mount_path for bridge in bridges):
            self.notes.append(f"no Frozen bridge is at {self.mount_path}")
            return self._acted([], {}, {})
        if self.params["delete_id"] is not None:
            bridge = next(bridge for bridge in bridges if _mount(bridge) == self.mount_path)
            matching = [record for record in self._deletes(bridge) if self._same_id(record["id"], self.params["delete_id"])]
            if not matching:
                self.notes.append(f"the bridge at {_mount(bridge)} lists no delete {self.params['delete_id']}")
        else:
            placed, bridge = self._place(bridges)
            for path, on in placed:
                if on is None:
                    self.notes.append(f"no Frozen bridge holds {path}")
            if bridge is None:
                return self._acted([], {}, {})
            named = [path for path, on in placed if on is not None]
            matching = [record for record in self._deletes(bridge) if all(any(inside(covered, path) for path in named) for covered in record["paths"])]
            if not matching:
                self.notes.append(f"no Frozen delete of the bridge at {_mount(bridge)} lies within {', '.join(named)}")
        self.bridge = bridge
        if self.state == "canceled":
            return self._cancel_each(matching)
        return self._remove_each(matching)

    def _acted(self, deletes, before, after):
        result = {"changed": bool(after) or bool(before), "deletes": deletes}
        if self.module._diff:
            result["diff"] = {"before": before, "after": after}
        return result

    def _params(self, record):
        return {"filesystem_uuid": self.bridge.get("filesystem_uuid"), "id": record["id"]}

    def _cancel_each(self, matching):
        """Cancel each matching running delete; a canceled one is no change, and a finished or failed one is noted."""
        deletes, before, after = [], {}, {}
        for record in matching:
            if record["state"] in FROZEN_DELETE_ENDED:
                self._note_ended(record)
            if record["state"] != "IN_PROGRESS":
                deletes.append(record)
                continue
            if self.module.check_mode:
                deletes.append(record)
            else:
                with after_writes(self.done):
                    canceled = self._cancel(record)
                if canceled is None:
                    continue
                deletes.append(canceled)
                if canceled["state"] != "CANCELED":
                    continue
            before[record["id"]], after[record["id"]] = {"state": record["state"]}, {"state": "CANCELED"}
        return self._acted(deletes, before, after)

    def _note_ended(self, record):
        self.notes.append(f"Frozen delete {record['id']} is {record['state']}, so there is nothing to cancel")

    def _cancel(self, record):
        """The delete as its cancel left it, or None when its record or its bridge was removed since the list. A cancel is
        safe to send again: Qumulo Core answers 200 for a delete already canceled."""
        try:
            canceled = delete_options(self.client.post(FROZEN_DELETE_CANCEL, params=self._params(record)).data, _mount(self.bridge))
        except QumuloApiError as e:
            if e.status == 404 and e.is_("frozen_api_not_found_error"):
                return None
            if e.status != 409 or not e.is_("frozen_api_conflict_error"):
                raise
            # The delete ended after the list, before the cancel arrived.
            try:
                found = delete_options(self.client.get(FROZEN_DELETE, params=self._params(record)).data, _mount(self.bridge))
            except QumuloApiError as missing:
                if missing.status == 404 and missing.is_("frozen_api_not_found_error"):
                    return None
                raise
            if found["state"] not in FROZEN_DELETE_ENDED:
                raise e from None
            self._note_ended(found)
            return found
        self.done.append(f"canceled Frozen delete {record['id']}")
        return canceled

    def _remove_each(self, matching):
        """Remove the record of each matching ended delete, refusing first, before any removal, a matching running one."""
        running = next((record for record in matching if record["state"] == "IN_PROGRESS"), None)
        if running is not None:
            raise QumuloError(f"Frozen delete {running['id']} is in progress; cancel it first with state=canceled")
        before, after = {}, {}
        for record in matching:
            if not self.module.check_mode:
                with after_writes(self.done):
                    if not self._remove(record):
                        continue
            before[record["id"]], after[record["id"]] = record, {}
        return self._acted(matching, before, after)

    def _remove(self, record):
        """Remove record's record: True when this task removed it, False when it was already gone. Qumulo Core answers 409
        for a stopped delete while it is still ending it, which lasts a moment, so that removal is sent again until
        retry_timeout ends."""
        deadline = self.client.clock() + self.params["retry_timeout"]
        while True:
            try:
                self.client.delete(FROZEN_DELETE, params=self._params(record))
            except QumuloMaybeApplied as lost:
                self._read_back_removal(lost, record)
                return True
            except QumuloApiError as e:
                if e.status == 404 and e.is_("frozen_api_not_found_error"):
                    return False
                stopping = e.status == 409 and e.is_("frozen_api_conflict_error") and record["state"] in ("CANCELED", "FAILED")
                if not stopping or self.client.clock() + FROZEN_DELETE_RESEND_SECONDS > deadline:
                    raise
                self.client.sleep(FROZEN_DELETE_RESEND_SECONDS)
                continue
            self.done.append(f"removed the record of Frozen delete {record['id']}")
            return True

    def _read_back_removal(self, lost, record):
        def gone():
            return True if not any(found["id"] == record["id"] for found in self._deletes(self.bridge)) else None

        if poll_after_lost(self.client, lost, gone) is None:
            raise QumuloError(
                f"the answer to the removal of Frozen delete {record['id']}'s record was lost, and the bridge at {_mount(self.bridge)} still "
                "lists it after retry_timeout; the removal may still take effect. Run the task again: it lists first",
                changed=True,
                maybe_applied=True,
            ) from None
        self.done.append(f"removed the record of Frozen delete {record['id']}")
        self.notes.append("write reconciled after a lost connection")


# frozen_job: freeze and thaw jobs on a Frozen bridge

FREEZE_JOB, THAW_JOB = "FREEZE", "THAW"
# Qumulo Core's limits on a job's body (fs/bridge/frozen/on_disk.h, fs/bridge/key.c): the most paths a job covers and
# excludes, the longest path inside a bridge in bytes, counted without its leading slash, and the most days a thaw's
# copy stays readable, which every Frozen bridge on AWS reports as its restore_days_max.
JOB_PATHS_MOST = 256
BRIDGE_PATH_MOST_BYTES = 2008
RESTORE_DAYS_MOST = 365
# Qumulo Core answers a start on a bridge it does not serve yet, as during the pause after the bridge's create, with
# frozen_api_not_found_error before it starts anything; the start is sent again this often while retry_timeout lasts.
JOB_START_RESEND_SECONDS = 5
NO_SUCH_JOB = "frozen_api_not_found_error"
JOB_CONFLICT = "frozen_api_conflict_error"
# A predicted job, in job_options' shape, before Qumulo Core gives it an ID, a state or counts.
JOB_KEYS = (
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
)
FRACTION_PAST_MICROSECONDS = re.compile(r"(\.\d{6})\d+")


def utc_now():
    """The controller's current time, against which an AWS thaw's copies_readable_until is judged."""
    return datetime.now(UTC)


def _utc(text):
    """A time as Qumulo Core writes one, such as 2026-12-17T00:00:00.123456789Z, as an aware datetime; None for none.
    Python reads at most six digits of a second's fraction."""
    if not text:
        return None
    moment = datetime.fromisoformat(FRACTION_PAST_MICROSECONDS.sub(r"\1", str(text)))
    return moment if moment.tzinfo else moment.replace(tzinfo=UTC)


def _job_number(job_id):
    """A job ID as Qumulo Core lists it, a number written as a string."""
    return str(int(job_id)) if str(job_id).isdigit() else str(job_id)


def _relative(mount, path):
    """A cluster path on the bridge at mount as a path from the bridge's root, "/" being the bridge itself."""
    return "/" if path == mount else path[len(mount) :]


def _refuse_repeat(path, earlier):
    """Qumulo Core's refusal of a path that repeats one of earlier, or lies under or over one, in its words."""
    for other in earlier:
        if path == other:
            raise QumuloError(f"The path {path} appears twice")
        if inside(path, other):
            raise QumuloError(f"The path {path} lies under {other}, which is also in the list")
        if inside(other, path):
            raise QumuloError(f"The path {other} lies under {path}, which is also in the list")


def _covers(later, match):
    """Whether later covers every path of match: each is equal to or under a path of later's, and not equal to or under
    one of later's exclusions."""
    return all(any(inside(path, root) for root in later["paths"]) and not any(inside(path, out) for out in later["exclude"]) for path in match["paths"])


def _overlap(paths, others):
    return any(inside(path, other) or inside(other, path) for path in paths for other in others)


class FrozenJob(Action):
    """A freeze or thaw job on one Frozen bridge: started, canceled, or its record removed (G-ACTIONS). A job of the
    task's kind, paths, exclusions and settings that still counts as done, as _counts judges it, is returned as reused,
    and no job starts."""

    RETURN_KEY = "job"

    def __init__(self, module, client):
        super().__init__(module, client)
        self.notes = []
        self.state = self.params["state"]
        self.kind = self.params["kind"]
        self.paths = None
        self.exclude = []
        self.mount_path = None
        self.mount = None
        self.uuid = None
        self.provider = None
        # What this task's writes changed, for a failure after them.
        self.done = []

    def run(self):
        plan = self.plan()
        result = self._started(plan) if self.state == "started" else self._ended(plan)
        if self.notes:
            result["notes"] = self.notes
        return result

    def plan(self):
        """Read the Frozen bridge and its jobs, refuse what Qumulo Core would refuse, and say what the task does."""
        require(self.client, "bridges", "managing bridges")
        self._check_task()
        bridge = self._bridge()
        if bridge is None:
            return {"matched": [], "act": []}
        self.mount, self.uuid = _mount(bridge), bridge.get("filesystem_uuid")
        # As Qumulo Core decides it, from the bridge: one with no archive class is on Azure.
        self.provider = bridge.get("provider") or (AWS if bridge.get("archive_class") else AZURE)
        if self.state == "started":
            self._refuse_settings(bridge)
            self._refuse_long_paths()
        listed = self._jobs()
        return self._plan_start(listed) if self.state == "started" else self._plan_end(listed)

    def perform(self, plan):
        if self.state == "started":
            return self._start(plan)
        if self.state == "canceled":
            return self._cancel(plan["act"])
        return self._remove(plan["act"])

    # The task

    def _check_task(self):
        """The refusals that need no request: a task that names no job, and the bodies Qumulo Core refuses whatever the
        bridge, in its words with cluster paths."""
        params = self.params
        if self.state == "started" and params["job_id"] is not None:
            raise QumuloError("job_id applies only to state=canceled and state=absent")
        if params["job_id"] is not None and params["paths"] is not None:
            raise QumuloError("give job_id, or kind and paths, to name the jobs; not both")
        if params["mount_path"] is not None:
            self.mount_path = canonical_path(params["mount_path"], "mount_path")
        if params["paths"] is not None:
            self.paths = [canonical_path(path, "paths") for path in params["paths"]]
        self.exclude = [canonical_path(path, "exclude") for path in params["exclude"] or []]
        if self.state != "started":
            if self.paths == []:
                raise QumuloError("give at least one path, or job_id, to name the jobs")
            return
        if not 1 <= len(self.paths) <= JOB_PATHS_MOST:
            raise QumuloError(f"Give 1 to {JOB_PATHS_MOST} paths to cover, not {len(self.paths)}")
        for index, path in enumerate(self.paths):
            _refuse_repeat(path, self.paths[:index])
        if len(self.exclude) > JOB_PATHS_MOST:
            raise QumuloError(f"Give at most {JOB_PATHS_MOST} paths to exclude, not {len(self.exclude)}")
        for index, path in enumerate(self.exclude):
            if not any(path != covered and inside(path, covered) for covered in self.paths):
                raise QumuloError(f"The excluded path {path} isn't inside a directory the job covers")
            _refuse_repeat(path, self.exclude[:index])

    def _bridge(self):
        """The Frozen bridge the task names: by mount_path for a job named by ID, else the one its paths lie on. For a
        cancel or a removal, None, noted, when there is none: a bridge's delete takes its jobs' records with it."""
        bridges = {_mount(entry): entry for entry in frozen_entries(self.client)}
        verb = "cancel" if self.state == "canceled" else "remove"
        if self.paths is None:
            found = bridges.get(self.mount_path)
            if found is None:
                self.notes.append(f"no Frozen bridge is at {self.mount_path}, so there is no job to {verb}")
            return found
        holders = [(path, next((mount for mount in bridges if inside(path, mount)), None)) for path in self.paths]
        if self.state != "started" and all(holder is None for _path, holder in holders):
            # As after the bridge's delete. Paths only some of which lie on no Frozen bridge are a mistake, refused below.
            self.notes.append(f"no Frozen bridge holds {self.paths[0]}, so there is no job to {verb}")
            return None
        for path, holder in holders:
            if holder is None:
                raise QumuloError(f"{path} is not on any Frozen bridge")
        for path, holder in holders:
            if self.mount_path is not None and holder != self.mount_path:
                raise QumuloError(f"{path} lies on the Frozen bridge at {holder}, not at {self.mount_path}")
        first, first_holder = holders[0]
        for path, holder in holders:
            if holder != first_holder:
                raise QumuloError(f"{first} and {path} lie on two Frozen bridges; give paths on one")
        return bridges[first_holder]

    def _refuse_settings(self, bridge):
        """Qumulo Core's refusals of a setting the job's kind or the bridge's cloud does not take, in its words and order
        (fs/bridge/api/frozen_impl.c, action_of), the same at 7.11.0 and 7.11.1. Azure's refusals are mirrored too, so the
        module is ready for Frozen bridges on Azure, which the collection documents as not yet supported on Cloud Native
        Qumulo on Azure (spec 028, Decision 3)."""
        tier, priority, days = self.params["tier"], self.params["priority"], self.params["restore_days"]
        if self.kind == FREEZE_JOB:
            if tier is not None or priority is not None or days is not None:
                where = "targets the Azure Archive tier" if self.provider == AZURE else "puts files in the bridge's archive class"
                raise QumuloError(f"A freeze always {where}, so it takes no tier, priority or restore_days")
            return
        if self.provider == AZURE:
            if days is not None:
                raise QumuloError("A thaw on Azure moves each file back to an online tier, where it stays, so it takes no restore_days")
            if priority == "LOW":
                raise QumuloError("Azure has no LOW priority; give STANDARD or HIGH")
            return
        most = _count(bridge.get("restore_days_max")) or RESTORE_DAYS_MOST
        if tier is not None:
            raise QumuloError("A thaw on AWS makes a temporary copy of each file, and the object stays in its archive class, so it takes no tier")
        if days is None:
            raise QumuloError(f"A thaw on AWS needs restore_days: how many days, from 1 to {most}, each file's restored copy stays readable")
        if not 1 <= days <= most:
            raise QumuloError(f"Give restore_days from 1 to {most}, not {days}")
        if bridge.get("archive_class") == "DEEP_ARCHIVE" and priority == "HIGH":
            raise QumuloError("AWS restores nothing from DEEP_ARCHIVE at HIGH priority; give STANDARD or LOW")

    def _refuse_long_paths(self):
        for path in [*self.paths, *self.exclude]:
            if len(_relative(self.mount, path).lstrip("/").encode()) > BRIDGE_PATH_MOST_BYTES:
                raise QumuloError(f"The path {path} is too long; a path inside a bridge can be up to {BRIDGE_PATH_MOST_BYTES} bytes")

    # Reads

    def _jobs(self):
        """The bridge's freeze and thaw jobs, every page: a page can be empty and not the last."""
        params = {"filesystem_uuid": self.uuid}
        return [job_options(job, self.mount) for job in self.client.paginate(FROZEN_JOBS, "entries", params=params, limit=PAGE_LIMIT, empty_page_ends=False)]

    def _running_deletes(self):
        params = {"filesystem_uuid": self.uuid}
        found = self.client.iterate(FROZEN_DELETES, "entries", params=params, query=IN_PROGRESS, limit=PAGE_LIMIT, empty_page_ends=False)
        return (delete_options(delete, self.mount) for delete in found)

    # Matching

    def _settings(self, priority, tier, days):
        """A thaw's settings as Qumulo Core fills them: priority STANDARD, and on Azure tier HOT, by default."""
        if self.kind == FREEZE_JOB:
            return ()
        return (priority or "STANDARD", tier or "HOT") if self.provider == AZURE else (priority or "STANDARD", days)

    def _matches(self, job):
        """Whether job is the one the task would start: its kind, paths, exclusions and settings (FR-084)."""
        params = self.params
        return (
            job["kind"] == self.kind
            and set(job["paths"]) == set(self.paths)
            and set(job["exclude"]) == set(self.exclude)
            and self._settings(job["priority"], job["tier"], job["restore_days"]) == self._settings(params["priority"], params["tier"], params["restore_days"])
        )

    def _named(self, job):
        """Whether job is one a cancel or a removal named by kind and paths acts on: the exclusions and settings are
        compared only where the task gives them (Open choice 23)."""
        params = self.params
        if job["kind"] != self.kind or set(job["paths"]) != set(self.paths):
            return False
        if self.params["exclude"] is not None and set(job["exclude"]) != set(self.exclude):
            return False
        if params["priority"] is not None and (job["priority"] or "STANDARD") != params["priority"]:
            return False
        if params["tier"] is not None and (job["tier"] or "HOT") != params["tier"]:
            return False
        return params["restore_days"] is None or job["restore_days"] == params["restore_days"]

    def _counts(self, match, listed):
        """Whether match, a matching job, counts as done (FR-085). A later job is one of the other kind with a higher ID
        that covers match; a running one decides, else a FINISHED one, and a CANCELED or FAILED one decides nothing."""
        if match["state"] not in ("IN_PROGRESS", "FINISHED"):
            return False
        if match["kind"] == FREEZE_JOB and self.provider == AWS:
            # A thaw leaves an AWS object in its archive class.
            return True
        later = [job for job in listed if job["kind"] != match["kind"] and int(job["id"]) > int(match["id"]) and _covers(job, match)]
        if any(job["state"] == "IN_PROGRESS" for job in later):
            return False
        if match["state"] == "IN_PROGRESS":
            return True
        if any(job["state"] == "FINISHED" for job in later):
            return False
        if match["kind"] == THAW_JOB and self.provider == AWS:
            until = _utc(match["copies_readable_until"])
            return until is not None and utc_now() < until
        return True

    # started

    def _plan_start(self, listed):
        if self.params["reuse_existing"]:
            counting = [job for job in listed if self._matches(job) and self._counts(job, listed)]
            if counting:
                return {"reused": max(counting, key=lambda job: int(job["id"]))}
        else:
            self._refuse_running_twin(listed)
        self._refuse_running_job(listed)
        self._refuse_running_delete()
        if self.module.check_mode:
            for path in [*self.paths, *self.exclude]:
                if attributes(self.client, path, PATH_MISSES) is None:
                    self.notes.append(f"nothing exists at {path} yet, so Qumulo Core will refuse the start unless an earlier task creates it")
        return {"request": self._request(), "highest": max((int(job["id"]) for job in listed), default=-1)}

    def _refuse_running_twin(self, listed):
        """With reuse_existing false, a running job that matches: a second would run beside it to no use, each of its
        requests billed again, so a job starts again only once the first has ended."""
        for job in listed:
            if job["state"] == "IN_PROGRESS" and self._matches(job):
                raise QumuloError(
                    f"{job['kind'].capitalize()} job {job['id']} over these paths is still in progress, and reuse_existing=false starts a job again only "
                    "once it has ended. Wait for it to end, or cancel it with state=canceled"
                )

    def _refuse_running_job(self, listed):
        """A running job that does not match and whose paths overlap the task's, its exclusions ignored (FR-086)."""
        for job in listed:
            if job["state"] == "IN_PROGRESS" and not self._matches(job) and _overlap(self.paths, job["paths"]):
                raise QumuloError(
                    f"{job['kind'].capitalize()} job {job['id']} is in progress over {', '.join(job['paths'])}; a second job would skip as busy the files "
                    "it has not finished, and act on those it has. Wait for it to end, or cancel it with state=canceled"
                )

    def _refuse_running_delete(self):
        """A running Frozen delete whose path is equal to, under or above one of the task's, unless it lies at or under
        one of the task's exclusions, as Qumulo Core refuses it (fs/bridge/frozen/overlap.c, FR-093)."""
        for delete in self._running_deletes():
            for deleted in delete["paths"]:
                if any(inside(deleted, out) for out in self.exclude):
                    continue
                root = next((path for path in self.paths if _overlap([path], [deleted])), None)
                if root is None:
                    continue
                message = f"Frozen delete {delete['id']} is deleting {deleted}; wait for it to end"
                if deleted != root and inside(deleted, root):
                    message += f", or leave {deleted} out of the job with exclude"
                raise QumuloError(message)

    def _request(self):
        """The job the task would start, in the job's shape, with no ID, state or counts yet."""
        params = self.params
        return {
            **dict.fromkeys(JOB_KEYS),
            "mount_path": self.mount,
            "kind": self.kind,
            "paths": list(self.paths),
            "exclude": list(self.exclude),
            "priority": params["priority"],
            "tier": params["tier"],
            "restore_days": params["restore_days"],
        }

    def _started(self, plan):
        if "reused" in plan:
            found = plan["reused"]
            result = {"changed": False, "job": found, "reused": True}
            if self.module._diff:
                result["diff"] = {"before": found, "after": found}
            return result
        request = plan["request"]
        result = {"changed": True, "job": request if self.module.check_mode else self.perform(plan), "reused": False}
        if self.module._diff:
            result["diff"] = {"before": {}, "after": request}
        return result

    def _body(self):
        relative = [_relative(self.mount, path) for path in self.paths]
        body = {"kind": self.kind, **({"subtree": relative[0]} if len(relative) == 1 else {"files": relative})}
        if self.exclude:
            body["exclude"] = [_relative(self.mount, path) for path in self.exclude]
        body.update({option: self.params[option] for option in ("tier", "priority", "restore_days") if self.params[option] is not None})
        return body

    def _start(self, plan):
        """One start, sent again only after Qumulo Core's answer that it serves no such bridge yet, which starts nothing;
        a lost answer is read back by listing, never sent again (FR-087)."""
        params = {"filesystem_uuid": self.uuid}
        body = self._body()
        deadline = self.client.clock() + self.params["retry_timeout"]
        resends = 0
        while True:
            try:
                answer = self.client.post(FROZEN_JOBS, params=params, body=body)
                break
            except QumuloMaybeApplied as lost:
                return self._read_back_start(lost, plan["highest"])
            except QumuloApiError as e:
                if e.status != 404 or not e.is_(NO_SUCH_JOB) or self.client.clock() + JOB_START_RESEND_SECONDS > deadline:
                    raise
            self.client.sleep(JOB_START_RESEND_SECONDS)
            resends += 1
        if resends:
            self.notes.append(f"Qumulo Core did not serve the bridge yet, as just after its create, so the start waited and was sent again {_times(resends)}")
        job_id = str(answer.data.get("id"))
        with after_writes([f"started job {job_id}"]):
            return job_options(self.client.get(FROZEN_JOB, params={**params, "id": job_id}).data, self.mount)

    def _read_back_start(self, lost, highest):
        """After a start whose answer was lost: list until a job above highest, the highest ID listed before the start,
        matches the task. IDs only grow, so such a job was started after the list."""

        def new_matching():
            found = [job for job in self._jobs() if int(job["id"]) > highest and self._matches(job)]
            return found or None

        found = poll_after_lost(self.client, lost, new_matching)
        if found is None:
            raise QumuloError(
                "no new job over these paths was listed; the start may not have reached the cluster. Run the task again: it lists first", **lost.details
            )
        newest = max(found, key=lambda job: int(job["id"]))
        others = [job["id"] for job in found if job is not newest]
        if others:
            listed = f"jobs {', '.join(others)} over these paths were" if len(others) > 1 else f"job {others[0]} over these paths was"
            self.client.warnings.append(f"{listed} also listed after the start's answer was lost; job {newest['id']}, the newest, is taken as this task's")
        note_reconciled(self.notes)
        return newest

    # canceled and absent

    def _plan_end(self, listed):
        if self.paths is None:
            wanted = _job_number(self.params["job_id"])
            matched = [job for job in listed if job["id"] == wanted]
            missing = f"the bridge at {self.mount} lists no job {self.params['job_id']}"
        else:
            matched = [job for job in listed if self._named(job)]
            missing = f"the bridge at {self.mount} lists no {self.kind} job over {', '.join(self.paths)}"
        if not matched:
            self.notes.append(missing)
        if self.state == "canceled":
            for job in matched:
                if job["state"] in ("FINISHED", "FAILED"):
                    self.notes.append(self._nothing_to_cancel(job["id"], job["state"]))
            return {"matched": matched, "act": [job for job in matched if job["state"] == "IN_PROGRESS"]}
        # The refusal comes before any removal, so a task that matches a running job removes nothing.
        for job in matched:
            if job["state"] == "IN_PROGRESS":
                raise QumuloError(f"job {job['id']} is in progress; cancel it first with state=canceled")
        return {"matched": matched, "act": matched}

    def _nothing_to_cancel(self, job_id, state):
        return f"job {job_id} is {state}, so there is nothing to cancel"

    def _ended(self, plan):
        act = plan["act"]
        if self.module.check_mode:
            return self._ended_result(bool(act), plan["matched"], act)
        if self.state == "absent":
            # A real run shows only the removals that landed: another client can remove a record first.
            removed = self.perform(plan)
            landed = [job for job in act if job["id"] in removed]
            return self._ended_result(bool(landed), landed, landed)
        read = self.perform(plan)
        # A real run shows only the cancels that landed: a job can end, or its record go, before the cancel.
        landed = [job for job in act if read.get(job["id"], {}).get("state") == "CANCELED"]
        return self._ended_result(bool(self.done), [read.get(job["id"], job) for job in plan["matched"]], landed)

    def _ended_result(self, changed, jobs, acted):
        """The result of a cancel or a removal, whose diff shows each job of acted: in check mode those the task would act
        on, in a real run those it did."""
        result = {"changed": changed, "jobs": jobs}
        if self.module._diff:
            if self.state == "canceled":
                result["diff"] = {
                    "before": {job["id"]: {"state": job["state"]} for job in acted},
                    "after": {job["id"]: {"state": "CANCELED"} for job in acted},
                }
            else:
                result["diff"] = {"before": {job["id"]: job for job in acted}, "after": {job["id"]: {} for job in acted}}
        return result

    def _cancel(self, act):
        """Cancel each running job; a cancel is safe to send again, and Qumulo Core answers 200 for a CANCELED job. A 409
        means the job ended before the cancel arrived, so it is read back by ID (FR-088). Returns each job as last read,
        by ID."""
        read = {}
        with after_writes(self.done):
            for job in act:
                params = {"filesystem_uuid": self.uuid, "id": job["id"]}
                try:
                    answer = self.client.post(FROZEN_JOB_CANCEL, params=params)
                except QumuloApiError as e:
                    if e.status == 404 and e.is_(NO_SUCH_JOB):
                        self.notes.append(f"the bridge at {self.mount} lists no job {job['id']}")
                        continue
                    if e.status != 409 or not e.is_(JOB_CONFLICT):
                        raise
                    found = self.client.get_or_none(FROZEN_JOB, params=params)
                    if found is None:
                        self.notes.append(f"the bridge at {self.mount} lists no job {job['id']}")
                    elif found.data.get("state") in ("FINISHED", "FAILED"):
                        self.notes.append(self._nothing_to_cancel(job["id"], found.data.get("state")))
                        read[job["id"]] = job_options(found.data, self.mount)
                    else:
                        raise
                    continue
                read[job["id"]] = job_options(answer.data, self.mount)
                self.done.append(f"canceled job {job['id']}")
        return read

    def _remove(self, act):
        """Remove each ended job's record. Qumulo Core's 409 for a job it is still stopping is passed on; a 404 reads as
        gone, another client's removal; a lost answer is read back by listing (FR-089). Returns the IDs of the records
        this task removed."""
        removed = set()
        with after_writes(self.done):
            for job in act:
                try:
                    self.client.delete(FROZEN_JOB, params={"filesystem_uuid": self.uuid, "id": job["id"]})
                except QumuloMaybeApplied as lost:
                    self._read_back_removal(lost, job["id"])
                except QumuloApiError as e:
                    if e.status == 404 and e.is_(NO_SUCH_JOB):
                        self.notes.append(f"the bridge at {self.mount} lists no job {job['id']}")
                        continue
                    raise
                self.done.append(f"removed job {job['id']}'s record")
                removed.add(job["id"])
        return removed

    def _read_back_removal(self, lost, job_id):
        def gone():
            return True if all(job["id"] != job_id for job in self._jobs()) else None

        if poll_after_lost(self.client, lost, gone) is None:
            raise QumuloError(f"{lost}; reading back shows the bridge at {self.mount} still lists job {job_id}", **lost.details)
        note_reconciled(self.notes)
