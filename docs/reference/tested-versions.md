<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Tested Qumulo Core versions

What the collection is tested against, what each column of the README's tested-versions table means, and what the
test lanes cannot show.

## Requirements

| Requirement | Minimum |
|---|---|
| Qumulo Core | 7.10.0.3 |
| ansible-core | 2.16 (`requires_ansible: ">=2.16.0"` in `meta/runtime.yml`) |

[Install and pin the collection](../how-to/install-the-collection.md) lists the other prerequisites. `cluster_guard`,
which the baseline runs, after its check of the inventory's consents, unless `cluster_baseline_guard` is `false`, warns when a cluster runs a release older
than 7.10.0.3. Nothing refuses one. The upgrade
also runs on older sources: see [Supported sources](upgrade.md#supported-sources). The VM edge lane's records reach
back to 7.6.0; see [VM edge](#vm-edge-lane).

[The README's table](../../README.md#tested-qumulo-core-versions) shows the builds tested. A release between 7.10.0.3
and a tested build, such as 7.10.1.3 or 7.10.2.1, is supported without a row of its own. A row below 7.10.0.3, such as
7.9.1's, is a backfill of a past release the collection does not support, and reads `unsupported` ([Result
values](#result-values)).

## ansible-core and the start checks

The collection runs on ansible-core 2.16 and later: `requires_ansible` in `meta/runtime.yml` is `">=2.16.0"` and sets no
upper bound, and each role's `min_ansible_version` is 2.16. On a controller with ansible-core 2.16 or later nothing
warns about support. Below 2.16, ansible-core prints `[WARNING]: Collection qumulo.cluster does not support Ansible
version <version>` at the start of every run that loads the collection, and refuses to load it when the controller sets
`COLLECTIONS_ON_ANSIBLE_VERSION_MISMATCH` to `error`. No role or playbook checks the ansible-core version itself.

The start checks of `cluster_baseline`, `edge_rebuild`, `edge_cache_resize` and `replication_failover`, those of the
second pass, `playbooks/edge_license_complete.yml`, and those of `capture.yml`, `clone_edge.yml` and
`replication_restore.yml`, read ansible-core's variable manager through an interface ansible-core does not
publish, with the filter [`qumulo.cluster.stored_vars`](../../plugins/filter/stored_vars.yml). They are tested on the
ansible-core branches of CI's required units matrix, `stable-2.16`, `stable-2.18`, `stable-2.20`, `stable-2.21` and
`stable-2.22`. ansible-core 2.17 and 2.19 are inside the range `requires_ansible` admits, but no CI leg runs them. A
newer ansible-core can stop every baseline, rebuild, cache resize, failover, capture, clone, restore and second pass
with the filter's message, `qumulo.cluster.stored_vars cannot read the inventory's variables under ansible-core
<version>`, until a release of the collection supports it.

The live lanes (Docker edge, VM edge, Hardware, CNQ and CNQ on Azure) and the check before each release install the
ansible-core the collection's own lock file pins, a 2.21 release today. The release matrix also runs the Docker edge
lane a second time on ansible-core 2.16, which [the lane columns](#lane-columns) describe.

## Controller Python

Every module runs on the controller, under ansible-core's own Python, and the managed clusters need none, so the
controller's Python is the only one that matters. The collection needs Python 3.11 or later there; 3.10 is not
supported. Each ansible-core release runs on a range of controller Pythons, and the collection runs on those that are
3.11 or later:

| ansible-core | Python ansible-core runs on | With this collection | Run in CI (units) |
|---|---|---|---|
| 2.16 | 3.10 to 3.12 | 3.11, 3.12 | 3.11, 3.12 |
| 2.17 | 3.10 to 3.12 | 3.11, 3.12 | not run |
| 2.18 | 3.11 to 3.13 | 3.11 to 3.13 | 3.12, 3.13 |
| 2.19 | 3.11 to 3.13 | 3.11 to 3.13 | not run |
| 2.20 and 2.21 | 3.12 to 3.14 | 3.12 to 3.14 | 3.12, 3.13, 3.14 |
| 2.22 | 3.13 to 3.15 | 3.13 to 3.15, though CI runs 3.13 and 3.14 only | 3.13, 3.14 |

## Where the results are recorded

| What | Where |
|---|---|
| The table, one row per Core version | [the README's table](../../README.md#tested-qumulo-core-versions), between the `tested-versions` markers |
| Every tested build's results for every lane, release candidates included | The collection's source repository, which is not published |

The table is generated from those records. Each result names the ansible-core its run ran on, unless it was recorded
before the records named one: such a result names none, and no version is filled in for it. Every lane but the 2.16 one
installs the ansible-core that the collection's own lock file pins. The 2.16 column belongs to a Docker lane that the
release matrix runs on ansible-core 2.16, for each build from 7.10.3 up; it records the ansible-core that the lock of
its 2.16 environment pins.

Every build of a Qumulo Core release branch is tested from the moment the branch is cut, so a build is tested before it
ships, with two exceptions. A limited build, a letter release such as 7.10.3A that Qumulo Care gives a few customers, is
not tested. Tier 1 runs for every other build from 7.10.3 up; below 7.10.3 the Qumulo Core container image is
pre-release, so tier 1 tests no such build, and results recorded before stay in the row. The CNQ, Hardware and VM edge
lanes run only for release candidate (RC) and general availability (GA) builds and for backfills by hand, so a build
below 7.10.3 that is neither is not tested. The VM edge lane runs only while it is switched on. For an RC or GA build
below 7.10.3 it runs in tier 1's place. On such a build, and in a backfill of the VM edge lane below 7.10.3, it also
runs the Formation targets and the `tenancy_delete_tenant1` scenario, and, when the build's package can join a domain,
`ad_domain`, `identity_info_ad` and `kerberos_keytab_ad` against the lab's domain. It also runs the pair targets and
the pair scenarios on a hub and an edge, and the `edge_rebuild_preflight` target and the edge rebuild scenarios on two
more such pairs. The README's Formation, Pair, AD and Rebuild columns show those results, and the Edge and VM edge
columns include the `tenancy_delete_tenant1` scenario's. The Hardware lane also runs `ad_domain` and
`identity_info_ad`. The row of such a build reads `not-tested` in its Docker edge cell unless tier 1 tested it before,
and that `not-tested` is not a failure. A row below 7.10.0.3 reads `unsupported` in every result column instead.
[Builds below 7.10.3](#builds-below-7103) lists what is and is not tested.

## The table

One row per Core version, newest first.

### Row columns

| Column | Content |
|---|---|
| Qumulo Core | The Qumulo Core version. The table never shows a limited build. A row shows one build's results, and the full records, kept in the source repository, hold the rest. |
| Build | The Core build shown. For a version with a GA (or backfilled past release) result, that build. Otherwise the newest Core build recorded, which before a release is normally its newest release candidate. A version recorded only by its release tag shows `release <tag>`. |
| Tested | The date of the newest result in the lane columns, the 2.16 column included, shown or not: a row below 7.10.0.3 reads `unsupported` in them. |

The lane and job columns follow the rules under [Result values](#result-values), across every record the row draws on,
whatever kind of run produced it.

### Lane columns

Each build is tested on up to five lanes, each with a column, and on the Docker lane again on ansible-core 2.16, whose
column comes after the job columns.

| Column | Lane | What runs |
|---|---|---|
| Docker edge | tier 1 | Single-node Qumulo Core containers, in the five groups of tests below. It does not test a build below 7.10.3: see [Builds below 7.10.3](#builds-below-7103) |
| CNQ | tier 2 | A single-node Cloud Native Qumulo cluster in AWS that the Terraform provider forms |
| CNQ on Azure | tier 2, on Azure | A single-node Cloud Native Qumulo cluster on Azure that the Terraform provider forms. It tests general availability builds and backfills of past releases from Qumulo Core 7.11.0 on. A release candidate, a build below 7.11.0 and a build whose results were recorded before the release matrix began running the lane read `not-tested` |
| Hardware | tier 3 | A four-node cluster formed on leased lab hardware |
| VM edge | tier 3, VMs | Qumulo Core's package installed on virtual machines, each forming one unprotected edge, and the edge's tests. Below 7.10.3 it stands in for the Docker edge lane |
| Docker edge on ansible-core 2.16 | tier 1, run again on ansible-core 2.16 | The Docker edge lane's tests, run on ansible-core 2.16 instead of the ansible-core the lock pins |

A lane's cell is its result, plain text with no link. The CNQ column shows the release matrix's `cnq` lane, and the CNQ
on Azure column its `cnq-azure` lane. A CNQ or CNQ on Azure run outside the release matrix is not recorded, so its
results are not in the table.

A `pass` or `fail` in the Docker edge, CNQ, CNQ on Azure, Hardware, VM edge and 2.16 columns is followed by the
ansible-core of the runs that gave it, as in `pass (ansible-core 2.21.6)`. When those runs ran on several versions, it
names each, as in `pass (ansible-core 2.21.6, 2.21.5)`, and adds `, and one not recorded` when one of those runs'
records names none. The runs a cell names are, for the Docker edge column and the 2.16 column, those of their Edge and
Formation jobs once each job has a `pass` or `fail`, and otherwise the run of the result the cell shows; for CNQ, CNQ on
Azure and Hardware, the lane's run; and for VM edge, its own run and every run its record names for an entry's install,
edge or jobs, below 7.10.3 its Formation, Pair, AD and Rebuild jobs' among them, though of those jobs only Formation
decides an entry. A result recorded before the records named the ansible-core shows none, which is every row today. A
`not-tested`, `superseded`, `skipped` or `cancelled` cell names none, and neither do the job columns, Edge to Rebuild.

The 2.16 column shows only what the Docker lane on ansible-core 2.16 recorded, from its own jobs in a release matrix
run. Its result never replaces the Docker edge column's, or the reverse. The cell is decided by its own Edge and
Formation jobs as the Docker edge cell is decided by tier 1's ([Tier 1 job columns](#tier-1-job-columns)): `pass` when
both pass, `fail` when either fails. A build none of whose runs included those jobs reads `not-tested` in it: a build
below 7.10.3, which no Docker lane tests, and a build whose results were recorded before the release matrix began running
the lane.

A collection release needs this lane too, since `requires_ansible` in `meta/runtime.yml` admits an ansible-core 2.16
release. It needs the lane's `pass` for each build from 7.10.3 up that the release names, in addition to the lanes
[VM edge lane](#vm-edge-lane) says it needs. The lane counts as passed only when the run of its Edge job and the run of
its Formation job each ran on a 2.16 version that `requires_ansible` admits: a pre-release of 2.16.0 sorts below
`">=2.16.0"` and is not one, and a run that names no ansible-core does not count. Below 7.10.3 no Docker lane tests a
build, so the 2.16 lane is not needed there.

### VM edge lane

The VM edge column shows the release matrix's `vm-edge` lane, which installs Qumulo Core from the build's package, the
package installer the Docker and Hardware lanes do not use. `Edge` is the Docker lane's edge job column, which below
7.10.3 also shows this lane's edge results ([Tier 1 job columns](#tier-1-job-columns)); `VM edge` is this lane's own
result.

The lane's entries are `<os>/<mode>`: an operating system, in an install mode of the package. Each entry's result comes
from two virtual machines, each with a share of the edge tests. Below 7.10.3 a third runs the Formation work, the AD
work when the build's package can join a domain, and the `tenancy_delete_tenant1` scenario, and a fourth and fifth, a
hub and an edge, run the Pair work, and four more, two such pairs, run the Rebuild work ([Builds below
7.10.3](#builds-below-7103)). An entry's result is `fail` with the
reason `install failed` when its package failed to install on one of its machines. Otherwise it is the result of the
edge tests on the edges it formed, which below 7.10.3 include the `tenancy_delete_tenant1` scenario. Below 7.10.3 it
also reads the third machine's Formation result: `fail` when the edge tests or the Formation result failed, `pass` when
both passed, and otherwise the earlier of the two in the order `not-tested`, `cancelled`, `skipped`, `superseded`, the
edge tests' on a tie. A Formation reason reads `formation: <reason>`, except for a `not-tested`, which reads `<class>:
formation: <detail>`, as in `lane error: formation: the decision did not run`. A `not-tested`, `cancelled`, `skipped` or
`superseded` result of the `tenancy_delete_tenant1` scenario names `formation (delete-tenant1)` in place of `formation`,
as in `time budget: formation (delete-tenant1): the scenarios were cut at the time budget`. It names `formation` instead
when the third machine's Formation and AD results share the scenario's result and reason, as when the decision did not
run. The third machine's AD result, the Pair result and the Rebuild result decide nothing for the entry.
The cell is the worst result over
the entries whose install did not fail, in the order `fail`, `not-tested`, `cancelled`, `skipped`, `superseded`, `pass`,
and `fail` when every entry's install failed.

Under the cell, whatever it reads, a note names each entry that did not pass, so one entry's pass never hides another's
result:

- `<os>/<mode>: install failed`;
- `<os>/<mode>: <failed tests>`, the failed tests of the edge and, below 7.10.3, of the `tenancy_delete_tenant1`
  scenario and the Formation targets, but not of AD, Pair or Rebuild, whose failures show only under their own columns;
- `<os>/<mode>: not tested: <reason>`, or `cancelled`, `skipped` or `superseded` with its reason, for an entry with no
  pass or fail.

The note is plain text with no link.

For a build of 7.10.3 or later the lane is advisory: a collection release needs the Docker, CNQ and Hardware lanes to
pass, and for a build from 7.11.0 the CNQ on Azure lane as well, not this one; a fail in it does not make a build red.
For a build below 7.10.3 the lane stands in for the Docker lane: a fail in it makes the build red, and a collection
release that names the build needs the VM edge, CNQ and Hardware lanes to pass, not Docker. [Builds below
7.10.3](#builds-below-7103) says what it covers there. The lane's backfills so far reach back to 7.6.0, below the
7.10.0.3 the collection supports. Such a row reads `unsupported` in every result column ([Result
values](#result-values)).

### Tier 1 job columns

The Docker lane runs five groups of tests on separate containers, each with a column of its own.

| Column | What runs | Blocks the Docker edge result |
|---|---|---|
| Edge | The API route check, the modules' integration tests and the single-edge Molecule scenarios, on a formed unprotected edge | Yes |
| Formation | Forming an unprotected edge from an unconfigured node | Yes |
| Pair | A hub and an edge: portal pairing, replication between them, and the pair's Molecule scenarios | No |
| AD | Joining a Samba Active Directory domain | No |
| Rebuild | A whole edge rebuild on a hub and an edge, including the reinstall | No |

Three of the columns each gather several jobs, and each job starts containers of its own:

| Column | Jobs |
|---|---|
| Edge | `edge (1)`, `edge (2)` and `edge (3)`, each with a share of the integration tests, and `edge (scenarios)` and `edge (delete-tenant1)`, each with a group of the Molecule scenarios |
| Pair | `pair (<group>)`, one for each of four groups of tests |
| Rebuild | `rebuild (<group>)`, one for each of five groups of scenarios |

Such a column shows the worst of its jobs' results: `fail`, then `cancelled`, then `skipped`, else `pass`.

The Docker edge cell is `pass` when tier 1's own Edge and Formation both pass, and `fail` when either fails. Pair, AD
and Rebuild do not change it. Each job column shows `pass`, `fail`, `not-tested`, `skipped` or `cancelled`; a blank cell
means no result is recorded. A job column reads `not-tested` when its build's container image could not test the job or,
below 7.10.3, when the VM edge lane recorded that job `not-tested`, as for an AD job whose package cannot join a domain.

No tier 1 run fills these columns for a build below 7.10.3, and a row below 7.10.0.3 reads `unsupported` in them. From
7.10.0.3 up, below 7.10.3, the Edge, Formation, Pair, AD and Rebuild cells show the VM edge lane's results beside any
tier 1 result recorded earlier ([What the lanes test below 7.10.3](#what-the-lanes-test-below-7103)), decided as one
job's results are under [Result values](#result-values); when the lane ran several entries the VM edge's result is the
worst of the entries'. A Pair cell is blank until a run has recorded the VM edge lane's pair job, and a Rebuild cell
until a run has recorded its rebuild job, unless the row holds an earlier tier 1 result. The Docker edge cell follows
tier 1's own Edge and Formation results alone, so a VM edge `fail` never changes it.

### Result values

| Value | Meaning |
|---|---|
| `pass` | The lane ran and every test passed. |
| `fail` | The lane ran and a test failed. |
| `not-tested` | The lane did not run, or ran and could not test the build, for example when no lab hardware was free, when the VM edge lane's switch was off, when the build is a release candidate or below 7.11.0, which the CNQ on Azure lane does not test, when a job's container image could not test it, when the build is below 7.10.3 and tier 1 tests no such build, or, for an AD job, when the build's package cannot join a domain. |
| `superseded` | A newer build of the same version was tested instead. |
| `skipped` | The job was skipped. |
| `cancelled` | The job was cancelled. |
| `unsupported` | The version is below 7.10.0.3, the collection's minimum, so the collection does not support it. Every lane and job column of its row reads `unsupported`, whatever its records hold, and no note row follows it. Its Tested cell keeps the date of its newest result. The records keep its results as history, and the rules below apply to the other rows. |

Rules:

- A cell shows the lane's latest `pass` or `fail` for the build. Only a lane with neither shows its latest
  `not-tested`, `superseded`, `skipped` or `cancelled`. A lane's `not-tested` never hides its `pass` or `fail`,
  whatever its reason: no hardware, a lane that gave way to another run, a lane switched off, a lane not built, a bad
  artifact, or the container floor below 7.10.3.
- A job column has one exception. A `not-tested` that carries a reason, because the job's container image could not
  test it, replaces an earlier `fail` of the same job on the same build, whatever kind of run recorded the two. So does
  the VM edge lane's AD `not-tested` with the reason `join unavailable`, because the build's package cannot join a
  domain. Neither replaces a `pass`, and a newer `pass` or `fail` replaces either. Any other VM edge `not-tested`,
  such as `no capacity` or `lane error`, never hides a `pass` or `fail`.
- Below 7.10.3, a VM edge `pass` recorded before the release matrix read the machine that runs the Formation and AD
  tests stops counting, in the VM edge and Edge columns and for a collection release that names the build, once any run
  of the build records that machine's results; a `fail` recorded then still counts ([What the lanes test below
  7.10.3](#what-the-lanes-test-below-7103)).
- A lane with no recorded result reads `not-tested`.
- Under a row with a `fail`, a note row names the failing tests under each failed column other than Docker edge, or the
  job when it named no test. The names are plain text with no link. The Edge and Formation notes name the Docker lane's
  failures, which the Docker edge cell does not repeat. For a row below 7.10.3, the Edge, Formation, Pair, AD and
  Rebuild notes name the failures of whichever result the cell shows, tier 1's or the VM edge lane's.
- Under a job column that reads `not-tested` with a reason, whether its build's image could not test the job or the VM
  edge lane gave a reason, the note row reads `not tested: <reason>` in that column, whether or not the row has a
  `fail`.
- Under a Docker edge cell that reads `not-tested`, the note row reads `not tested: <reason>` in that column when the
  result gives one. A row below 7.10.3 that has no tier 1 result at all gets the reason that the container image is
  pre-release below 7.10.3. Below 7.10.3 that `not-tested` is not a failure: tier 1 does not test such a build, and the
  VM edge and Edge columns hold its edge result. A row with older tier 1 results keeps them, as 7.10.0.3's earlier runs
  do: its Docker edge cell stays `pass`.
- The VM edge column's note appears under whatever its cell reads, and names each entry that did not pass, as
  [VM edge lane](#vm-edge-lane) says.
- Under the 2.16 column, the note row names the failed tests of its failed Edge or Formation job, or that job by name
  when it named none, or, for a `not-tested` result, why it was not tested. It never names another job's failures. A row
  with no 2.16 result has no note there; below 7.10.3 the Docker edge column's note says why no Docker lane runs.

## What the lanes cannot test

### Builds below 7.10.3

7.10.3 is the first Qumulo Core release whose container image is release-grade. The Docker edge lane, tier 1, does not
test a build below it: not 7.10.0.3, 7.10.0.4, the 7.10.1 and 7.10.2 lines, or the older releases that were
backfilled. A result tier 1 recorded for such a build before stays in its row, as the [rules for result
values](#result-values) say: 7.10.0.3's Docker edge cell stays `pass` from its earlier results.

For an RC or GA build below 7.10.3 the release matrix:

- records tier 1 as `not-tested` with the reason `container image pre-release below 7.10.3; VM edge runs the edge
  targets`, and the README notes the reason under the Docker edge cell when that cell reads `not-tested`. That
  `not-tested` is not a failure: tier 1 does not test such a build, and the VM edge and Edge columns hold its edge
  result;
- runs the VM edge lane in tier 1's place. The lane's switch still turns it off; the run then records the lane
  `not-tested`, and the VM edge cell keeps any earlier `pass` or `fail`;
- counts the VM edge lane where it would count tier 1: a `fail` in it makes the build red, and a collection release that
  names the build needs the VM edge, CNQ and Hardware lanes to pass, not Docker.

No other kind of run, a backfill included, tests such a build on tier 1.

#### What the lanes test below 7.10.3

Each VM edge entry runs the edge tests on two virtual machines. Together they run most of the work of the Docker lane's
edge job: every `qumulo/edge` target, the contract check, the check that each 404 names an error class, and the edge
scenarios of its `scenarios` group. The error-class check is advisory: its failure decides nothing. On a build
below 7.10.3 the entry also runs, on another virtual machine, the Formation, Edge and AD items below that name the VM
edge lane, the Pair item's work on two more, a hub and an edge, and the Rebuild item's work on two more such pairs.
All of these machines' results are recorded, and the README shows them in a row from 7.10.0.3 up, since a row below it
reads `unsupported`: the Formation and AD columns show the third machine's formation and AD results, and its
`tenancy_delete_tenant1` result is part of the entry's edge, whose `pass` or `fail` the Edge column shows beside the VM
edge column. The Pair column shows the pair machines' result and the Rebuild column the rebuild machines'. A VM edge
`pass` also needs the third machine's Formation result to pass. A `pass`
recorded before the release matrix read the third machine covers the edge tests of the two machines alone. Once any run
of the build, of any kind, records the third machine's results, such a `pass` no longer counts in the row or for a
collection release: only an older `fail` of the edge tests still does. An entry whose later runs of the build gave the
edge tests no `pass` or `fail`, as when they did not test the `tenancy_delete_tenant1` scenario, reads their
`not-tested`, `cancelled`, `skipped` or `superseded` result in place of the edge tests' result, beside its Formation
result as above. A `pass` covers neither the Pair work nor the Rebuild work, whose results decide nothing for the
VM edge column. On a build below 7.10.3:

- Formation: `unprotected_edge_create` and `cluster_guard_formation` run on the VM edge lane, and their result shows in
  the Formation column.
- Pair: the pair targets, for portal and replication, and the pair scenarios run on the
  VM edge lane, on a hub and an edge machine. The scenarios run only once every target passed, since they share the two
  machines. The Pair column shows the result, and it never decides the VM edge column, as AD's does not. A pair machine
  whose package fails to install fails its entry, as any machine's does.
- Edge: the `tenancy_delete_tenant1` scenario, which tier 1 runs on a container of its own, runs on the VM edge lane.
  Its `pass` or `fail` shows in the Edge and VM edge columns; a `not-tested`, `cancelled`, `skipped` or `superseded`
  result shows in the VM edge column alone.
- Rebuild: the `edge_rebuild_preflight` target and the edge rebuild scenarios run on the VM edge lane, in two parts on a
  hub and an edge machine each. The second part runs the target first, and its scenarios only once the target passed,
  since they share the two machines. The Rebuild column shows the worse of the two parts' results, and it never decides
  the VM edge column, as Pair's does not. A rebuild machine whose package fails to install fails its entry, as any
  machine's does.
- AD: `ad_domain` and `identity_info_ad` run on the Hardware lane, and on the VM edge lane when the build's package
  holds Core's domain-join helper, against the lab's domain. `kerberos_keytab_ad` runs on the VM edge lane under the
  same condition, and on no other lane. The AD column shows the VM edge lane's result for these targets. Without the
  helper it is `not-tested` with the reason `join unavailable`. The AD result never decides the VM edge column.

### Tier 1 containers

These are not tested there:

- Floating addresses, and a managed network.
- Authoritative DNS answers. The image runs no DNS server, so the `authoritative_dns` integration target checks the
  stored settings only.
- The cluster's OpenAPI document. The Qumulo Core 7.10.3 image answers 500 on `/openapi.json` and 404 on
  `/v1/openapi.json`, so the live contract tests that read it skip ([G-CONTAINER-OPENAPI](gaps.md)).
- An upgrade. The image has no installer, so no container is ever upgraded.
- Node operations, KMIP and RDMA ([G-CONTAINER](gaps.md)).
- Joining a domain on a container image that has neither the helper Qumulo Core runs to join a domain nor the Samba
  tools it runs; no 7.10.0.x image has either so far. Every join there fails. On such an image the AD column reads
  `not-tested`, with the reason in the note row, unless the job's newest `pass` or `fail` is a `pass`, or is newer than the `not-tested`.
  An AD `fail` from an earlier run, such as a backfill, gives way to the `not-tested`. Tier 1 no longer tests a 7.10.0.x
  build; [Builds below 7.10.3](#builds-below-7103) says what covers it.
- An LDAP server, so `ldap_user:` and `ldap_group:` trustees, and the lookups of them, are tested in unit tests only.
- A VLAN-bound tenant, and service isolation. The container has one host-managed interface and no VLAN, so a network
  bound to a second tenant serves no client there; only tier 3 tests them
  ([Tier 3 tenants and managed networking](#tier-3-tenants-and-managed-networking)).
- A second tenant without a declared management network. The container answers the network status with HTTP 500
  ([G-NET-APPLY](gaps.md)), so every two-tenant case there declares `management_network`, on a HOST network whose id the
  container's host associates with its interface.
- Tenants behind a cloud cluster's load balancer. Tier 2 tests that a cloud cluster refuses every tenant write and that
  its tenants read ([G-TENANT-CLOUD](gaps.md)), and its capture, and no second tenant is ever made there.

Tier 2 reads the floating addresses the Terraform provider owns. Tier 3's `network_config` target reads the network and
writes nothing. Its `tenancy` target is the only one that writes networks and floating addresses, as
[Tier 3 tenants and managed networking](#tier-3-tenants-and-managed-networking) lists. No lane yet checks authoritative
DNS answers or runs the OpenAPI check against a served document. For upgrades, see [Upgrades](#upgrades).

### NFS with Kerberos

No lane runs an NFS client with Kerberos, so no lane shows that a client can sign in against an installed keytab. The
cluster stores any well-formed keytab without asking a KDC ([G-KRB-KEYTAB](gaps.md)), so the `kerberos_keytab` and
`kerberos_settings` integration targets test a keytab as stored and compared: install, a second run with no change, a
rotation, a change of keys alone, removal, every refusal but the one on a joined cluster, which `kerberos_keytab_ad`
checks, and that no result holds a key. They run on the Docker edge for each version from 7.10.3 up that the lanes
run, and on the VM edge, with keytabs the target writes at run time.

The `kerberos_keytab_ad` target uses a Samba domain controller as a standalone KDC: the Docker edge's AD job uses the
lane's own, and the VM edge lane uses the lab's shared one. It gives a service account an NFS principal for the edge,
gets that account's keytab, installs it on the edge outside the domain, and checks that the join and the keytab refuse
each other ([G-KRB-AD](gaps.md)). On the Docker edge's `ad` topology the target exports the keytab from the domain
controller, so the keytab is one a KDC wrote, and the target shows that it reads in the module as it does in the
cluster. On the VM edge lane the target cannot export from the domain controller. It makes the service account there and
builds the keytab from the account's password and salt, so the keytab is not the domain controller's own export, and the
target shows that a keytab of the account's keys reads in the module as it does in the cluster. Neither shows that a
client can use the keytab.

### Tier 3 tenants and managed networking

The `tenancy` target runs only on tier 3's cluster: four nodes on managed networking, formed with one tenant and one
DHCP network on the frontend bond, with two VLANs that the nodes' ports carry tagged. Each module write runs in check
mode first. It writes:

- The untagged network moves from DHCP to STATIC on the lane's node and floating addresses, in the tenant that holds
  it, with [network_config](../../plugins/modules/network_config.py)'s `allow_management_disruption` and
  `api_host_after`.
- A second tenant, with SMB on, and a third, with NFS on. Both have every other service off: REST, the web UI, SSH and
  replication. The first create warns that it rebinds every listener (G-TENANT-LISTEN), and each create that it removes
  the static routes (G-TENANT-ROUTES).
- SMB and NFS turned off on the tenant that holds the untagged network.
- Each test VLAN's network, a STATIC network on a tagged VLAN, bound to one of the two new tenants in one network
  write. Before the tenants exist, a check run of that write reports the change pending both creates, with each network
  under its tenant's name and no tenant id yet. After the creates, the check run predicts each network in its tenant,
  and the cluster validates the document.
- A share in the SMB tenant, an export in the NFS tenant, one share of one name in both, and in each an override of its
  own protocol's settings (SMB signing required; an NFS ID-mapping domain).

It checks isolation from the configuration the API reports, never from a client on a network:

- Each network's tenant, read from the tenant's list of networks and from the network's own tenant.
- Each tenant's switches, and from them which networks serve REST on port 8000, the web UI, SMB and NFS: REST and the
  web UI on the untagged network only, SMB on test VLAN 1's network only, NFS on test VLAN 2's network only.
- Every node's managed interfaces applied, and the nodes holding exactly the lane's addresses of the three networks
  (the untagged network and test VLANs 1 and 2).
- Each tenant's shares, exports and overrides, which are its own.

It runs these scenarios against its own connection. Each runs in check mode and, except where a bullet says otherwise,
then for real; a refusal must read the same in both:

- REST off, or the web UI off behind a declared `cluster_port` of 443, on the tenant that holds the network the play
  connects to: refused.
- REST off on the tenant that holds the management network, judged in check mode only on planned bindings
  (`planned_networks`, `planned_tenants`): allowed on a plan that moves the network to a tenant with REST on, refused on
  one that does not.
- The management network moved to a tenant with REST off: refused. Moved to a tenant with REST on, and back: allowed.
- The play's address moved into the ranges of a network whose tenant has REST off: refused.
- A declared management network whose tenant has REST off: refused.
- A new network that names no tenant: refused.
- One VLAN carrying the networks of two tenants: refused.
- The delete of a tenant that holds a network and shares: refused, naming them.
- A test VLAN's network moved to the other new tenant in one network write, with no tenant's switches changed, then
  moved back.
- When the cluster has a network on the backend bond: the create of a second tenant, refused while the only tenant holds
  that network ([G-TENANT-BACKEND](gaps.md)); on the four-node cluster the target then unbinds it through the API. Tier
  3's four-node cluster runs this case, and the capture case below, only when it happens to have such a network. When it
  is switched on, the Hardware lane also runs both on a second lease of its own in the same run, which leaves the
  network in the only tenant. The lease asks for four all-flash nodes, each with two data cards, one for each bond, and
  the lab cables a port on each card. It takes them only when four are free together at one site. When they are not
  free, when its cluster forms without a network on the backend bond, or when Qumulo Core refuses to form it because a
  node found no backend bond, it records both cases as not tested, with the reason. Its result is kept in the full records beside the Hardware lane's result, and does not
  change the Hardware column of the README's table or the lane's result. No lab cluster has yet been formed with a
  network on the backend bond, so neither case has passed on hardware; unit tests cover both.

A second run of every declaration reports no change, in check mode and for real.

It also runs the [cluster_baseline](../../roles/cluster_baseline/) role and
[capture_info](../../plugins/modules/capture_info.py) on the same cluster. Each baseline run that writes runs in check
mode first, and a refusal must read the same in both. Where only the play's recap shows that a run changed nothing, the
target runs [playbooks/baseline.yml](../../playbooks/baseline.yml) against an inventory it writes, and the recap must
show no change.

While the cluster has one tenant, before the module scenarios above:

- The management network unbound by hand while the only tenant holds another network: a baseline run that adds a
  tenant and moves the play's address into the other network's ranges is refused before any write, since the create is
  judged on the network as the cluster has it, which no tenant holds. The target then binds the network again.
- When the cluster has a network on the backend bond, on either lease as the module scenarios above say: capture writes
  that network in `qumulo_network`, not under the tenant, and a check run of the baseline from the capture changes
  nothing.

On the three tenants, these baseline runs are refused before any write:

- A shared share that names a tenant neither the inventory declares nor the cluster holds.
- An inventory that leaves out a tenant that holds a network, so the run would remove the network.
- A tenant network that the declared backend bond lists.
- A network change judged on an `api_host` name that does not resolve.
- A network change judged on an `api_host` name with an IPv4 and an IPv6 address, from a hosts entry on the controller:
  the untagged node address the play uses, and an address of an IPv6 network the run would add to test VLAN 1 under
  the SMB tenant, which has REST off. A check run with REST on there passes, judged on both networks. This needs sudo
  without a password on the controller, and is skipped with a note otherwise.
- The delete of a tenant that holds an export no entry declares or claims.

A replication address on test VLAN 1's network, whose tenant has replication off, is refused too:
`replication_target`, given the address as the role's replication step passes it, reads the tenants and the network
document and refuses in check mode and for real before it reads the relationship or writes anything, naming the network
and the tenant. No relationship is made, since the lane leases
one cluster.

Then these baseline runs write:

- The NFS tenant's whole entry marked `state: absent`. The run removes the tenant's network and VLAN, its copy of the
  shared share, its export and its override, and then the tenant. The check run predicts each removal and the delete
  and writes nothing. A second run changes nothing, in check mode and for real.
- The NFS tenant declared again. One run creates it with its network and VLAN, its override, its export and its copy
  of the shared share, and the target checks isolation and each tenant's content again. A second run sends no write.
- The untagged network declared under a new id with the same addresses, in a run that also creates a fourth tenant.
  The create is judged on the network's id on the cluster and the network write on its new id, and the run converges.
  A second run changes nothing, and a baseline run deletes the fourth tenant again.

Capture, from the three tenants:

- Each tenant by name, with its network and VLAN, its override, its shares and its export, and the shared share once. A
  check run of the baseline from the capture changes nothing.
- With a network that no tenant holds, made through the API: the network is written in `qumulo_network` without a
  tenant, and noted.
- With test VLAN 1 also carrying an IPv6 network that no tenant holds, made through the API on documentation addresses,
  one for each node, as Qumulo Core requires: the VLAN is kept in `qumulo_network.managed_interfaces` and noted, and a
  check run of the baseline from the capture refuses it as declared in two places. The target then removes the IPv6
  network. When Qumulo Core refuses such a network, the target notes the refusal's error class and skips this case.

The target ends with the untagged network STATIC, under its new id, and both new tenants in place, with their networks,
shares, export and overrides. Before the lab releases the cluster, it returns the untagged network to DHCP. That does
not restore the static routes that the second tenant's create removed, and on a cluster formed with a network on the
backend bond, that network stays in no tenant.

These are not tested on tier 3:

- A client on a test VLAN. The target connects only on the untagged network, so which services answer on each test VLAN
  is read from the configuration, not observed.
- A replication relationship into a tenant with replication off. The lane leases one cluster, so the target checks the
  refusal without one, as listed above.
- A VLAN that carries two tenants' networks. Qumulo Core cannot put one VLAN on two tenants, so no cluster has one, and
  unit tests cover capture's note for it.

### A rebuild in a container

Each of the five Rebuild jobs runs its group's rebuild scenarios on a hub and an edge container of its own, including
the reinstall, which starts the edge's container again from a fresh state. A licensed edge, its retirement in Nexus and the second pass of licensing are shown only by
`edge_rebuild_replica` and `edge_rebuild_restore`, and only in a run with the Nexus token. Only `edge_rebuild_restore`
shows the second pass's restore of a relationship out of the edge. Apart from a rebuild, the `nexus_*`, `license` and
`edge_license_complete` targets show licensing and Nexus on a single edge, also only with the token.
Below 7.10.3 the VM edge lane runs the same scenarios on virtual machines, and covers none of the paths below either.

These paths are not verified against a cluster within a rebuild; they wait for the tier 2 and tier 3 jobs:

- An Active Directory leave and rejoin (the AD job covers the `ad_domain` module alone).
- Managed networking.
- A cache larger than the container's disk.
- A drain that fails after the spoke delete.
- A portal to a hub the inventory does not declare.

### Bridges

A bridge needs an object-backed cluster, so of the lanes only the CNQ lane's cluster can hold one. Bridges and Frozen
bridges are a preview feature of Qumulo Core.

On the edge lanes, Docker edge and VM edge, each bridge module's integration target runs on an edge, which cannot hold a
bridge, so each target shows its refusal there:

- Below Qumulo Core 7.11.0, the version refusal. `bridge_info` lists each subset as unavailable instead of failing.
- From 7.11.0, `object_portal_bridge` and `frozen_bridge` refuse a create because the cluster is not object-backed, and
  `object_portal_refresh`, `frozen_job` and `frozen_delete` refuse a path that no bridge holds. `bridge_info` reads
  empty lists.

On the CNQ lane on AWS, from Qumulo Core 7.11.0, a READ_ONLY bridge, the refresh and `bridge_info` run against a live
cluster. For a released build the lane also makes the SQS queues and EventBridge rules that writable and Frozen
bridges need, and runs a writable bridge, a Frozen bridge, a freeze to its end, a thaw started and canceled, and a Frozen
delete to its end; for a release candidate's build it does not. The CNQ result recorded for 7.11.0 on 2026-12-08 ran
before the lane made bridges, so it ran none of these.
No lane tests the license path: the license refusals, and a cluster whose license includes bridges.

Runs of the CNQ lane by hand, outside the release matrix, ran these against a live cluster of Qumulo Core 7.11.0, and
again against a live cluster of a 7.11.1 release candidate:

- On AWS, on 2026-12-10: a writable bridge, a Frozen bridge, a freeze to its end, a thaw started and canceled, and a
  Frozen delete to its end.
- On Cloud Native Qumulo on Azure, on 2026-12-10: `bridge_info`, a READ_ONLY and a writable bridge, and the refresh.
  A Frozen bridge was not made there: Cloud Native Qumulo on Azure does not yet support one. The release matrix has
  not yet run the CNQ lane on Azure.

On the 7.11.1 release candidate, on both clouds, `bridge_info` also read its `availability` subset, which Qumulo Core
serves from 7.11.1, and on AWS each create checked that level before it wrote. Qumulo had set the cluster up for
bridges, so the level was not read from a license. No bridge module has yet run against a released Qumulo Core 7.11.1
or a later release.

No lane proves these, even once the tests above run:

- A lost answer to a create or a delete.
- Qumulo Core's answer that storage for bridges is not ready yet. A first create may show it, but a test cannot force it.
- A cluster of several nodes.
- A directory renamed above a bridge.
- A STANDARD or LOW thaw to its end, which takes hours, and a HIGH thaw to its end.
- DEEP_ARCHIVE billing.

### Upgrades

No lane has yet measured the oldest source an upgrade supports ([Supported sources](upgrade.md#supported-sources)).

The range is measured by backwards testing:

- It is a run by hand of a lane's upgrade-from mode.
- The run installs the oldest source the lane can install. Tier 2 starts only from a source that has a cloud image.
- It runs one chain from that source to the current GA through every quarterly release on the way, and records each
  hop's result.
- A failed hop ends the chain. The lane installs that hop's target afresh and runs on from there.
- The supported range starts after the last failure.
- The chain tests clusters upgraded to each release, not clusters formed at it.

What the tests cover:

| Level | Covered |
|---|---|
| Unit tests | The module's refusals, including F1, the limited-release refusal, and the form of its waiver; waits and outcomes; the plan's arithmetic over every quarterly release; the schedule; the report |
| Tier 1 integration targets | The reads, the refusals before verify, the module's check mode, which refuses the container as F8 from 7.11.1, that the module sends no limited-release waiver to a cluster that does not run a limited release, and verify and a prepare, which the module refuses on the container as F8. No tested build is a limited release, so only the unit tests cover the F1 refusal and the waiver's form |
| Tier 1 Molecule scenario `cluster_upgrade_plan` | `playbooks/upgrade.yml --check` on the edge: the plan's hop, the module's prediction and W1, with nothing written but the report. From 7.11.1 the module refuses a container's prediction as F8, after the plan's W1, and no report is written |
| `ansible-playbook` against stub modules | The playbook's and the role's hop loop, scripted per host, for the step rules a fleet hop rests on; the restore locks run against the real lock module |
| Tier 3, by hand | One hop of a four-node lab cluster with the `upgrade` module, below |

The one live hop, on 2026-11-08, took a four-node lab cluster from 7.10.3, build 385145.1.82, to 7.11.0, build
393623.1.21:

| What | Observed |
|---|---|
| Upgrade type and reboot | `SOFTWARE_ONLY`; no reboot |
| Prepare, the image's download and verify on every node included | 121 seconds |
| Commit, from the request until every node is online on the new build | 22 seconds |
| REST unanswered during the commit | 5 seconds |
| After the hop | the same cluster on 7.11.0 and build 393623.1.21, its upgrade status IDLE; a second run changed nothing |

What no lane has run:

- A fleet hop.
- A portal component or a replication pair across an upgrade.
- A platform upgrade's reboots, rolling or all at once: the live hop needed no reboot.
- A prepare of a platform upgrade. Whether a 7.10.x cluster reads back no reboot count after a prepare that sent none,
  which the module's wait for PREPARED needs, is unverified. If every host refuses F17 right after its own prepare, see
  [Refusals during a hop](troubleshooting.md#refusals-during-a-hop).

The hop paths with no live run are covered by the unit tests and the stubbed role test only.

## See also

- [Install and pin the collection](../how-to/install-the-collection.md)
- [Run the playbooks from a pipeline](../how-to/pipeline.md)
- [Upgrade a fleet](../how-to/upgrade.md)
- [The upgrade: variables, steps and files](upgrade.md#supported-sources)
