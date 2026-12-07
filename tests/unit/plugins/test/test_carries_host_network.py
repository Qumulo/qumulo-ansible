# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.carries_host_network: whether a /v3/network/status answer shows a HOST network on a frontend device, as
the baseline's step 2 judges it (#568)."""

from __future__ import annotations

import pytest
from ansible.errors import AnsibleFilterError
from ansible_collections.qumulo.cluster.plugins.test import carries_host_network as plugin
from ansible_collections.qumulo.cluster.plugins.test.carries_host_network import carries_host_network
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.test_network import STATIC_STATUS, VM_HOSTED_STATUS, VM_STATUS, device, entry, node


@pytest.mark.parametrize(
    ("status", "carries"),
    [
        pytest.param(VM_STATUS, False, id="the host's addresses alone, as before the HOST network applies"),
        pytest.param(VM_HOSTED_STATUS, True, id="a HOST entry beside the host's addresses"),
        pytest.param([node(1, device("eth0", entry(0, assigned_by="HOST", netmask=""), key="api_network_specific_fields"))], True, id="the OpenAPI key"),
        pytest.param(STATIC_STATUS, False, id="hardware on static addresses"),
        pytest.param([node(1, device("eth1", entry(0, assigned_by="HOST", netmask=""), use="BACKEND"))], False, id="on a backend device only"),
        pytest.param([], False, id="no node"),
    ],
)
def test_a_frontend_device_s_entry_assigned_by_host_carries_a_host_network(status, carries):
    assert carries_host_network(status) is carries


@pytest.mark.parametrize("status", [None, {"devices": []}, "x"], ids=["null", "a mapping", "a string"])
def test_a_value_that_is_not_a_list_of_nodes_fails_the_test(status):
    with pytest.raises(AnsibleFilterError, match="carries_host_network takes the network status"):
        carries_host_network(status)


def test_the_plugin_registers_the_test_by_its_name():
    assert plugin.TestModule().tests() == {"carries_host_network": carries_host_network}
