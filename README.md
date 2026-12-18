<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# qumulo.cluster

An Ansible collection for day-2 configuration of Qumulo Core clusters: shares, exports, identity, portals, quotas,
snapshot policies, licensing and monitoring, declared in an inventory and applied through the Qumulo REST API.

## What this repository is

This repository holds the files each release of the collection ships. Each release is one commit, tagged `vX.Y.Z`, and
the commit at the head of `main` is version 0.3.0. [CHANGELOG.md](CHANGELOG.md) lists what each release changed.

The collection is developed elsewhere, so a pull request opened here is not merged. To report a problem or ask for a
change, [open an issue](https://github.com/Qumulo/qumulo-ansible/issues/new/choose).

## Install from Galaxy

```sh
ansible-galaxy collection install qumulo.cluster
```

Install from Galaxy, not from this repository. `ansible-galaxy collection install git+...` does not work here, because
the repository holds the released files without a `galaxy.yml` or the `MANIFEST.json` that Galaxy's artifact adds.

The collection needs Qumulo Core 7.10.0.3 or later on the clusters it manages, and ansible-core 2.16 or later on the
controller, [running on Python 3.11 or later](docs/reference/tested-versions.md#controller-python). It is pre-release:
interfaces may change before 1.0.0, and nothing here is supported for production use yet.

To use the same version on every run and every machine, pin it in `requirements.yml`:

```yaml
collections:
  - name: qumulo.cluster
    version: 0.3.0
```

## Documentation

The documentation is at https://qumulo.github.io/qumulo-ansible/. Its pages are also in this repository's [docs/](docs/README.md) directory.

## Tested Qumulo Core versions

[What each column means](https://qumulo.github.io/qumulo-ansible/reference/tested-versions.html).

The table shows the builds tested: a release between 7.10.0.3 and a tested build is supported without a row of its
own. A row below 7.10.0.3, such as 7.9.1's, is a backfill of a past release the collection does not support: each of
its result columns reads `unsupported`, and its test records are kept as history.

| Qumulo Core | Build | Docker edge | CNQ | CNQ on Azure | Hardware | VM edge | Edge | Formation | Pair | AD | Rebuild | Docker edge on ansible-core 2.16 | Tested |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 7.11.2 | 428446.1.5 | pass (ansible-core 2.21.6) | pass (ansible-core 2.21.6) | not-tested | pass (ansible-core 2.21.6) | pass (ansible-core 2.21.6) | pass | pass | pass | pass | pass | pass (ansible-core 2.16.20) | 2026-12-10 |
| 7.11.1 | 403320.1.21 | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass | pass | pass | pass | pass | pass (ansible-core 2.16.20) | 2026-12-17 |
| 7.11.0 | 393623.1.162 | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass | pass | pass | pass | pass | pass (ansible-core 2.16.20) | 2026-12-17 |
| 7.10.3.2 | 385145.1.309 | pass (ansible-core 2.21.6) | pass (ansible-core 2.21.6) | not-tested | pass (ansible-core 2.21.6) | pass (ansible-core 2.21.6) | pass | pass | pass | pass | pass | pass (ansible-core 2.16.20) | 2026-12-08 |
| 7.10.3.1 | 385145.1.101 | pass (ansible-core 2.21.6) | pass | not-tested | pass | pass | pass | pass | pass | pass | pass | pass (ansible-core 2.16.20) | 2026-12-06 |
| 7.10.3 | 385145.1.82 | pass (ansible-core 2.21.6) | pass | not-tested | pass | pass | pass | pass | pass | pass | pass | pass (ansible-core 2.16.20) | 2026-12-06 |
| 7.10.0.5 | 366930.1.690 | not-tested | pass | not-tested | pass (ansible-core 2.21.6) | pass (ansible-core 2.21.6) | pass | pass | pass | pass | pass | not-tested | 2026-12-07 |
|  |  | not tested: container image pre-release below 7.10.3; VM edge runs the edge targets |  |  |  |  |  |  |  |  |  |  |  |
| 7.10.0.4 | 366930.1.688 | not-tested | pass (ansible-core 2.21.7) | not-tested | pass (ansible-core 2.21.7) | pass (ansible-core 2.21.7) | pass | pass | pass | pass | pass | not-tested | 2026-12-17 |
|  |  | not tested: container image pre-release below 7.10.3; VM edge runs the edge targets |  |  |  |  |  |  |  |  |  |  |  |
| 7.10.0.3 | 366930.1.377 | pass | pass | not-tested | pass | pass | pass | pass | pass | pass | pass | not-tested | 2026-11-10 |
| 7.9.1 | 355587.1.19 | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | 2026-11-07 |
| 7.9.0.5 | 352809.1.262 | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | 2026-12-16 |
| 7.8.4.3 | 349102.1.48 | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | 2026-11-07 |
| 7.7.0.2 | 334623.1.61 | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | 2026-11-07 |
| 7.6.0 | 329337.1.4 | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | unsupported | 2026-11-07 |

## Filing an issue

[Open an issue](https://github.com/Qumulo/qumulo-ansible/issues/new/choose) and choose the form that fits: a bug report or a request. Give:

- the collection version (`ansible-galaxy collection list qumulo.cluster`), the Qumulo Core version of the cluster, and
  the ansible-core version (`ansible --version`);
- the platform: a hardware cluster, Cloud Native Qumulo (CNQ), or a virtual or hardware edge;
- the task that failed and the module's output.

Leave out passwords, tokens and keys, your clusters' addresses and host names, and anything else you would not publish.
This repository is public, and so is every issue and comment in it.

The maintainers read the issues. A fix reaches you in a release, which [CHANGELOG.md](CHANGELOG.md) announces.

## Security

Do not open an issue for a vulnerability. Report it as [SECURITY.md](SECURITY.md) says.

## License

MIT, except the plugins that import ansible-core, which are GPL-3.0-or-later. See [LICENSE](LICENSE) and
[LICENSES/GPL-3.0-or-later.txt](LICENSES/GPL-3.0-or-later.txt).
