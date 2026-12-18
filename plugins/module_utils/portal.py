# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The portal area: settings and objects that portals between clusters use.

A portal is a relationship between a spoke cluster and a hub cluster. Each side keeps its own record of it,
a spoke on the spoke and a hub on the hub, under server ids that differ between the two sides and change when
a portal is made again. The modules here find a portal by the pair of cluster UUIDs instead, and a root by its
path.

Spokes and hubs carry no ETag (G-PORTAL-ETAG), and a PATCH that repeats the stored value still rewrites the
record and re-runs its connectivity checks (QUIRK-005), so every PATCH here follows a diff.
"""

from __future__ import annotations

import posixpath
import re
from collections import Counter
from datetime import datetime, timezone
from typing import ClassVar

from ansible_collections.qumulo.cluster.plugins.module_utils.client import (
    MAX_BACKOFF,
    QumuloApiError,
    QumuloDeleted,
    QumuloError,
    QumuloMaybeApplied,
    Response,
    Route,
    reading_back,
)
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import CLUSTER_INFO_SUBSETS, FILE_ATTRIBUTES, HUBS, SPOKES, node_state
from ansible_collections.qumulo.cluster.plugins.module_utils.polling import POLL_INTERVAL, UNANSWERED, PollingResource
from ansible_collections.qumulo.cluster.plugins.module_utils.resource import Current, Field, Settings
from ansible_collections.qumulo.cluster.plugins.module_utils.version import cluster_version, require, supports

EVICTION = Route("/v1/portal/spokes/eviction-settings", ("GET", "PATCH"))
NO_ETAG = "the GET returns no ETag (G-PORTAL-ETAG); writes follow a diff, since a same-value PATCH rewrites the record (QUIRK-005)"
SPOKE = Route("/v2/portal/spokes/{id}", ("GET", "PATCH", "DELETE"), etag="omit", why=NO_ETAG)
SPOKE_ROOTS = Route("/v2/portal/spokes/{id}/roots/", ("POST",))
HUB = Route("/v2/portal/hubs/{id}", ("GET", "PATCH", "DELETE"), etag="omit", why=NO_ETAG)
HUB_ACCEPT = Route("/v2/portal/hubs/{id}/accept", ("POST",))
HUB_ROOT = Route("/v2/portal/hubs/{id}/roots/{dir}", ("POST",))
FLOAT_TOLERANCE = 1e-6

PENDING, ACCEPTED, DELETING = "PENDING", "ACCEPTED", "DELETING"
ACTIVE, DEGRADED, DISCONNECTED, INACTIVE = "ACTIVE", "DEGRADED", "DISCONNECTED", "INACTIVE"
# States of a portal on its way to another state: draining to read-only, to paused, or before deletion.
TRANSITIONS = frozenset({"QUIESCING", "PAUSING", DELETING})
# Types a hub PATCH sets on an accepted portal from Qumulo Core 7.11.0 on, each after draining the spoke: a paused spoke
# refuses its clients, and a suspended one, whose refusals say it "takes no part in portal quorum", reads INACTIVE
# (specs/005-portal-pairing, research R13).
PAUSED_OR_SUSPENDED = frozenset({"paused", "suspended"})
# The state a portal reads on its way to each type it drains toward, and what drained a paused or suspended one, as a
# refusal names it.
MOVING_TO = {"QUIESCING": "read_only", "PAUSING": "paused", "SUSPENDING": "suspended"}
DRAINED_BY = {"paused": "the pause", "suspended": "the suspension"}
# The types portal_hub refuses to set on an accepted portal that reads DISCONNECTED: with the link down, the change stays
# PAUSING or SUSPENDING, draining nothing, until the spoke is back (R13). Taking one off this set would also need
# _pending_unreachable, _pending_and_not_active and _watch_pending (fetch()'s grace, the wait for a change under way and
# settle()), and portal_pair's spoke wait and decommission, to accept that portal PAUSING or SUSPENDING and DISCONNECTED.
REFUSED_WHILE_UNREACHABLE = frozenset({"paused", "suspended"})
A_CHANGE_TO = {"paused": "a pause", "suspended": "a suspension"}
# What portal_hub tells the operator when a pause or a suspension cannot reach the spoke.
UNREACHABLE_REMEDY = "if the spoke is gone for good, delete the portal instead (state=absent with allow_data_loss=true, or the edge_rebuild role)"
# Seconds portal_hub and portal_spoke wait on a portal that reads unreachable before they refuse. Before a delete of one
# that is not DELETING: a hub portal that reads DEGRADED below Qumulo Core 7.10.3, as a 7.10.0.3 hub does for about 3.5
# seconds after a forced delete of a reachable spoke portal, or a paused or suspended portal that reads DISCONNECTED, as
# each side of a 7.11.0 pair did for up to 6 seconds as a pause settled. Before portal_hub pauses or suspends an accepted
# portal that reads DISCONNECTED, and while a pause or a suspension under way, or a pause that finished during the task,
# reads DISCONNECTED and not ACTIVE since: a 7.11.0 pair read a fresh pause PAUSING and DISCONNECTED for 5 to 8 seconds
# as it started and 3 to 6 as it settled, and the finished pause INACTIVE or DISCONNECTED for a few seconds more (R13).
# After the task's own accept or change of spoke_hosts the grace starts at the first ACTIVE read, and a pair read a
# second spell of about 17 seconds once after an accept (R13). Each reads so for good once the other side is lost or the
# link is down. Those spells were measured on containers of one host; a routed pair with data under the spoke roots is
# unmeasured. A false refusal fails the task, and with edge_rebuild_allow_data_loss forces a delete without a drain, while
# a longer grace only delays a true refusal, so 60 leaves room on a slower pair without making the refusal wait
# wait_timeout.
UNREACHABLE_GRACE = 60
# The seconds a pause_seen_at, the time portal_pair noted just before the read that showed the portal PAUSING, counts
# as the task's own read of the pause. They count from that time to the start of the wait, where the module measures
# the age once. A wait that starts later gives a pause that finished meanwhile no grace, as a task that did not see it
# under way gives none, since that pause may have finished long before the spoke dropped. A wait starts later for two
# reasons: the role's reads of the portal and of the hub's version, which the client retries for up to retry_timeout
# after a lost connection or a 502, 503 or 504 as while the hub restarts, by this spoke or, since a linear play runs
# each task on every host before the next, by another spoke in the play; and a wait that queues behind the same wait
# for other spokes, which runs one host at a time. With neither, the wait follows the read by a few tasks on the
# controller.
PAUSE_SEEN_RECENT = 120
PAUSE_SEEN_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
# datetime.UTC needs Python 3.11, and ansible-core 2.16 runs modules on the controller's Python 3.10 too.
UTC = timezone.utc  # noqa: UP017
DIRECTORY = "FS_FILE_TYPE_DIRECTORY"
BLOCKED = "blocked_by_portal_transition_error"  # a delete refused while the portal changes type


def _close(a, b):
    return abs(a - b) < FLOAT_TOLERANCE


def utc_now():
    """The time now, in UTC. The unit tests replace it."""
    return datetime.now(UTC)


class EvictionSettings(Settings):
    RETURN_KEY = "eviction_settings"
    ROUTE = EVICTION
    FIELDS: ClassVar[dict[str, Field]] = {"free_threshold": Field("free_threshold", compare=_close)}

    def __init__(self, module, client):
        super().__init__(module, client)
        want = self.params["free_threshold"]
        if not 0.0 <= want <= 1.0:
            raise QumuloError(f"free_threshold must be within [0.0, 1.0], got {want}")


def canonical_path(path, option):
    """An absolute path without a trailing slash, as the modules compare paths; the server ends directory paths with one."""
    if not path.startswith("/"):
        raise QumuloError(f"{option} must be an absolute path, not {path!r}")
    return path.rstrip("/") or "/"


def wire_type(option):
    return "PORTAL_" + option.upper()


def option_type(wire):
    return wire.removeprefix("PORTAL_").lower()


def _described_type(wire, portal):
    """option_type of a record's type; a QumuloError that names portal where the record gives none."""
    if wire is None:
        # No supported Qumulo Core release sends a portal without a type, so a rerun reads the same record and a declared type
        # would only be a guess: there is deliberately no retry and no option to declare the type.
        raise QumuloError(f"{portal} reads its type as null, so the collection cannot judge it")
    return option_type(wire)


