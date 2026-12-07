# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The filesystem area: the file system settings, and facts about the file system, each read through the area that owns it."""

from __future__ import annotations

from ansible_collections.qumulo.cluster.plugins.module_utils.client import QumuloMaybeApplied, Route, after_writes
from ansible_collections.qumulo.cluster.plugins.module_utils.cluster import CLUSTER_INFO_SUBSETS
from ansible_collections.qumulo.cluster.plugins.module_utils.files import attributes, check_file_terms, directory_options, find_files
from ansible_collections.qumulo.cluster.plugins.module_utils.identity import IdentityResolver
from ansible_collections.qumulo.cluster.plugins.module_utils.quotas import quota_statuses
from ansible_collections.qumulo.cluster.plugins.module_utils.resource import Current, Resource


def _capacity(client):
    return {"capacity": CLUSTER_INFO_SUBSETS["filesystem"](client)["filesystem"]}


def _root(client):
    return {"root": directory_options(IdentityResolver(client), "/", attributes(client, "/").data)}


def _quotas(client):
    return {"quotas": quota_statuses(client)}


# gather_subset name -> function of the client returning a dict of that subset's facts
FILESYSTEM_INFO_SUBSETS = {"capacity": _capacity, "root": _root, "quotas": _quotas}


def filesystem_lookups(params):
    """The lookups filesystem_info was asked for, as more subsets; a term outside its grammar raises QumuloError here."""
    terms = params["find_files"]
    if not terms:
        return {}
    check_file_terms(terms)
    return {"found_files": lambda client: {"found_files": find_files(client, terms)}}


# The file system settings live in three documents; each option is one wire key of one of them.
PERMISSIONS = Route("/v1/file-system/settings/permissions", ("GET", "PUT"))  # carries no ETag
ATIME = Route("/v1/file-system/settings/atime", ("GET", "PATCH"))
NOTIFY = Route("/v1/file-system/settings/notify", ("GET", "PUT"))
SETTINGS_DOCUMENTS = ((PERMISSIONS, "PUT"), (ATIME, "PATCH"), (NOTIFY, "PUT"))
SETTINGS_FIELDS = {
    "permissions_mode": (PERMISSIONS, "mode"),
    "atime_enabled": (ATIME, "enabled"),
    "atime_granularity": (ATIME, "granularity"),
    "notify_recursive_mode": (NOTIFY, "recursive_mode"),
}
PERMISSIONS_MODES = ("NATIVE", "CROSS_PROTOCOL", "CROSS_PROTOCOL_POSIX_PRIORITY")


def _document_name(route):
    return route.path.rsplit("/", 1)[-1]


def settings_options(documents):
    """{route path: document} in the option shape of filesystem_settings."""
    return {option: documents[route.path][wire] for option, (route, wire) in SETTINGS_FIELDS.items() if wire in documents[route.path]}


class FilesystemSettings(Resource):
    RETURN_KEY = "filesystem_settings"
    READ_ONLY = frozenset()

    def describe(self):
        return "the file system settings"

    def fetch(self):
        self._responses = {route.path: self.client.get(route) for route, _method in SETTINGS_DOCUMENTS}
        return Current(None, {path: response.data for path, response in self._responses.items()})

    def normalize(self, current):
        return settings_options(current.data)

    def desired(self, before):
        return {**before, **{option: self.params[option] for option in SETTINGS_FIELDS if self.params.get(option) is not None}}

    def declared(self, after):
        return {option: after[option] for option in SETTINGS_FIELDS if self.params.get(option) is not None}

    def update(self, current, after, keys):
        declared = self.declared(after)
        latest = dict(current.data)  # route path -> the latest read of that document, which its write is built on
        documents = [(route, method) for route, method in SETTINGS_DOCUMENTS if any(SETTINGS_FIELDS[option][0] is route for option in keys)]
        self.unsent = [f"write the {_document_name(route)} settings" for route, _method in documents]
        done = []
        for route, method in documents:
            self.sending()
            # Each write compares the task's options of this document with its latest read, so a re-read after a
            # 412 leaves another writer's change to any other option standing and puts back one the task sets.
            options = [option for option in declared if SETTINGS_FIELDS[option][0] is route]
            try:
                with after_writes(done):
                    wrote = self._write_document(route, method, options, after, latest)
            except QumuloMaybeApplied as lost:
                # latest keeps the read the lost write was built on: the read after it would show the task's own values
                # as the state before the task.
                self.carry_on_after(lost, lambda route=route, options=options: self._showing(route, options, after))
                wrote = True
            if wrote:
                done.append(f"written the {_document_name(route)} settings")
        if done:  # a re-read after a 412 may hold another writer's change to an option the task leaves unset
            self.reread = self.normalize(Current(None, latest))
        else:  # after a 412, the re-reads showed another writer had set every option the task sets
            self.wrote, self.reread = False, self.normalize(self.fetch())

    def _showing(self, route, options, after):
        """Whether the document route, as read now, holds after's value of every option of options."""
        data = self.client.get(route).data
        return all(data.get(SETTINGS_FIELDS[option][1]) == after[option] for option in options)

    def _write_document(self, route, method, options, after, latest):
        def build(data):
            latest[route.path] = data
            wire = {SETTINGS_FIELDS[option][1]: after[option] for option in options if data.get(SETTINGS_FIELDS[option][1]) != after[option]}
            if not wire:
                return None
            return wire if method == "PATCH" else {**data, **wire}

        return self.client.read_modify_write(route, build, method=method, first=self._responses[route.path]) is not None
