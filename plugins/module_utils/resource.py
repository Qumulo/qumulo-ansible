# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""Check mode, diff, create-only, write-only and verify-after-write for every resource module.

A module's area class fills in the hooks; run() is the only place that decides whether to write.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, ClassVar

from ansible_collections.qumulo.cluster.plugins.module_utils.client import (
    QumuloApiError,
    QumuloDeleted,
    QumuloError,
    QumuloMaybeApplied,
    Route,
    not_sent,
    reading_back,
)


@dataclass
class Current:
    id: str | None
    data: dict
    etag: str | None = None


class Digest(str):
    """A SECRET_READBACK value already in its comparison form, as digest() returns it."""


def digest(value):
    """The form a SECRET_READBACK value is compared in. An area may also normalize a readable secret to it."""
    if isinstance(value, Digest):
        return value
    raw = value.encode() if isinstance(value, str) else json.dumps(value, sort_keys=True).encode()
    return Digest("sha256:" + hashlib.sha256(raw).hexdigest())


ALREADY_GONE = object()  # what _check_delete and _delete return when another client had already deleted the object
RECONCILED = "write reconciled after a lost connection"  # the note of a lost write that a read showed took effect


def note_reconciled(notes):
    """Add RECONCILED to notes, once however many lost writes of the task a read showed took."""
    if RECONCILED not in notes:
        notes.append(RECONCILED)


def read_after_lost(lost, unsent, read):
    """read(), which decides whether lost, a write whose answer was lost, took, while unsent, the writes planned after
    it, wait. A read that fails fails the task as maybe applied, naming unsent."""
    with reading_back(lost, not_sent(unsent).removeprefix("; ")):
        return read()


def not_confirmed(lost, why, unsent, **details):
    """The failure of lost, a write whose answer was lost, when the read after it does not show it: why says what the
    read showed instead, and unsent names the writes planned after it."""
    return QumuloError(f"{lost}; reading back did not confirm it: {why}{not_sent(unsent)}", **{**details, "changed": True, "maybe_applied": True})


def _multiset(values):
    return sorted(json.dumps(v, sort_keys=True) for v in values or [])


