<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# API contract tests

These tests compare what the collection sends with the OpenAPI document a Qumulo cluster serves at `/openapi.json`. They catch a route that a release drops or renames, a request field whose name or type changes, and a documentation mismatch that a release fixes, which makes its workaround reviewable.

## What they check

- `test_every_route_exists`: every `Route` assigned at the top level of a file in `plugins/module_utils/` is in the document, for each method it declares. Path parameters match by position, so `{id}` matches `{share_id}`.
- `test_wire_fields_match_the_request_schema`: the fields each write sends, declared in `wire_fields.yml`, are in the request schema with a compatible type, and every field the schema requires is sent. Entries in `known_mismatches.yml` that apply to the server's release, by their `since` and `before`, are skipped.
- `test_known_mismatches_still_mismatch`: every entry in `known_mismatches.yml` still describes the document. When one fails, the document has been fixed: review the workaround, then remove the entry.
- `test_error_answers.py`, marker `error_answers`: how a live cluster answers what does not exist. A made-up route (with and without a session), a path outside the API, two routes the build lacks (the share route and the node-state route one API version up) and a missing file, share, export, tenant and role must each answer 404 with a JSON body that names an `error_class`. The node state must answer a JSON object, and the metrics route, asked for as text, its text. The client takes a 404 without an error class, and a 2xx answer that is not JSON, for something in front of the cluster, a cluster that is not ready (`docs/explanation/authentication.md`), so these tests check that Core answers so on each build. They send through `UrlsTransport` and read the answers raw, because `QumuloClient.request()` would turn a 404 without an error class into `QumuloNotReady`. A failure names the request, `GET <path>` and for a 404 probe its label, with the status and content type, never the body. Unlike the checks above, they need no OpenAPI document, so they run on the container image too.

The other tests need no cluster. They check that every POST, PUT and PATCH route has an entry in `wire_fields.yml`, that both YAML files are well formed, and that the checks in `openapi_checks.py` behave as intended on small inline documents. `test_document_source.py` checks where the document comes from, and runs the three document checks above against a document it builds from the routes, `wire_fields.yml` and the ledger. CI's `tools` job runs these on every pull request.

## Running them

```sh
task contract
```

`task contract` runs the error-answers check with the others; `task contract -- -m error_answers` runs it alone, and `-m "not error_answers"` leaves it out, as the lanes' blocking step does. The lanes run it as an advisory step of its own. It skips without a cluster and with `--spec-file`, since it needs a live cluster.

The document comes from the first of:

1. `--spec-file FILE`, a document saved earlier, as in `task contract -- --spec-file ~/openapi-7.10.3.json --server-version 7.10.3`. `--server-version` names the release the document is from, for ledger entries that apply only from a release (`since`), only before one (`before`), or both. Without it, an entry that has either does not apply, a check that would have used it says to pass `--server-version`, and `test_known_mismatches_still_mismatch` skips it.
2. The cluster named by the connection environment variables the modules use: `QUMULO_API_HOST`, `QUMULO_API_PORT`, `QUMULO_VALIDATE_CERTS`, `QUMULO_CA_PATH`, and `QUMULO_API_PASSWORD` or `QUMULO_API_TOKEN`.
3. The cluster in `tests/integration/integration_config.yml`, which `task edge:up` writes. The integration workflow's `edge` job runs the tests this way.

Without any of them, the tests that need the document are skipped, and the run ends with a line that starts `skipped: no cluster`. With `QUMULO_CONTRACT_REQUIRE_CLUSTER=1`, which the integration workflow sets, a missing cluster is an error instead. A cluster that answers but serves no document, as the Qumulo Core 7.10.3 docker image does (404 or 500 on both `/openapi.json` and `/v1/openapi.json`, gap G-CONTAINER-OPENAPI in `docs/reference/gaps.yml`), skips those tests too, and the run ends with `skipped: the cluster serves no OpenAPI document`, even under `QUMULO_CONTRACT_REQUIRE_CLUSTER=1`. On the container, then, only the tests that need no document run; the others need a full cluster or a `--spec-file`. With `QUMULO_CONTRACT_REQUIRE_DOCUMENT=1`, for a lane that runs a full cluster, a cluster that serves no document is an error. `/openapi.json` needs no login, but a cluster is used only when credentials are set, as for an integration run.

The document is held in memory, and a failing test's output never shows it: the fixture's repr gives only its number of paths, a problem names only what the collection sends, JSON types and counts, the checks raise `DocumentError` in place of an error that could quote it, a `--spec-file` that is missing or not JSON is a usage error that does not quote the file, and a failed read from a cluster raises an error that holds none of the body. The canary tests in `test_document_source.py` prove this for a document file; a run against a live cluster with `-l` (`--showlocals`) is the one path they do not cover, so do not pass `-l` to a run by hand against a cluster on an unreleased build. To see the names of required properties the collection never sends, set `QUMULO_CONTRACT_SHOW_DOCUMENT_NAMES=1` on a run by hand; no workflow sets it. Do not save a document from an unreleased build in the repository, in an issue, or in a workflow artifact. The OpenAPI drift queue is the one exception the maintainer allows: it keeps a fingerprint of each rc and ga build's document, and the changes between them, in the repository, its issues and its artifacts, since the repository stays private and customers get the collection from Galaxy, whose artifact leaves the queue out.

`conftest.py` puts the collection on `sys.path` for these tests.

## When you add a write

Add the route's fields to `wire_fields.yml`. If the document disagrees with what the server accepts, add an entry to `known_mismatches.yml` that says what a client sees, and cite it from the code that works around it. An entry may carry `since`, the first release it applies to, and `before`, the first release it no longer applies to; each is a release such as `7.10` or `7.11.0`, `since` must be lower than `before` when both are given, and an entry with neither applies to every server. Quote both, because the check refuses a bound that YAML reads as a number, such as an unquoted `7.10`. A release is compared after padding it with zeros to four parts, the most a Qumulo Core release has, so `7.10` reads as `7.10.0.0`: `since: "7.10"` includes 7.10.0.3 and 7.10.3, `since: "7.10.3"` leaves out 7.10.0.3, and `before: "7.10.3"` includes 7.10.0.3 and leaves out 7.10.3.
