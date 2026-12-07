# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""tenancy_plan.formed_cluster: plan's cluster option for a newly formed host-managed edge, and for that edge as the
edge_rebuild replay's tenant 1 pass leaves it."""

from __future__ import annotations

from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy import SWITCHES
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy_plan import first_pass, formed_cluster

FORMED = ([{"id": 1, "name": "Default"}], {"managed_interfaces": None, "frontend_networks": []})
HOST0 = {"id": 0, "name": "Default", "type": "HOST"}
FACTORY = {"smb_shares": [{"share_name": "Files", "tenant_id": 1}], "nfs_exports": [{"export_path": "/", "tenant_id": 1}]}


def passed(tenants, network=None):
    return first_pass(tenants, *FORMED, network)


def held(cluster):
    """Each network of the document as (id, tenant_id, tenant)."""
    return [(item["id"], item.get("tenant_id"), item.get("tenant")) for item in cluster["network"]["frontend_networks"]]


def test_the_newly_formed_edge_holds_default_with_every_service_on_and_the_factory_share_and_export():
    cluster = formed_cluster()

    assert cluster == {
        "tenants": [{"id": 1, "name": "Default", **dict.fromkeys(SWITCHES, True), "networks": [], "identity_config_id": 1}],
        "network": {"managed_interfaces": None, "frontend_networks": []},
        "protection_type": None,
        **FACTORY,
        "nfs_overrides": {},
        "nfs_settings": {},
    }


def test_the_pass_renames_tenant_1_and_puts_its_networks_in_it():
    cluster = formed_cluster(passed([{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}]))

    assert cluster["tenants"][0]["name"] == "it-one"
    assert cluster["tenants"][0]["networks"] == [0]
    assert held(cluster) == [(0, 1, "it-one")]
    assert {key: cluster[key] for key in FACTORY} == FACTORY


def test_a_floating_range_the_pass_writes_is_on_its_network():
    tenants = [{"name": "Default", "networks": [{**HOST0, "floating_ip_ranges": ["192.0.2.50"]}]}, {"name": "it-second", "networks": []}]

    cluster = formed_cluster(passed(tenants))

    assert cluster["network"]["frontend_networks"][0]["floating_ip_ranges"] == ["192.0.2.50"]
    assert held(cluster) == [(0, 1, "Default")]


def test_owned_parts_without_floating_ips_still_write_the_pass_s_networks():
    """The edge_rebuild role always owns networks; a Terraform-owned network.floating_ips leaves the floating addresses out."""
    tenants = [{"name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}]

    cluster = formed_cluster(passed(tenants), ["interfaces", "networks"])

    assert held(cluster) == [(0, 1, "Default")]
    assert cluster["tenants"][0]["networks"] == [0]


def test_a_backend_bond_network_the_pass_writes_is_in_tenant_1_as_the_cluster_puts_it():
    """G-TENANT-BACKEND: with one tenant the network PUT puts every network sent with no tenant in that tenant. network_info
    names no tenant for a backend-bond network, by its id alone."""
    network = {"managed_interfaces": {"backend_bond_config": {"networks": [5]}}, "frontend_networks": [{"id": 5, "name": "back", "type": "DHCP"}]}

    cluster = formed_cluster(passed([{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}], network))

    assert cluster["tenants"][0]["networks"] == [0, 5]
    assert sorted(held(cluster)) == [(0, 1, "it-one"), (5, 1, None)]