def hosts(entries):
    return [{"address": host["address"], "port": int(host["port"])} for host in entries]


def path_of(client, file_id, poll=None):
    """The path of a directory on this cluster, from its file id; None when it no longer exists. Read once per id.

    With poll, a wait's read (Waits.poll), the read is one poll with no client retry, and UNANSWERED, not remembered,
    when it reads nothing."""
    paths = client.memo.setdefault("portal_paths", {})
    if file_id not in paths:
        if poll is None:
            found = client.get_or_none(FILE_ATTRIBUTES, params={"ref": file_id})
            attributes = found.data if found else None
        else:
            attributes = poll(FILE_ATTRIBUTES, ref=file_id)
            if attributes is UNANSWERED:
                return UNANSWERED
        paths[file_id] = canonical_path(attributes["path"], "path") if attributes else None
    return paths[file_id]


def spoke_roots(client):
    """{spoke root path: hub cluster UUID} of every spoke portal on this cluster whose root directory still exists."""
    roots = {}
    for spoke in client.get(SPOKES).data["entries"]:
        for root in spoke["roots"]:
            path = path_of(client, root["local_root"])
            if path:
                roots[path] = _lower(spoke["hub_cluster_uuid"])
    return roots


def _lower(uuid):
    """UUIDs in the shape both sides share are lower case, as the modules compare them."""
    return uuid.lower() if uuid else uuid


def _sorted_roots(roots):
    return sorted(roots, key=lambda root: (root["spoke_root"] or "", root["hub_root"] or ""))


def describe_spoke(client, spoke):
    """A spoke record in the shape both sides share. A spoke does not record where the hub reaches it."""
    return {
        "hub_cluster_uuid": _lower(spoke["hub_cluster_uuid"]),
        "spoke_cluster_uuid": _lower(node_state(client)[0]),
        "hub_hosts": hosts(spoke["hub_hosts"]),
        "spoke_hosts": None,
        "type": _described_type(spoke["type"], f"the spoke portal to hub {_lower(spoke['hub_cluster_uuid'])}"),
        "state": spoke["state"],
        "status": spoke["status"],
        "roots": _sorted_roots(
            {
                "spoke_root": path_of(client, root["local_root"]),
                # The spoke learns the hub root's path from the hub, so it is null until the hub reports it.
                "hub_root": canonical_path(root["remote_root_path"], "remote_root_path") if root.get("remote_root_path") else None,
                "authorized": bool(root["authorized"]),
            }
            for root in spoke["roots"]
        ),
    }


def describe_hub(client, hub):
    """A hub record in the shape both sides share. A hub knows its roots by hub path only."""
    roots = [(file_id, False) for file_id in hub["pending_roots"]] + [(file_id, True) for file_id in hub["authorized_roots"]]
    return {
        "hub_cluster_uuid": _lower(node_state(client)[0]),
        "spoke_cluster_uuid": _lower(hub["spoke_cluster_uuid"]),
        "hub_hosts": None,
        "spoke_hosts": hosts(hub["spoke_hosts"]),
        "type": _described_type(hub["type"], f"the hub portal for spoke {_lower(hub['spoke_cluster_uuid'])}"),
        "state": hub["state"],
        "status": hub["status"],
        "roots": _sorted_roots({"spoke_root": None, "hub_root": path_of(client, file_id), "authorized": authorized} for file_id, authorized in roots),
    }


def transitional_states(client):
    """TRANSITIONS, and SUSPENDING on the releases that have it."""
    return TRANSITIONS | ({"SUSPENDING"} if supports(client, "portal.suspending") else frozenset())


def _spokes(client):
    return {"spokes": [describe_spoke(client, spoke) for spoke in client.get(SPOKES).data["entries"]]}


def _hubs(client):
    return {"hubs": [describe_hub(client, hub) for hub in client.get(HUBS).data["entries"]]}


def hubs_of_spoke(spoke_uuid):
    """The hubs subset limited to the hub portal for spoke_uuid, whose roots alone are read."""

    def subset(client):
        entries = [hub for hub in client.get(HUBS).data["entries"] if _same_uuid(hub["spoke_cluster_uuid"], spoke_uuid)]
        return {"hubs": [describe_hub(client, hub) for hub in entries]}

    return subset


def _eviction(client):
    return {"eviction_settings": {"free_threshold": client.get(EVICTION).data["free_threshold"]}}


def _cache(client):
    # cluster_info's filesystem subset owns the read of /v1/file-system.
    return {"portal_cache_size_bytes": CLUSTER_INFO_SUBSETS["filesystem"](client)["filesystem"].get("portal_cache_size_bytes")}


# gather_subset name -> function of the client returning a dict of that subset's facts, in gathering order
PORTAL_INFO_SUBSETS = {"spokes": _spokes, "hubs": _hubs, "eviction": _eviction, "cache": _cache}


def _same_uuid(a, b):
    return (a or "").lower() == (b or "").lower()


def moved_roots(spoke_root, hub_root, roots, listed):
    """The roots of a portal, roots, that spoke_root, a listed root the portal lacks, may have become, in path order.

    A spoke root's directory cannot be deleted or renamed, but renaming a directory above it moves the root, keeping its
    own name (specs/005-portal-pairing, research R14). So a candidate has a path, the same name, the same reported hub
    root, and is not listed itself. The renamed directory is never /, so neither a moved root nor its old path lies
    directly under /.
    """
    if posixpath.dirname(spoke_root) == "/":
        return []
    name = posixpath.basename(spoke_root)
    return [
        other["spoke_root"]
        for other in roots or []
        if other["spoke_root"]
        and other["spoke_root"] not in listed
        and other["hub_root"] == hub_root
        and posixpath.basename(other["spoke_root"]) == name
        and posixpath.dirname(other["spoke_root"]) != "/"
    ]


def _root_map(roots):
    return {root["spoke_root"]: root["hub_root"] for root in roots or []}


