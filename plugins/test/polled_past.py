# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.polled_past, which plugins/test/polled_past.yml documents."""

from __future__ import annotations

from collections.abc import Mapping

from ansible.errors import AnsibleFilterError


def _status(value):
    """value as an int, read as Jinja's int filter reads it: a number, a numeric string, or 0 for anything else."""
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            return int(float(value))
        except (TypeError, ValueError):
            return 0


def polled_past(result):
    """Whether result carries a failure a wait polls past: no answer, a cluster not ready, or a 5xx."""
    if not isinstance(result, Mapping):
        raise AnsibleFilterError(f"polled_past takes a module's registered result, not {result!r}")
    return bool(result.get("cluster_unanswered") or result.get("cluster_not_ready") or _status(result.get("status")) >= 500)


class TestModule:
    def tests(self):
        return {"polled_past": polled_past}
