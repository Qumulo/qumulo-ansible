# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.carries_host_network, which plugins/test/carries_host_network.yml documents."""

from __future__ import annotations

from collections.abc import Mapping

from ansible.errors import AnsibleFilterError
from ansible_collections.qumulo.cluster.plugins.module_utils.network import carries_host_network as _carries


def carries_host_network(status):
    """Whether status, a /v3/network/status answer, shows a HOST network on a frontend device, as step 2 judges it."""
    if not isinstance(status, list) or not all(isinstance(node, Mapping) for node in status):
        raise AnsibleFilterError(f"carries_host_network takes the network status, a list with one entry per node, not {status!r}")
    return _carries(status)


class TestModule:
    def tests(self):
        return {"carries_host_network": carries_host_network}
