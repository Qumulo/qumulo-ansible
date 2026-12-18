# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""removed_options.refusal: the message the action plugin refuses a removed option with, before its module runs."""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.plugin_utils.removed_options import refusal

SHARE_OR_EXPORT = "tenant_id was removed in release 0.3.0 of qumulo.cluster; name the tenant with tenant, or with tenants for several"


@pytest.mark.parametrize("module", ["qumulo.cluster.smb_share", "qumulo.cluster.nfs_export"])
@pytest.mark.parametrize("value", [1, None, "1"])
def test_tenant_id_on_a_share_or_an_export_is_refused_naming_tenant_whatever_its_value(module, value):
    assert refusal(module, {"share_name": "projects", "tenant_id": value}) == SHARE_OR_EXPORT


@pytest.mark.parametrize("module", ["qumulo.cluster.smb_share", "qumulo.cluster.nfs_export"])
def test_a_share_or_an_export_without_tenant_id_is_not_refused(module):
    assert refusal(module, {"share_name": "projects", "tenant": "eng"}) is None


def test_tenant_id_on_a_frontend_network_is_refused_naming_each_network_that_sets_it():
    networks = [{"id": 1, "tenant_id": 1}, {"id": 2, "tenant": "eng"}, {"id": 3, "tenant_id": None}]

    assert refusal("qumulo.cluster.network_config", {"frontend_networks": networks}) == (
        "frontend_networks[0] and frontend_networks[2] set tenant_id, which was removed in release 0.3.0 of qumulo.cluster; name a "
        "network's tenant with tenant, or leave tenant out to keep the tenant the cluster reports"
    )


def test_tenant_id_on_one_frontend_network_is_refused_in_the_singular():
    assert refusal("qumulo.cluster.network_config", {"frontend_networks": [{"id": 4}, {"id": 1, "tenant_id": 1}]}) == (
        "frontend_networks[1] sets tenant_id, which was removed in release 0.3.0 of qumulo.cluster; name a network's tenant with "
        "tenant, or leave tenant out to keep the tenant the cluster reports"
    )


@pytest.mark.parametrize(
    "args",
    [
        pytest.param({"frontend_networks": [{"id": 1, "tenant": "Default"}]}, id="tenant by name"),
        pytest.param({"managed_interfaces": {"frontend_vlans": []}}, id="no frontend_networks"),
        pytest.param({"frontend_networks": None}, id="null frontend_networks"),
        pytest.param({"frontend_networks": "not a list"}, id="frontend_networks the module refuses itself"),
        pytest.param({"frontend_networks": ["not a dict"]}, id="an entry the module refuses itself"),
    ],
)
def test_network_config_without_tenant_id_is_not_refused(args):
    assert refusal("qumulo.cluster.network_config", args) is None


@pytest.mark.parametrize("module", ["qumulo.cluster.smb_info", "qumulo.cluster.tenancy_plan", "qumulo.cluster.edge_rebuild_preflight"])
def test_another_module_is_not_refused_for_a_tenant_id_its_own_rules_judge(module):
    """tenancy_plan and the edge_rebuild preflight refuse an inventory's tenant_id themselves, naming the tenant."""
    assert refusal(module, {"tenant_id": 1, "smb_shares": [{"share_name": "x", "tenant_id": 1}]}) is None