class _Portal(PollingResource):
    """What a spoke and a hub share: the result shape, and deletes that wait out portal transitions."""

    RETURN_KEY = "portal"

    def __init__(self, module, client):
        super().__init__(module, client)
        self.portal_id = None
        self.unreachable_wait = 0  # seconds _wait_while waited on an unreachable record it then gave up on

    def _unreachable(self, record):
        """Whether this side cannot reach the other, which only a forced delete gets past."""
        return record["status"] == DISCONNECTED

    def _type(self, record):
        """The option type of a record read before normalize, failing as describe_spoke and describe_hub do where it is null."""
        return _described_type(record["type"], self.describe())

    def _refuse_disconnected(self, record):
        if self.params["state"] == "absent" and self._unreachable(record) and not self.params["allow_data_loss"]:
            kind = self._type(record)
            if kind in PAUSED_OR_SUSPENDED:
                read = f"still DISCONNECTED after {self.unreachable_wait}s" if self.unreachable_wait else "DISCONNECTED"
                raise QumuloError(
                    f"{self.describe()} is {kind} and {read}, so the {self.OTHER_SIDE} may be lost; {DRAINED_BY[kind]} "
                    "drained the spoke into the hub, so a forced delete loses no spoke writes; set allow_data_loss=true to force the delete"
                )
            raise QumuloError(f"{self.describe()} is DISCONNECTED, {self.LOSS}; set allow_data_loss=true to force the delete")

    def _going_away(self, record):
        """Whether a delete without force waits on record before it refuses: a paused or suspended portal that reads
        DISCONNECTED, which the pause drained, and which each side reads so for a few seconds as the pause settles."""
        return self._waits_to_delete() and self._unreachable(record) and self._type(record) in PAUSED_OR_SUSPENDED

    def _waits_to_delete(self):
        return self.params["state"] == "absent" and self.params["wait"] and not self.params["allow_data_loss"] and not self.module.check_mode

    def _wait_while_going_away(self, record):
        """The record once it is no longer going away, None once it is gone, or the last one read at wait_timeout, or for one
        that is not DELETING at UNREACHABLE_GRACE."""
        return self._wait_while(record, self._going_away)

    def _wait_while(self, record, still, timed_out=None):
        """As _wait_while_going_away, for any test still of the record. timed_out(record, graced), when given, fails a wait
        whose wait_timeout runs out before the grace does; graced is whether a grace was running then.

        The grace counts only polls that read the record, as portal_hub's waits after a write do: a poll that reads nothing,
        unanswered, or answered with a 5xx or not by Qumulo Core, ends it, and the next read that still holds and is
        unreachable starts it again, since a cluster that restarts drops the link and answers nothing for a while. One
        whose last poll reads nothing at wait_timeout fails as not answering or not ready, rather than on the read before."""
        start = self.client.clock()  # the first read of the unreachable record, which the caller made
        since = start  # when the grace started; None after a poll that read nothing
        answered = True
        while still(record):
            interval = POLL_INTERVAL
            if record["state"] != DELETING and since is not None:
                interval = min(interval, UNREACHABLE_GRACE - (self.client.clock() - since))
            graced = interval <= 0
            if graced or not self.waits.pause(interval):
                if not answered:
                    raise QumuloError(f"{self.describe()} is {self.waits.unread_reason()} after {self.timeout}s", changed=False)
                # The deadline wins a tie: wait_timeout counts from the start of the task, the grace from a later read.
                if timed_out and self.client.clock() >= self.deadline:
                    timed_out(record, graced=since is not None)
                # At the grace, how long the grace ran; at wait_timeout, the whole wait, though the grace restarted.
                self.unreachable_wait = round(self.client.clock() - (since if graced else start))
                return record
            polled = self._poll(self.ROUTE, id=self.portal_id)
            if polled is None:
                return None
            if polled is UNANSWERED:
                since, answered = None, False
                continue
            record, answered = polled, True
            if since is None and still(record) and self._unreachable(record):
                since = self.client.clock()
        return record

    def _patch(self, current, body):
        """PATCH body, which a diff decided, through read_modify_write for its 404 rule: a PATCH answered 404 reads the
        portal again, and a portal that is gone fails as another client's delete. The route has no ETag (G-PORTAL-ETAG), so
        no 412 and no rebuild.

        The failure is made here, inside the caller's _after_writes(), so that after an accept or an authorize it ends by
        naming them, with changed."""
        try:
            self.client.read_modify_write(self.ROUTE, lambda _data: body, method="PATCH", params={"id": current.id}, first=Response(200, current.data, None))
        except QumuloDeleted as e:
            raise self.deleted_by_another_client(e) from None

    def _forced(self, record):
        """Whether the delete is forced: for an unreachable portal, which fetch() lets through only with allow_data_loss."""
        return self._unreachable(record)

    def delete(self, current):
        """Delete, retrying while a portal transition blocks it, with force as _forced() says."""
        query = {"force": True} if self._forced(current.data) else None
        while True:
            try:
                self.client.delete(self.ROUTE, params={"id": self.portal_id}, query=query)
                return
            except QumuloMaybeApplied as lost:
                with reading_back(lost):
                    deleting = self._deleting()
                if not deleting:
                    raise lost from None
                self.notes.append("write reconciled after a lost connection")
                return
            except QumuloApiError as e:
                if not e.is_(BLOCKED):
                    raise
                if not self._pause():
                    raise QumuloError(f"{self.describe()} could not be deleted within {self.timeout}s: {e}", **{**e.details, "changed": False}) from None

    def _deleting(self):
        """After a lost DELETE: whether one read shows the portal gone or DELETING, so that the delete took."""
        record = self._poll(self.ROUTE, id=self.portal_id)
        return record is None or (record is not UNANSWERED and record["state"] == DELETING)

    def settle_absent(self):
        """Wait for the portal to be gone. One whose last poll at wait_timeout read nothing fails as not answering or not
        ready, rather than on the read before."""
        if not self.params["wait"]:
            return
        last = None
        while True:
            record = self._poll(self.ROUTE, id=self.portal_id)
            if record is None:
                return
            if record is not UNANSWERED:
                last = record
            if not self._pause():
                read = last and not self.waits.last_failed
                where = f"still {last['state']} (status {last['status']})" if read else self.waits.unread_reason()
                raise QumuloError(f"{self.describe()} is {where} after {self.timeout}s")