class Resource:
    RETURN_KEY = ""
    CREATE_ONLY: ClassVar[frozenset[str]] = frozenset()  # drift is fixed only by recreate=true
    WRITE_ONLY: ClassVar[frozenset[str]] = frozenset()  # never readable: sent on create, or always with update_password=always
    SECRET_READBACK: ClassVar[frozenset[str]] = frozenset()  # readable secrets: compared by digest, never returned or diffed
    READ_ONLY: ClassVar[frozenset[str]] = frozenset({"id"})
    UNORDERED: ClassVar[frozenset[str]] = frozenset()

    def __init__(self, module, client):
        self.module = module
        self.client = client
        self.params = module.params
        self.notes = []
        self.wrote = True  # update() sets it False when a re-read finds nothing left to write; the result's changed follows it
        self.reread = None  # the latest read an update compared with, or a delete re-read, normalized; before_for_diff() reports it
        self.created = False  # set before create() is sent, so a lost create counts too; a create sends every key of after
        self.delete_wrote = False  # set by a delete() that changed the cluster before another client's delete, as s3_bucket's aborts do
        # The writes a create() or update() that sends several plans, in send order, each taken off by sending() as it
        # is sent: a lost write stops the rest, and the read-back's failure names them.
        self.unsent = []

    # Hooks

    def describe(self):
        return self.RETURN_KEY

    def fetch(self):
        """The object named by the module's stable key (never a server id), as a Current, or None."""
        raise NotImplementedError

    def normalize(self, current):
        """The server's shape converted to the module's option shape."""
        raise NotImplementedError

    def desired(self, before):
        """The option-shaped state the task asks for; options left unset keep before's value."""
        raise NotImplementedError

    def create(self, after):
        """after holds no READ_ONLY keys."""
        raise NotImplementedError

    def update(self, current, after, keys):
        raise NotImplementedError

    def delete(self, current):
        raise NotImplementedError

    def same(self, key, a, b):
        """Whether a, the cluster's value of key (a read, or the state before the task), satisfies b, the wanted value.

        Every caller passes them in that order, so a module may make the check one-way, as local_group does for members
        without purge: the group's members need only include the task's.
        """
        if key in self.SECRET_READBACK:
            return digest(a) == digest(b)
        if key in self.UNORDERED:
            return _multiset(a) == _multiset(b)
        return a == b

    def sending(self):
        """The next write self.unsent plans is being sent: take it off. A write sent without a plan takes nothing off."""
        if self.unsent:
            self.unsent.pop(0)

    def carry_on_after(self, lost, read):
        """What read() finds after lost, a write whose answer was lost, when it shows the write took and the writes
        self.unsent plans after it are still to send. Those were never sent, so sending them now is no resend.

        Otherwise lost, raised again for _reconcile to settle by reading back, as it does a lost last write; a read that
        fails fails the task as maybe applied, naming the writes not sent.
        """
        if not self.unsent:
            raise lost
        found = read_after_lost(lost, self.unsent, read)
        if not found:
            raise lost
        note_reconciled(self.notes)
        return found

    def settle(self, after):
        """Verify after a write by reading back; returns the observed state. Asynchronous resources override this with a wait."""
        current = self.fetch()
        if current is None:
            raise QumuloError(f"{self.describe()} is missing after the write")
        observed = self.normalize(current)
        wanted = self.verified(after)
        drift = sorted(k for k in wanted if k not in self.WRITE_ONLY | self.READ_ONLY and not self.same(k, observed.get(k), wanted[k]))
        if drift:
            shown = [k for k in drift if k not in self.SECRET_READBACK]
            raise QumuloError(
                f"{self.describe()} did not converge on {', '.join(drift)}",
                expected={k: wanted[k] for k in shown},
                observed={k: observed.get(k) for k in shown},
            )
        return observed

    def declared(self, after):
        """The keys of after that the task sets, each with the value a read must show. The rest are copies of the read
        after was built on, which may be stale.

        The value is usually after's. A module may narrow it to the part the task sets, as local_group narrows members
        without purge to the members the task names, when same() compares that key one-way.

        Every key, unless the module says which keys its options set. A module that overrides this must name every key
        that desired() changes from before: a key it changed for an unset option would be dropped from the write and from
        the read-back, while the task still reported changed.
        """
        return after

    def verified(self, after):
        """The keys the read-back after a write must show, each with the value same() compares the read with: after's,
        or the narrower one declared() gives."""
        # A create sends every key; a tenant's override seeds them from the global settings (QUIRK-115). Otherwise
        # another writer may change an undeclared key between the write and the read-back, or before a lost write.
        return after if self.created else self.declared(after)

    def deleted_subject(self):
        """What another client deleted when a read finds the object gone: the object, unless it is part of another
        object, as an ACL is of its path."""
        return self.describe()

    def settle_absent(self):
        """Wait for a delete to finish; a synchronous delete has nothing to wait for."""

    def check_delete(self, current):
        """Refuse a delete the cluster would refuse, before it is sent and in check mode too; most deletes have nothing to check."""

    # Template

    def changes(self, before, after, creating):
        always = self.params.get("update_password") == "always"
        keys = []
        for k, v in after.items():
            if k in self.READ_ONLY:
                continue
            if k in self.WRITE_ONLY:
                if v is not None and (creating or always):
                    keys.append(k)
            elif creating or not self.same(k, before.get(k), v):
                keys.append(k)
        return sorted(keys)

    def left_to_write(self, seen, after):
        """The declared keys of after that seen, the latest read, does not show. It sets self.reread to seen.

        seen is the whole object in normalize()'s shape, since the diff reports it as the state before the task.
        It compares through Resource.changes, not self.changes: a module's own changes() may also refuse on what a read
        shows, with REST lookups that would then run again on every build of a 412 retry.
        """
        # After a 412, seen is a re-read that may hold another writer's change to an undeclared key. That change stands,
        # so it is part of the state before the task, whether or not anything is left to write.
        self.reread = seen
        return Resource.changes(self, seen, self.declared(after), creating=False)

    def before_for_diff(self, first):
        """The state the diff reports as before the task: the latest read an update compared with, or a delete's re-read
        after a 412, else first, run()'s read.

        After a create it is first: directory's create sets the new directory's attributes through left_to_write, which
        compares the directory the create made.
        """
        if self.reread is None or self.created:
            return first
        return self.reread

    def run(self):
        check = self.module.check_mode
        current = self.fetch()
        before = self.normalize(current) if current else {}
        if self.params.get("state") == "absent":
            if current and self._check_delete(current) is ALREADY_GONE:
                return self.already_gone_result()
            if current and not check and self._delete(current) is ALREADY_GONE:
                return self.already_gone_result()
            return self.result(current is not None, self.before_for_diff(before), {}, [])
        after = self.desired(before)
        creating = current is None
        keys = self.changes(before, after, creating)
        blocked = [] if creating else sorted(set(keys) & self.CREATE_ONLY)
        if blocked:
            self._check_recreate(blocked, after)
        if (keys or creating) and not check:
            after = self._write(current, after, keys, creating, blocked)
        return self.result((bool(keys) or creating) and self.wrote, self.before_for_diff(before), after, keys)

    def _check_recreate(self, blocked, after):
        if not self.params.get("recreate"):
            raise QumuloError(f"{self.describe()}: {', '.join(blocked)} cannot change in place; set recreate=true to delete and recreate it")
        unknown = sorted(k for k in self.WRITE_ONLY if after.get(k) is None)
        if unknown:
            raise QumuloError(f"{self.describe()}: recreate=true needs {', '.join(unknown)}, which cannot be read back from the existing object")

    def _writable(self, after):
        return {k: v for k, v in after.items() if k not in self.READ_ONLY}

    def _write(self, current, after, keys, creating, blocked):
        """Write, then verify. A lost connection is reconciled by reading back, never by writing again."""
        if not blocked:
            return self._write_and_settle(current, after, keys, creating)
        try:
            self.delete(current)
        except QumuloMaybeApplied as lost:
            raise QumuloMaybeApplied(f"{lost}; this delete was for recreate, so the create was not attempted") from None
        try:
            self.settle_absent()
            return self._write_and_settle(None, after, keys, creating=True)
        except QumuloError as e:
            raise QumuloError(f"deleted {self.describe()} for recreate but did not recreate it: {e}", **{**e.details, "changed": True}) from None

    def _write_and_settle(self, current, after, keys, creating):
        try:
            if creating:
                self.created = True
                self.create(self._writable(after))
            else:
                self.update(current, after, keys)
        except QumuloMaybeApplied as lost:
            return self._reconcile(after, lost, keys, creating)
        except QumuloDeleted as e:
            # Not created again here: another client deleting what the task manages is a conflict for a person to see, an
            # update route cannot create, and a re-run reads afresh and creates through create(). A create reaches
            # read_modify_write only after its own first write, as directory's does, so it has changed the cluster.
            made = creating and self.wrote  # a create that found the object made by another client made nothing
            raise self.deleted_by_another_client(e, made=made) from None
        try:
            return self.settle(after)
        except QumuloError as e:
            e.details.setdefault("changed", self.wrote)
            raise

    def _reconcile(self, after, lost, keys, creating):
        # An object that exists after a lost create was made by that create; a lost update of a field
        # that cannot be read back leaves nothing to compare.
        unreadable = [] if creating else sorted(set(keys) & self.WRITE_ONLY)
        if unreadable:
            raise QumuloError(
                f"{lost}; {', '.join(unreadable)} cannot be read back, so whether the change took effect is unknown", changed=True, maybe_applied=True
            )
        try:
            observed = self.settle(after)
        except QumuloError as e:
            raise not_confirmed(lost, e, self.unsent, **e.details) from None
        note_reconciled(self.notes)  # carry_on_after may have noted a lost write it settled before a later one
        return observed

    def _check_delete(self, current):
        """check_delete(); ALREADY_GONE when one of its reads finds that another client had already deleted the object."""
        try:
            self.check_delete(current)
        except QumuloApiError as e:
            if not self._gone_after(e):
                raise
            return ALREADY_GONE
        return None

    def _delete(self, current):
        """Delete, then wait for the delete to finish; ALREADY_GONE when another client had already deleted the object."""
        try:
            self.delete(current)
        except QumuloApiError as e:
            if not self._gone_after(e):
                raise
            return ALREADY_GONE
        except QumuloDeleted:  # a re-read after a 412, by the object's id, found it gone
            return self._gone_by_name()
        except QumuloMaybeApplied as lost:
            # settle_absent is a wait everywhere but kerberos_keytab, whose turn-back-on PUT (QUIRK-161) also runs here:
            # its failure names the PUT, though it fails under "reading back failed", with changed and maybe_applied,
            # which the lost DELETE warrants either way.
            with reading_back(lost):
                self.settle_absent()
                gone = self.fetch() is None
            if not gone:
                raise QumuloError(f"{lost}; reading back shows {self.describe()} still exists", changed=True, maybe_applied=True) from None
            note_reconciled(self.notes)
            return None
        try:
            self.settle_absent()
        except QumuloError as e:
            e.details.setdefault("changed", True)
            raise
        return None

    def _gone_after(self, error):
        """Whether error, from the delete or a read made for it, is a 404 because another client deleted the object.

        A read decides: a 404 the read finds the object through is about something else, such as a route the release
        lacks, and a read that fails tells nothing, so the 404 stands then.
        """
        return error.status == 404 and self._gone()

    def _gone(self):
        """Whether a read finds the object missing."""
        try:
            return self._lookup() is None
        except QumuloError:
            return False

    def _lookup(self):
        """The object read again through the module's own lookup, by the task's name, as a Current, or None."""
        return self.fetch()

    def _gone_by_name(self):
        """ALREADY_GONE after a re-read by id answered 404, when the lookup by the task's name finds nothing too.

        An object it finds is another that holds the name now, so the delete fails with no change; a lookup that fails
        fails the task with its own error.
        """
        if self._lookup() is None:
            return ALREADY_GONE
        raise QumuloError(f"{self.deleted_subject()} was deleted by another client after this task read it, and another now holds its name; re-run the task")

    def deleted_by_another_client(self, deleted, made=False):
        """The failure of a write whose read_modify_write found the object gone (deleted, a QumuloDeleted); made when the
        task had created it first, which is a change."""
        when, what = ("created it", "the task's writes after the create were") if made else ("read it", "the task's write to it was")
        return QumuloError(
            f"{self.deleted_subject()} was deleted by another client after this task {when}, so {what} not applied; re-run the task ({deleted})",
            **{**deleted.details, **({"changed": True} if made else {})},
        )

    def moved_by_another_client(self, change, write="write to it"):
        """The failure of a retry whose re-read after a 412 shows the object under another key than the task's, such as
        after another client renamed it, or a credential whose key material another client replaced, as security_key's:
        change says how, and the write, which a delete names as "delete", is not sent, since it would change an object
        the task does not name or no longer knows."""
        return QumuloError(f"{self.describe()} {change} by another client after this task read it, so the task's {write} was not applied; re-run the task")

    def already_gone_note(self):
        return f"another client deleted {self.deleted_subject()} after this task read it"

    def already_gone_result(self):
        """The result of a state another client's delete already gave: no change, unless delete() wrote first."""
        if self.already_gone_note() not in self.notes:  # a re-read through role's fetch() may have noted it already
            self.notes.append(self.already_gone_note())
        return self.result(self.delete_wrote, {}, {}, [])

    def result(self, changed, before, after, keys):
        hidden = self.WRITE_ONLY | self.SECRET_READBACK

        def public(state):
            return {k: v for k, v in state.items() if k not in hidden}

        result = {"changed": changed, self.RETURN_KEY: public(after)}
        if self.notes:
            result["notes"] = self.notes
        if self.module._diff:
            result["diff"] = {"before": public(before), "after": public(after)}
            secret = [k for k in keys if k in hidden]
            if secret:
                result["diff"]["after_header"] = "changed, not shown: " + ", ".join(secret)
        return result