class PortalSpoke(_Portal):
    """portal_spoke: a spoke portal found by its hub's cluster UUID, and its roots by spoke root path."""

    ROUTE = SPOKE
    READ_ONLY = frozenset({"spoke_cluster_uuid", "spoke_hosts", "state", "status"})
    UNORDERED = frozenset({"hub_hosts"})
    LOSS = "so deleting it discards spoke writes the hub has not received"
    OTHER_SIDE = "hub"

    def __init__(self, module, client):
        super().__init__(module, client)
        self.hub_uuid = self.params["hub_cluster_uuid"].strip().lower()
        self.roots = []
        for root in self.params["roots"]:
            spoke_root = canonical_path(root["spoke_root"], "roots[].spoke_root")
            if spoke_root == "/":
                raise QumuloError("roots[].spoke_root cannot be /: the server creates the spoke root")
            self.roots.append({"spoke_root": spoke_root, "hub_root": canonical_path(root["hub_root"], "roots[].hub_root")})

    def describe(self):
        return f"the spoke portal to hub {self.hub_uuid}"

    def _forced(self, record):
        """Also, with allow_data_loss below 7.10.3, a DEGRADED portal, as PortalHub forces one there: Qumulo Core 7.10.0.3 has
        no DISCONNECTED status, and a spoke that cannot reach its hub reads its own portal DEGRADED, where a delete without
        force answers HTTP 503 since it needs the hub. A reachable spoke in trouble reads DEGRADED too, and the consent forces
        its delete as well: on Qumulo Core 7.10.0.3 a forced delete of a spoke that reached its hub removed the hub's record within
        three seconds (specs/027-core-7-10-0-3-support research, #456). Without the consent a DEGRADED portal's delete is
        sent without force, as before."""
        degraded = record["status"] == DEGRADED and not supports(self.client, "portal.disconnected")
        return super()._forced(record) or (self.params["allow_data_loss"] and degraded)

    def fetch(self):
        matches = [spoke for spoke in self.client.get(SPOKES).data["entries"] if _same_uuid(spoke["hub_cluster_uuid"], self.hub_uuid)]
        if len(matches) > 1:
            ids = ", ".join(str(spoke["id"]) for spoke in matches)
            raise QumuloError(f"this cluster has {len(matches)} spoke portals to hub {self.hub_uuid} (ids {ids}); delete all but one")
        if not matches:
            return None
        record = matches[0]
        self.portal_id = str(record["id"])
        if self._going_away(record):
            record = self._wait_while_going_away(record)
            if record is None:
                return None
        self._refuse_disconnected(record)
        return Current(self.portal_id, record)

    def normalize(self, current):
        return describe_spoke(self.client, current.data)

    def desired(self, before):
        self.before = before
        hub_hosts = hosts(self.params["hub_hosts"]) if self.params["hub_hosts"] is not None else before.get("hub_hosts")
        if hub_hosts is None:
            raise QumuloError(f"hub_hosts is needed to create the spoke portal to hub {self.hub_uuid}")
        kind = self.params["type"]
        if before and kind != before["type"]:
            if before["type"] in PAUSED_OR_SUSPENDED:
                self.notes.append(
                    f"the portal's type is {before['type']}, which the hub sets; qumulo.cluster.portal_hub changes it, and this module leaves it as it is"
                )
            else:
                self.notes.append(f"the hub decides the type of this portal, {before['type']}; change it to {kind} with qumulo.cluster.portal_hub")
            kind = before["type"]
        known = _root_map(before.get("roots"))
        roots = list(before.get("roots") or [])
        listed = {root["spoke_root"] for root in self.roots}
        for root in self.roots:
            spoke_root, hub_root = root["spoke_root"], root["hub_root"]
            if spoke_root in known:
                if known[spoke_root] not in (None, hub_root):
                    raise QumuloError(
                        f"spoke root {spoke_root} already maps to hub root {known[spoke_root]}, not {hub_root}; "
                        "a root cannot change in place, so delete the spoke portal and propose it again"
                    )
                continue
            moved = moved_roots(spoke_root, hub_root, before.get("roots"), listed)
            if moved:
                # A second root of the hub root would be authorized at once, and no module removes a single root, so the
                # task must ask for every root it keeps by listing it.
                raise QumuloError(self._moved_root_refusal(spoke_root, hub_root, moved))
            self._check_new_root(spoke_root)
            roots.append({**root, "authorized": False})
            known[spoke_root] = hub_root
        return {
            **before,
            "hub_cluster_uuid": before.get("hub_cluster_uuid", self.hub_uuid),
            "hub_hosts": hub_hosts,
            "type": kind,
            "roots": _sorted_roots(roots),
        }

    def _moved_root_refusal(self, spoke_root, hub_root, moved):
        if len(moved) == 1:
            named = f"this portal's spoke root {moved[0]} maps to hub root {hub_root} too: if it is {spoke_root}"
            in_place = f"list {moved[0]} in its place"
        else:
            paths = f"{', '.join(moved[:-1])} and {moved[-1]}"
            named = f"this portal's spoke roots {paths} map to hub root {hub_root} too: if one is {spoke_root}"
            in_place = "list it in its place"
        name = posixpath.basename(spoke_root)
        twin_listed = any(
            root["spoke_root"] != spoke_root and root["hub_root"] == hub_root and posixpath.basename(root["spoke_root"]) == name for root in self.roots
        )
        keep = ", or list them all to keep them" if len(moved) > 1 or twin_listed else ", or list both to keep both"
        rename_back = ", or rename the directory back" if self._path_is_free(posixpath.dirname(spoke_root)) else ""
        return f"spoke root {spoke_root} is new, and {named}, moved when a directory above it was renamed, {in_place}{keep}{rename_back}"

    def _path_is_free(self, path):
        """Whether nothing is at path. A path through a file answers 404 too, but it is taken."""
        try:
            self.client.get(FILE_ATTRIBUTES, params={"ref": path})
        except QumuloApiError as e:
            if e.status == 404 and not e.is_("http_not_found_error"):
                return e.is_("fs_no_such_entry_error")
            raise
        return False

    def _check_new_root(self, spoke_root):
        """Proposing cannot be retried safely (G-PORTAL-ONESHOT), so check here what the server would refuse."""
        if self.client.get_or_none(FILE_ATTRIBUTES, params={"ref": spoke_root}) is not None:
            raise QumuloError(f"spoke root {spoke_root} already exists on this cluster; the server creates it, so choose a path that does not exist")
        parent = posixpath.dirname(spoke_root)
        found = self.client.get_or_none(FILE_ATTRIBUTES, params={"ref": parent})
        if found is None or found.data.get("type") != DIRECTORY:
            raise QumuloError(f"the parent of spoke root {spoke_root}, {parent}, is not a directory on this cluster")

    def declared(self, after):
        # A spoke never changes its type, and hub_hosts the task leaves unset and roots it does not name are copies of the
        # first read, which another writer may change before the read-back.
        listed = {root["spoke_root"] for root in self.roots}
        declared = {"hub_cluster_uuid": after["hub_cluster_uuid"], "roots": [root for root in after["roots"] if root["spoke_root"] in listed]}
        if self.params["hub_hosts"] is not None:
            declared["hub_hosts"] = after["hub_hosts"]
        return declared

    def same(self, key, a, b):
        if key == "roots":
            # One-way: the read need only hold b's roots, since declared() names only the task's.
            a, b = _root_map(a), _root_map(b)
            return b.keys() <= a.keys() and all(None in (a[k], b[k]) or a[k] == b[k] for k in b)
        return super().same(key, a, b)

    def create(self, after):
        # A lost write stops the proposals after it, which cannot be retried safely (G-PORTAL-ONESHOT), so its read-back
        # names them as not sent; nothing here carries on after one.
        self.unsent = [f"propose spoke root {root['spoke_root']}" for root in after["roots"]]
        created = self.client.post(SPOKES, body={"type": wire_type(after["type"]), "hub_hosts": after["hub_hosts"]}).data
        if not _same_uuid(created["hub_cluster_uuid"], self.hub_uuid):
            self.unsent = []  # the task refuses this spoke, so its roots were never to be proposed
            self.client.delete(SPOKE, params={"id": created["id"]})
            raise QumuloError(
                f"hub_hosts reach cluster {created['hub_cluster_uuid']}, not hub_cluster_uuid {self.hub_uuid}; "
                "the spoke portal this task proposed was withdrawn"
            )
        self.done.append(f"proposed {self.describe()} (spoke id {created['id']})")
        with self._after_writes():
            self._propose(created["id"], after["roots"])

    def update(self, current, after, keys):
        known = _root_map(self.before["roots"])
        new = [root for root in after["roots"] if root["spoke_root"] not in known] if "roots" in keys else []
        self.unsent = [*(["set hub_hosts"] if "hub_hosts" in keys else []), *(f"propose spoke root {root['spoke_root']}" for root in new)]
        with self._after_writes():
            if "hub_hosts" in keys:
                self.sending()
                self._patch(current, {"hub_hosts": after["hub_hosts"]})
                self.done.append("changed hub_hosts")
            self._propose(current.id, new)

    def _propose(self, spoke_id, roots):
        for root in roots:
            self.sending()
            self.client.post(SPOKE_ROOTS, params={"id": spoke_id}, body={"spoke_root_path": root["spoke_root"], "hub_root_path": root["hub_root"]})
            self.done.append(f"proposed spoke root {root['spoke_root']}")


def _settled_status(kind):
    """The status a portal of this type settles at: INACTIVE for a suspended one, which reads so while suspended, else ACTIVE. A
    paused portal reads INACTIVE or DISCONNECTED for a few seconds after the pause before it reads ACTIVE (R13)."""
    return INACTIVE if kind == "suspended" else ACTIVE


def _settled(portal):
    return portal["status"] == _settled_status(portal["type"])


def _drained(portal):
    """The drained and drained_type keys of a failed wait whose last read is portal, in the shape the modules return: a
    portal ACCEPTED and paused or suspended was drained into the hub by that change before it settled (spec 005,
    Decision 5)."""
    if portal and portal["state"] == ACCEPTED and portal["type"] in PAUSED_OR_SUSPENDED:
        return {"drained": True, "drained_type": portal["type"]}
    return {}


def _hub_roots(roots):
    """A hub's roots as comparable pairs, counted; a root whose directory is gone has hub_root None."""
    return Counter((root["hub_root"], root["authorized"]) for root in roots or [])


def _listed(items):
    """items as prose: "a", "a and b", "a, b and c"."""
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def _host_port(host):
    address = f"[{host['address']}]" if ":" in host["address"] else host["address"]
    return f"{address}:{host['port']}"