@dataclass(frozen=True)
class Field:
    """How one option of a Settings document maps to its wire key."""

    wire: str
    read: Callable[[Any], Any] | None = None  # wire value -> option value
    write: Callable[[Any], Any] | None = None  # option value -> wire value
    compare: Callable[[Any, Any], bool] | None = None  # equality, for example with a float tolerance
    unordered: bool = False


class Settings(Resource):
    """A singleton document read with GET and written with PATCH (changed keys only) or PUT (the whole document)."""

    ROUTE: ClassVar[Route]
    WRITE = "PATCH"
    FIELDS: ClassVar[dict[str, Field]] = {}
    READ_ONLY: ClassVar[frozenset[str]] = frozenset()
    route_params: dict | None = None  # ROUTE's path parameters, for a document with one per tenant

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        cls.UNORDERED = cls.UNORDERED | frozenset(name for name, field in cls.FIELDS.items() if field.unordered)

    def fetch(self):
        self._response = self.client.get(self.ROUTE)
        return Current(None, self._response.data, self._response.etag)

    @classmethod
    def options(cls, data):
        """A document the server returned, in the module's option shape, as the info modules and capture report it.

        It is normalize() without an instance, so a subclass that changes how it reads a document overrides this, not
        normalize() alone.
        """
        return {name: field.read(data[field.wire]) if field.read else data[field.wire] for name, field in cls.FIELDS.items() if field.wire in data}

    def normalize(self, current):
        return self.options(current.data)

    def seed(self, before):
        """The state the task's options go over: the document as read. A tenant's override the task creates has none to read."""
        return before

    def desired(self, before):
        return {**self.seed(before), **{name: self.params[name] for name in self.FIELDS if self.params.get(name) is not None}}

    def declared(self, after):
        return {name: after[name] for name in self.FIELDS if self.params.get(name) is not None and name in after}

    def same(self, key, a, b):
        field = self.FIELDS.get(key)
        if field and field.compare and a is not None and b is not None:
            return field.compare(a, b)
        return super().same(key, a, b)

    def wire(self, after, keys):
        """The wire keys and values of keys of after, an option-shaped state."""
        return {self.FIELDS[k].wire: self.FIELDS[k].write(after[k]) if self.FIELDS[k].write else after[k] for k in keys}

    def write_route(self):
        """The route update() writes through, whose etag policy decides If-Match: ROUTE, unless the release decides it."""
        return self.ROUTE

    def update(self, current, after, keys):
        """Write the declared keys of after that differ from the latest read, which is a re-read after each 412."""

        def build(data):
            changed = self.left_to_write(self.normalize(Current(None, data)), after)
            if not changed:
                return None
            wire = self.wire(after, changed)
            return wire if self.WRITE == "PATCH" else {**data, **wire}

        # After a 412, the re-read may show another writer already set every key; then nothing is written.
        self.wrote = self.client.read_modify_write(self.write_route(), build, method=self.WRITE, params=self.route_params, first=self._response) is not None


class Action:
    """A one-shot operation: plan() says what would happen (None for nothing); perform() does it outside check mode.

    perform() owns any reconciling after a lost connection (QumuloMaybeApplied); run() does not re-read.
    """

    RETURN_KEY = "plan"

    def __init__(self, module, client):
        self.module = module
        self.client = client
        self.params = module.params

    def plan(self):
        raise NotImplementedError

    def perform(self, plan):
        raise NotImplementedError

    def run(self):
        plan = self.plan()
        if plan is None:
            return {"changed": False}
        result = {"changed": True, self.RETURN_KEY: plan}
        if self.module._diff:
            result["diff"] = {"before": {}, "after": plan}
        if not self.module.check_mode:
            result.update(self.perform(plan) or {})
        return result