class PortalHub(_Portal):
    """portal_hub: a hub portal found by its spoke's cluster UUID, and its roots by hub root path."""

    ROUTE = HUB
    READ_ONLY = frozenset({"hub_cluster_uuid", "hub_hosts", "status"})
    UNORDERED = frozenset({"spoke_hosts"})
    LOSS = "so a delete without force never finishes, and a forced one discards spoke writes the hub has not received (G-PORTAL-STALE)"
    OTHER_SIDE = "spoke"

    def __init__(self, module, client):
        super().__init__(module, client)
        self.spoke_uuid = self.params["spoke_cluster_uuid"].strip().lower()
        self.authorized = [canonical_path(path, "authorized_roots[]") for path in self.params["authorized_roots"]]
        self.root_ids = {}  # hub root path -> file id, for accept and authorize
        self.unsettled = False  # an unchanged portal that wait=true still has to wait for
        self.reconciling = False  # settle() is reading back after a lost write
        # When a wait first read the pause or suspension under way, or the finished pause, DISCONNECTED, and the state it
        # read then; not ACTIVE, and in no other state, since.
        self.unreachable_since = None
        self.unreachable_state = None
        self.link_coming_up = False  # this task accepted the portal or changed its spoke_hosts, and no read since has been ACTIVE
        # This task sent a pause or read the portal PAUSING, or pause_seen_at says portal_pair read it so just before the
        # task, so a finished pause finished during it.
        self.untrusted = None  # why the module did not trust pause_seen_at, which a success notes and a failure ends with
        self.pause_seen = self._pause_seen_before()
        self.suspension_seen = False  # this task read the portal SUSPENDING, which gets the grace of a change under way

    def describe(self):
        return f"the hub portal for spoke {self.spoke_uuid}"

    def _pause_seen_before(self):
        """Whether pause_seen_at names a time at most PAUSE_SEEN_RECENT seconds ago. One later than now or older is not
        trusted, and noted; a value that is not a time in PAUSE_SEEN_FORMAT is refused before any request."""
        given = self.params["pause_seen_at"]
        if given is None:
            return False
        try:
            # strptime alone takes single digits, such as 2026-1-8T1:2:3Z.
            if not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", given):
                raise ValueError(given)
            seen = datetime.strptime(given, PAUSE_SEEN_FORMAT).replace(tzinfo=UTC)
        except ValueError:
            raise QumuloError(f"pause_seen_at {given!r} is not a UTC time in the form 2026-12-08T10:00:00Z", changed=False) from None
        age = (utc_now() - seen).total_seconds()
        if 0 <= age <= PAUSE_SEEN_RECENT:
            return True
        why = "is later than the time now" if age < 0 else f"is {int(age)}s old, older than the {PAUSE_SEEN_RECENT}s the module trusts"
        self.untrusted = f"pause_seen_at {given} {why}, so the module gives a paused portal no grace for a spoke it cannot reach"
        self.notes.append(self.untrusted)
        return False

    def fetch(self):
        matches = [hub for hub in self.client.get(HUBS).data["entries"] if _same_uuid(hub["spoke_cluster_uuid"], self.spoke_uuid)]
        if len(matches) > 1:
            ids = ", ".join(str(hub["id"]) for hub in matches)
            raise QumuloError(f"this cluster has {len(matches)} hub portals for spoke {self.spoke_uuid} (ids {ids}); delete all but one")
        if not matches:
            return None
        record = matches[0]
        self.portal_id = str(record["id"])
        self._see_pause(record)
        if self._going_away(record):
            record = self._wait_while_going_away(record)
            if record is None:
                return None
        # Until a pass waits on nothing: the wait before a pause or a suspension can end on another client's change under
        # way, which these checks take as they take one the first read shows, and the wait until it has moved can end
        # ACCEPTED and DISCONNECTED again.
        while True:
            if self._pending_unreachable(record):
                if self.params["wait"] and not self.module.check_mode:
                    record = self._wait_while(record, self._pending_and_not_active, self._grace_cut_short)
                    if record is None:
                        return None
                    self._see_pause(record)
                # Without a wait at once; with one, only when the grace ran out.
                if self._pending_and_not_active(record):
                    self._refuse_pending_unreachable(record, self.unreachable_wait, changed=False)
            if self._changes_type_after(record):
                record = self._wait_until_moved(record)
            if not (self._pauses_unreachable(record) and self.params["wait"] and not self.module.check_mode):
                break
            record = self._wait_while(record, self._pauses_unreachable, self._grace_cut_short)
            if record is None:
                return None
            # The record that ends the wait may be another client's pause under way, which then finishes during the task.
            self._see_pause(record)
            if record["state"] not in MOVING_TO:
                break
        self._refuse_pausing_unreachable(record)
        self._refuse_disconnected(record)
        return Current(self.portal_id, record)

    def _pauses_unreachable(self, record):
        """Whether the task would pause or suspend an accepted portal that reads DISCONNECTED, as each side does for a few
        seconds after a change of type settles, and for good once the spoke is lost or the link between them is down."""
        named = self.params["type"]
        return (
            self.params["state"] == "present"
            and named in REFUSED_WHILE_UNREACHABLE
            and record["state"] == ACCEPTED
            and record["status"] == DISCONNECTED
            and self._type(record) != named
        )

    def _refuse_pausing_unreachable(self, record):
        """Refuse the change _pauses_unreachable names: with the link down, Qumulo Core 7.11.0 took the PATCH but stayed
        PAUSING or SUSPENDING and DISCONNECTED, draining nothing, until the link was back (R13), so the change does not
        end while the spoke is down."""
        if not self._pauses_unreachable(record):
            return
        named = self.params["type"]
        read = f"still DISCONNECTED after {self.unreachable_wait}s" if self.unreachable_wait else "DISCONNECTED"
        moving = {value: state for state, value in MOVING_TO.items()}[named]
        raise QumuloError(
            f"{self.describe()} is {read}, so the hub cannot reach the spoke: the hub takes {A_CHANGE_TO[named]} then, but "
            f"the portal stays {moving} and drains nothing until the spoke is back; restore the link and run again once both "
            f"sides read the portal ACTIVE; {UNREACHABLE_REMEDY}",
            changed=False,
        )

    def _grace_cut_short(self, record, graced):
        """Fail a wait before any write whose wait_timeout ran out before the grace: with a timeout, as the waits after a
        write fail, and not the refusal that says the hub cannot reach the spoke, since a pair that reaches it reads
        DISCONNECTED for a few seconds too. graced is whether a grace was running at the deadline."""
        if record["state"] in MOVING_TO:
            goal = f"{DRAINED_BY[MOVING_TO[record['state']]]} under way to read ACTIVE or end"
        else:
            goal = f"a status other than DISCONNECTED before {A_CHANGE_TO[self.params['type']]}"
        within = f"; wait_timeout ran out within the {UNREACHABLE_GRACE}s grace the module gives a spoke the hub cannot reach" if graced else ""
        raise QumuloError(
            f"{self.describe()} is {record['state']} (status {record['status']}, type {self._type(record)}) after {self.timeout}s; waited for {goal}{within}",
            changed=False,
        )

    def _pending_and_not_active(self, record):
        """Whether the task would wait on a pause or a suspension under way that does not read ACTIVE: PAUSING or SUSPENDING
        and DISCONNECTED, or INACTIVE, as each side reads it for a few seconds on a connected pair, and until the link is
        back when it is down, where a suspension once read INACTIVE in 240 seconds of DISCONNECTED (R13). A task that names a
        type would wait for it, and so would one that names none and waits outside check mode."""
        return (
            self.params["state"] == "present"
            and record["state"] in ("PAUSING", "SUSPENDING")
            and record["status"] != ACTIVE
            and bool(self.params["type"] or (self.params["wait"] and not self.module.check_mode))
        )

    def _pending_unreachable(self, record):
        """As _pending_and_not_active, and DISCONNECTED: the read that starts the grace."""
        return self._pending_and_not_active(record) and record["status"] == DISCONNECTED

    def _see_pause(self, record):
        if record["state"] == "PAUSING":
            self.pause_seen = True
        self.suspension_seen = self.suspension_seen or record["state"] == "SUSPENDING"

    def _paused_and_not_active(self, record):
        """Whether the wait for a paused portal to read ACTIVE reads it ACCEPTED, paused and not ACTIVE, after a pause that
        finished during this task: INACTIVE or DISCONNECTED for a few seconds once the pause has finished, and INACTIVE,
        then DISCONNECTED, for good once the spoke is lost (R13). A portal already paused at the task's first read, which
        the task did not pause, is waited for until wait_timeout, whatever type the task names: its spoke may be
        restarting, as when a baseline runs again while the edge reboots. A recent pause_seen_at is the exception: the
        pause was under way when portal_pair read it, so it finished just before the task."""
        return self.pause_seen and record["state"] == ACCEPTED and self._type(record) == "paused" and record["status"] != ACTIVE

    def _watch_pending(self, record, **details):
        """In a wait, refuse a pause or a suspension under way, or a finished pause, once it has read DISCONNECTED, and not
        ACTIVE or another state since, for UNREACHABLE_GRACE, as fetch() does a pause or a suspension under way before any
        write: the link may drop while the task waits.

        After this task's own accept or change of spoke_hosts, the grace starts only once the portal has read ACTIVE: a
        pause or a suspension sent just after the accept read DISCONNECTED or INACTIVE for up to 20 seconds on a 7.11.0 pair
        while the new link came up (R13)."""
        self._see_pause(record)
        if record["status"] == ACTIVE:
            self.link_coming_up = False
        watched = self._pending_and_not_active(record) or self._paused_and_not_active(record)
        if self.link_coming_up or not watched:
            self.unreachable_since = None
            return
        if record["state"] != self.unreachable_state:
            self.unreachable_since = None  # a read in another state ends the grace too
        now = self.client.clock()
        if self.unreachable_since is None:
            if record["status"] != DISCONNECTED:
                return
            self.unreachable_since, self.unreachable_state = now, record["state"]
        waited = now - self.unreachable_since
        if waited < UNREACHABLE_GRACE:
            return
        refuse = self._refuse_paused_unreachable if record["state"] == ACCEPTED else self._refuse_pending_unreachable
        refuse(record, round(waited), **details)

    def _grace_unanswered(self):
        """In a wait, a poll that read nothing ends the grace; the next read of DISCONNECTED starts it again. A hub
        that restarts drops the link and answers nothing for a while, so the time it did not answer says nothing of the link;
        wait_timeout bounds the wait."""
        self.unreachable_since = None

    @staticmethod
    def _read_since(record, waited):
        """How a refusal says the portal reads: waited is how long it has read DISCONNECTED, and not ACTIVE since."""
        if not waited:
            return "DISCONNECTED"
        if record["status"] == DISCONNECTED:
            return f"still DISCONNECTED after {waited}s"
        return f"{record['status']}, and not ACTIVE since it read DISCONNECTED {waited}s ago"

    def _refuse_paused_unreachable(self, record, waited, **details):
        """Refuse a finished pause whose spoke the hub cannot reach, rather than wait wait_timeout for an ACTIVE read that
        comes only once the link is back."""
        raise QumuloError(
            f"{self.describe()} is ACCEPTED, paused and {self._read_since(record, waited)}, so the hub cannot reach the spoke: "
            "the pause has drained the spoke into the hub, so a forced delete loses no spoke writes; restore the link and run "
            f"again once both sides read the portal ACTIVE; {UNREACHABLE_REMEDY}",
            drained=True,
            drained_type="paused",
            **details,
        )

    def _refuse_pending_unreachable(self, record, waited, **details):
        """Refuse a pause or a suspension under way whose spoke the hub cannot reach, rather than wait wait_timeout for a
        change that ends only once the link is back. waited is how long it has read DISCONNECTED, and not ACTIVE since."""
        read = self._read_since(record, waited)
        raise QumuloError(
            f"{self.describe()} is {record['state']} and {read}, so the hub cannot reach the spoke: "
            f"{DRAINED_BY[MOVING_TO[record['state']]]} it took is pending, drains nothing until the spoke is back, and "
            f"completes once the link returns; restore the link and run again once the change has completed; {UNREACHABLE_REMEDY}",
            **details,
        )

    def _changes_type_after(self, record):
        """Whether the task names a type other than the one a drain, a pause or a suspension under way is taking the portal to.

        Until the change settles, the hub reads the portal read-only within seconds if it was read-write and the link is
        up, else its old type, and no pair tried a PATCH meanwhile (R13), so the change waits; check mode reports it
        without waiting.
        """
        moving_to = MOVING_TO.get(record["state"])
        named = self.params["type"]
        if self.params["state"] != "present" or not named or moving_to in (None, named) or self.module.check_mode:
            return False
        if not self.params["wait"]:
            raise QumuloError(
                f"{self.describe()} is {record['state']}, on its way to {moving_to}, and its type can change to {named} only once it "
                "is ACCEPTED; run with wait=true, or again once it is ACCEPTED",
                changed=False,
            )
        return True

    def _wait_until_moved(self, record):
        """The first record read that is no longer QUIESCING, PAUSING or SUSPENDING, within wait_timeout. One whose last poll
        at wait_timeout read nothing fails as not answering or not ready, rather than on the read before."""
        while record["state"] in MOVING_TO:
            if not self._pause():
                where = self.waits.unread_reason() if self.waits.last_failed else f"still {record['state']}"
                raise QumuloError(f"{self.describe()} is {where} after {self.timeout}s; its type changes once it is ACCEPTED", changed=False)
            polled = self._poll(HUB, id=self.portal_id)
            if polled is None:
                raise QumuloError(f"{self.describe()} is gone; the spoke deleted it while its type was changing", changed=False)
            if polled is UNANSWERED:
                self._grace_unanswered()
            else:
                record = polled
                # On answered reads only, the one that ends the loop included: it ends the grace, so the task's own change
                # after this wait gets a grace of its own.
                self._watch_pending(record, changed=False)
        return record

    def _unreachable(self, record):
        """DISCONNECTED, or below 7.10.3 DEGRADED, which the collection takes as unreachable there; Qumulo Core 7.10.0.3 reads
        a reachable spoke in trouble DEGRADED too."""
        status = record["status"]
        return status == DISCONNECTED or (status == DEGRADED and not supports(self.client, "portal.disconnected"))

    def _refuse_disconnected(self, record):
        if record["status"] != DEGRADED:
            super()._refuse_disconnected(record)
        elif self.params["state"] == "absent" and self._unreachable(record) and not self.params["allow_data_loss"]:
            read = f"is still DEGRADED after {self.unreachable_wait}s" if self.unreachable_wait else "is DEGRADED"
            raise QumuloError(
                f"{self.describe()} {read}, and the hub runs Qumulo Core {cluster_version(self.client)}, below 7.10.3, where the "
                "collection takes DEGRADED as a spoke the hub cannot reach (Qumulo Core 7.10.0.3 has no DISCONNECTED status and "
                "reads a lost spoke and a reachable spoke in trouble alike as DEGRADED), so whether the spoke is lost is not known; "
                "if it is, a delete without force never finishes, and a forced one discards spoke writes the hub has not received "
                "(G-PORTAL-STALE); set allow_data_loss=true to force the delete"
            )

    def _going_away(self, record):
        """As for any portal; also unreachable and DELETING, as a hub portal reads for a few seconds after its spoke's delete,
        or for good after a delete without force. Below 7.10.3 any unreachable one: there it reads ACCEPTED and DEGRADED for a
        few seconds after a forced delete of a reachable spoke portal."""
        deleting_or_degraded = record["state"] == DELETING or record["status"] == DEGRADED
        return super()._going_away(record) or (self._waits_to_delete() and self._unreachable(record) and deleting_or_degraded)

    def normalize(self, current):
        for file_id in [*current.data["pending_roots"], *current.data["authorized_roots"]]:
            self.root_ids[path_of(self.client, file_id)] = file_id
        return describe_hub(self.client, current.data)

    def desired(self, before):
        self.before = before
        if self.params["type"] in PAUSED_OR_SUSPENDED:
            try:
                require(self.client, "portal.paused_suspended", f"type {self.params['type']}")
            except QumuloError as e:
                e.details.setdefault("changed", False)
                raise
        spoke_hosts = hosts(self.params["spoke_hosts"]) if self.params["spoke_hosts"] is not None else before.get("spoke_hosts")
        if not before:
            # Only a check-mode run predicts the accept; in a real run, create() fails after this.
            self.notes.append(f"spoke {self.spoke_uuid} has proposed no portal to this hub yet; qumulo.cluster.portal_spoke on the spoke proposes it")
            predicted = {
                "spoke_cluster_uuid": self.spoke_uuid,
                "spoke_hosts": spoke_hosts,
                "type": self.params["type"],
                "state": ACCEPTED,
                "roots": [{"spoke_root": None, "hub_root": path, "authorized": True} for path in self.authorized],
            }
            return {key: value for key, value in predicted.items() if value is not None}
        state = before["state"]
        if state == DELETING:
            raise QumuloError(f"{self.describe()} is being deleted; wait until it is gone, then propose it again from the spoke")
        if state == PENDING:
            if self.params["spoke_hosts"] is None:
                raise QumuloError(f"spoke_hosts is needed to accept {self.describe()}")
            state = ACCEPTED  # accepting is the one change that moves the state
        roots = {root["hub_root"]: dict(root) for root in before["roots"]}
        for path in self.authorized:
            if path not in roots:
                raise QumuloError(self._not_proposed(path, roots))
            roots[path]["authorized"] = True
        if self.params["type"] == "read_only" and before["type"] != "read_only":
            require(self.client, "portal.drain", "a change of type to read_only")
        settling = state in transitional_states(self.client) or not _settled(before)
        self.unsettled = settling and self.params["wait"] and not self.module.check_mode
        return {
            **before,
            "spoke_hosts": spoke_hosts,
            "type": self.params["type"] or before["type"],
            "state": state,
            "roots": _sorted_roots(roots.values()),
        }

    def _not_proposed(self, path, roots):
        """The refusal of a hub root the spoke has not proposed."""
        refusal = f"hub root {path} is not proposed by spoke {self.spoke_uuid}"
        # portal_spoke passes a spoke root proposed with another hub root until the spoke learns the root's hub path
        # from the hub, which a Qumulo Core 7.10.0.3 spoke never reports. So the root meant for path may be among these.
        others = sorted(other for other in roots if other is not None and other not in self.authorized)
        if not others:
            return f"{refusal}; propose it with qumulo.cluster.portal_spoke on the spoke first"
        why = ""
        if not supports(self.client, "portal.remote_root_path"):
            why = (
                f"a spoke on Qumulo Core {cluster_version(self.client)} does not report the hub root each spoke root was proposed "
                "with, so qumulo.cluster.portal_spoke cannot tell when its listed hub_root differs; "
            )
        return (
            f"{refusal}; the spoke proposed {', '.join(others)}, which this task does not list; {why}"
            f"if the spoke root meant for {path} was proposed with another hub root, either list that hub root in place of {path}, "
            f"or, since a root cannot change in place, delete the spoke portal and propose it again with {path}; "
            f"otherwise propose {path} with qumulo.cluster.portal_spoke on the spoke first"
        )

    def declared(self, after):
        # An unset type is not declared, since a drain shows the old type for a while after it starts. spoke_hosts the task
        # leaves unset and roots it does not authorize are copies of the first read, which another writer may change before
        # the read-back.
        options = [key for key in ("spoke_hosts", "type") if self.params[key] is not None]
        authorized = set(self.authorized)
        return {
            "spoke_cluster_uuid": after["spoke_cluster_uuid"],
            "state": after["state"],
            "roots": [root for root in after["roots"] if root["hub_root"] in authorized],
            **{key: after[key] for key in options},
        }

    def same(self, key, a, b):
        if key == "roots":
            # One-way: the read need only hold b's roots, since declared() names only the task's.
            return not _hub_roots(b) - _hub_roots(a)
        return super().same(key, a, b)

    def changes(self, before, after, creating):
        keys = super().changes(before, after, creating)
        # A portal PAUSING or SUSPENDING reads its old type, or read_only, until it settles as the type it is moving to.
        if MOVING_TO.get(before.get("state")) == after.get("type"):
            keys = [key for key in keys if key != "type"]
        return keys

    def run(self):
        """As Resource.run(), and with wait=true an unchanged portal that is still settling is waited for too. A failure
        of a task whose pause_seen_at was not trusted ends saying why, since its notes reach only a result that succeeds,
        and the wait that runs to wait_timeout for want of the grace is the failure the reason explains. One that sent or
        read the pause itself gave the grace all the same, and one that read a suspension under way gave that the grace,
        so their failures do not say the module gave none."""
        try:
            return self._run_and_settle()
        except QumuloError as e:
            if self.untrusted is None or self.pause_seen or self.suspension_seen:
                raise
            raise QumuloError(f"{e}; {self.untrusted}", **e.details) from None

    def _run_and_settle(self):
        result = super().run()
        if self.unsettled and not result["changed"]:
            try:
                result[self.RETURN_KEY] = self.settle(result[self.RETURN_KEY])
            except QumuloError as e:
                e.details.setdefault("changed", False)
                raise
        return result

    def create(self, after):
        raise QumuloError(f"spoke {self.spoke_uuid} has proposed no portal to this hub; run qumulo.cluster.portal_spoke on the spoke first")

    def update(self, current, after, keys):
        accepting = "state" in keys
        newly = [] if accepting else [root["hub_root"] for root in after["roots"] if root["authorized"] and not self._authorized(root["hub_root"])]
        # The accept sends spoke_hosts itself.
        patched = [key for key in ("spoke_hosts", "type") if key in keys and not (accepting and key == "spoke_hosts")]
        self.unsent = [
            *(["accept the portal"] if accepting else []),
            *(f"authorize hub root {path}" for path in newly),
            *([f"set {_listed(patched)}"] if patched else []),
        ]
        # The task's own writes give the wait after them a grace of their own.
        self.unreachable_since = None
        self.pause_seen = self.pause_seen or ("type" in patched and after["type"] == "paused")
        with self._after_writes():
            if accepting:
                authorized = [self.root_ids[root["hub_root"]] for root in after["roots"] if root["authorized"]]
                self.link_coming_up = True
                self.sending()
                try:
                    self.client.post(HUB_ACCEPT, params={"id": current.id}, body={"spoke_hosts": after["spoke_hosts"], "authorized_roots": authorized})
                except QumuloMaybeApplied as lost:
                    found = self._carry_on_after(lost, after, lambda record: self._accepted_as_sent(record, authorized, after["spoke_hosts"]))
                    patched = self._left_to_patch(found, patched, after)
                self.done.append("accepted the portal")
            for path in newly:
                self.sending()
                file_id = self.root_ids[path]
                try:
                    self.client.post(HUB_ROOT, params={"id": current.id, "dir": file_id})
                except QumuloMaybeApplied as lost:
                    # Not into a pause or a suspension of a portal that reads DISCONNECTED, which fetch() refuses before
                    # any write. A run that accepts a portal and pauses it reads DISCONNECTED while the link comes up, and
                    # is not refused, so the accept above has no such check.
                    found = self._carry_on_after(
                        lost, after, lambda record, file_id=file_id: file_id in record["authorized_roots"] and not self._pauses_unreachable(record)
                    )
                    patched = self._left_to_patch(found, patched, after)
                self.done.append(f"authorized hub root {path}")
            if patched:
                self.link_coming_up = self.link_coming_up or "spoke_hosts" in patched
                self.sending()
                self._patch(current, {key: wire_type(after[key]) if key == "type" else after[key] for key in patched})

    def _carry_on_after(self, lost, after, took):
        """Go on to the writes planned after lost, a lost accept or root authorization, when one read of the portal shows
        it took, as took(record) says, and the portal in after's state, the one the task planned those writes for. A
        portal another client has set moving since, or is deleting, stops them, as does a read that does not show the
        write: the read-back after the lost write then names them as not sent. The read waits until it is answered, as
        _read_until_answered says. Returns the record it read."""

        def read():
            found = self._read_until_answered()
            return found if found is not None and found["state"] == after["state"] and took(found) else None

        return self.carry_on_after(lost, read)

    def _left_to_patch(self, record, patched, after):
        """The keys of patched that record, the read after a lost write, does not show yet: another client may have set
        one meanwhile, and every PATCH here follows a diff (QUIRK-005). The PATCH self.unsent plans last names only these,
        and is taken off when none is left."""
        shown = {"spoke_hosts": hosts(record["spoke_hosts"]), "type": option_type(record["type"]) if record["type"] else None}
        left = [key for key in patched if not self.same(key, shown[key], after[key])]
        if left != patched:
            self.unsent[-1:] = [f"set {_listed(left)}"] if left else []
        return left

    def _accepted_as_sent(self, record, authorized, spoke_hosts):
        """Whether record, ACCEPTED, shows the accept this task sent: each root it authorized and its spoke_hosts. Another
        client's accept of the same portal reads ACCEPTED too."""
        return set(authorized) <= set(record["authorized_roots"]) and self.same("spoke_hosts", hosts(record["spoke_hosts"]), spoke_hosts)

    def _authorized(self, path):
        return any(root["hub_root"] == path and root["authorized"] for root in self.before["roots"])

    def _reconcile(self, after, lost, keys, creating):
        self.reconciling = True
        return super()._reconcile(after, lost, keys, creating)

    def settle(self, after):
        """Wait until the portal is ACCEPTED and settled with what the task declares; with wait=false, read it once. After a
        lost write, fail unless the first answered read shows the write, with wait=false, or when the lost write stopped
        writes planned after it."""
        after = self.verified(after)
        if not self.params["wait"]:
            return self._read_once(after)
        compared = [key for key in after if key != "state"]
        # A lost write stopped the writes planned after it, so a wait cannot bring what they would have set: the first
        # answered read must already show them, as another client's change may.
        unconfirmed = self.reconciling and bool(self.unsent)
        last = None
        while True:
            record = self._poll(HUB, id=self.portal_id)
            if record is None:
                raise QumuloError(f"{self.describe()} is missing after the write")
            if record is not UNANSWERED and not self._root_paths_polled(record):
                record = UNANSWERED
            if record is UNANSWERED:
                self._grace_unanswered()
            else:
                observed = self.normalize(Current(self.portal_id, record))
                if unconfirmed:
                    self._check_written(observed, after)
                    # The read shows what the unsent writes would have set, so none is left for the failure to name.
                    unconfirmed, self.unsent = False, []
                self._check_state(record["state"])
                # The caller decides changed: a write before this wait, or none.
                self._watch_pending(record)
                if record["state"] == ACCEPTED and _settled(observed) and all(self.same(k, observed.get(k), after[k]) for k in compared):
                    return observed
                last = observed
            if not self._pause():
                # A wait whose last poll read nothing fails as not answering, keeping the drain an answered read showed.
                raise QumuloError(self._timed_out(None if self.waits.last_failed else last, after), **_drained(last))

    def _root_paths_polled(self, record):
        """Whether a poll read the path of each root of record that no read has yet, as one another client proposed during
        the wait: a poll with no client retry, as a wait reads, so that a hub that restarts neither holds the wait in the
        client's retries nor fails it with a gateway's answer. One that reads nothing makes the whole poll read nothing."""
        file_ids = [*record["pending_roots"], *record["authorized_roots"]]
        return all(path_of(self.client, file_id, self._poll) is not UNANSWERED for file_id in file_ids)

    def _read_until_answered(self):
        """The portal, or None once it is gone, from one read until retry_timeout, as the client retries any request,
        rather than a poll until wait_timeout. It waits through what a wait's poll does: no answer, a 5xx, and an answer
        not from Qumulo Core, since an accept or a change of type makes the hub briefly unavailable (spec 005)."""
        limit = self.params["retry_timeout"]
        deadline = self.client.clock() + limit
        delay = 1.0
        while (found := self._poll(HUB, id=self.portal_id)) is UNANSWERED:
            left = deadline - self.client.clock()
            if left <= 0:
                raise QumuloError(f"{self.describe()} is {self.waits.unread_reason()} after {limit}s")
            self.client.sleep(min(delay, MAX_BACKOFF, left))
            delay *= 2
        return found

    def _read_once(self, after):
        """The read a run without wait makes after its write: one read until it is answered, as _read_until_answered says."""
        found = self._read_until_answered()
        if found is None:
            raise QumuloError(f"{self.describe()} is missing after the write")
        observed = self.normalize(Current(self.portal_id, found))
        if self.reconciling:
            self._check_written(observed, after)
        return observed

    def _check_written(self, observed, after):
        """Refuse the first answered read after a lost write, as settle() compares it, when it does not show what the task
        declared."""
        drift = sorted(key for key in after if not self._shows(key, observed, after[key]))
        if not drift:
            return
        shown = {key: observed.get(key) for key in drift}
        moving_to = MOVING_TO.get(observed["state"])
        where = ""
        if "type" in drift and moving_to:
            # The type a portal reads under way is not where it is going, so the two would read alike without its state.
            shown["state"] = observed["state"]
            where = f": it is {observed['state']}, on its way to {moving_to}"
        raise QumuloError(f"{self.describe()} did not converge on {', '.join(drift)}{where}", expected={key: after[key] for key in drift}, observed=shown)

    def _shows(self, key, observed, wanted):
        """Whether observed shows a write of wanted to key before the portal settles: one past PENDING was accepted, and one
        draining toward the declared type took the PATCH that set it. A portal under way is judged by where it is going,
        since the type it reads meanwhile is its old one, or read_only on its way from read_write to paused or suspended."""
        if key == "state":
            return observed["state"] not in (PENDING, DELETING)
        if key == "type":
            return wanted == (MOVING_TO.get(observed["state"]) or observed["type"])
        return self.same(key, observed.get(key), wanted)

    def _timed_out(self, last, after):
        """The failure of a wait that ran out: the last read, or None for not answering, and what the wait was for that it
        did not show."""
        if "type" in after:
            goal = f"ACCEPTED and {_settled_status(after['type'])} as {after['type']}"
        else:
            goal = "ACCEPTED and ACTIVE, or INACTIVE once suspended"
        if last is None:
            return f"{self.describe()} is {self.waits.unread_reason()} after {self.timeout}s; waited for {goal}"
        lacking = []
        if "roots" in after:
            missing = sorted({pair[0] for pair in _hub_roots(after["roots"]) - _hub_roots(last["roots"])})
            if missing:
                lacking.append(f"hub root{'s' if len(missing) > 1 else ''} {_listed(missing)} authorized")
        if "spoke_hosts" in after and not self.same("spoke_hosts", last["spoke_hosts"], after["spoke_hosts"]):
            lacking.append(f"spoke_hosts {', '.join(_host_port(host) for host in after['spoke_hosts'])}")
        waited = f"{' and '.join(lacking)}, and for {goal}" if lacking else goal
        return f"{self.describe()} is {last['state']} (status {last['status']}, type {last['type']}) after {self.timeout}s; waited for {waited}"

    def _check_state(self, state):
        if state not in {PENDING, ACCEPTED} | transitional_states(self.client):
            raise QumuloError(f"{self.describe()} reports state {state}, which Qumulo Core {cluster_version(self.client)} does not have")

    def delete(self, current):
        """A hub portal already DELETING needs only the wait, unless its spoke is gone and only force ends it."""
        if current.data["state"] == DELETING and not self._unreachable(current.data):
            return
        super().delete(current)
