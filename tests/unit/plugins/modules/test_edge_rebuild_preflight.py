# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.edge_rebuild_preflight, driven through FakeQumulo. Response bodies follow what Qumulo Core 7.10.3 returns."""

from __future__ import annotations

from typing import NamedTuple

import pytest
from ansible_collections.qumulo.cluster.plugins.filter.tenancy_first_pass import tenancy_first_pass
from ansible_collections.qumulo.cluster.plugins.module_utils import continuity as edge_rebuild_continuity
from ansible_collections.qumulo.cluster.plugins.module_utils import rebuild
from ansible_collections.qumulo.cluster.plugins.module_utils.replication import describe_source, describe_target
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy import SWITCHES
from ansible_collections.qumulo.cluster.plugins.module_utils.tenancy_plan import FLAG_WAY, replay
from ansible_collections.qumulo.cluster.plugins.modules import edge_rebuild_preflight
from ansible_collections.qumulo.cluster.plugins.modules import tenancy_plan as tenancy_plan_module
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fake_qumulo import CLUSTER_ID
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_replication import SOURCE_STATUS, TARGET_STATUS
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_replication import snapshot as replication_snapshot
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_tenancy import (
    CORP,
    FINANCE,
    HOSTED_WITHOUT_TENANT_1_CAPTURE,
    NAMED_DEFAULT,
    NAMED_DEFAULT_CAPTURE,
    NAMED_DEFAULT_DOCUMENT,
    NAMED_ENG,
    ONE_WITH_SPARE,
    ONE_WITH_SPARE_CAPTURE,
    TWO,
    TWO_WITH_SPARE,
    TWO_WITH_SPARE_CAPTURE,
    WITH_SPARE_CAPTURE,
    WITHOUT_TENANT_1,
    WITHOUT_TENANT_1_CAPTURE,
)
from ansible_collections.qumulo.cluster.tests.unit.plugins.module_utils.fixtures_tenancy import ENG as ENG_WITHOUT_TENANT_1

CONNECTION = {"api_host": "qumulo.example.com", "api_password": "secret", "expected_cluster_uuid": CLUSTER_ID}
HUB_UUID = "4b3c802f-8201-42b7-bb41-28f562cd8dfd"
FACTORY_USERS = [{"id": "500", "name": "admin"}, {"id": "501", "name": "guest"}]
FACTORY_GROUPS = [{"id": "513", "name": "Users"}, {"id": "514", "name": "Guests"}]
DHCP = {"managed_interfaces": None, "frontend_networks": [{"id": 1, "name": "Default", "addresses": {"type": "DHCP", "dhcp_addresses": {}}}]}
STATIC = {
    "id": 1,
    "name": "Default",
    "addresses": {
        "type": "STATIC",
        "static_addresses": {"default_gateway": "10.0.0.1", "ip_ranges": ["10.0.0.5"], "floating_ip_ranges": [], "netmask": "255.255.255.0"},
    },
}
LOCAL_KEY_STORE = {"type": "Local", "status": "Encrypted", "ca_cert_expiry": None, "client_cert_expiry": None}


DEFAULT_TENANT = {"id": 1, "name": "Default", "networks": [1], "identity_config_id": 1}  # network 1 as a newly formed edge holds it


def tenant(tenant_id, name, networks=(), **switches):
    """A tenant as the tenant list answers it, every service on unless switches turn it off."""
    return {"id": tenant_id, "name": name, **dict.fromkeys(SWITCHES, True), **switches, "networks": list(networks), "identity_config_id": 1}


def share(name, tenant_id=1):
    return {"id": f"{tenant_id}-{name}", "share_name": name, "fs_path": "/", "tenant_id": tenant_id}


def export(path, tenant_id=1):
    return {"id": f"{tenant_id}-{path}", "export_path": path, "fs_path": "/", "tenant_id": tenant_id}


def held(make, item):
    """A share or export the edge holds: its name, in tenant 1, or a (name, tenant id) pair."""
    return make(*item) if isinstance(item, tuple) else make(item)


def quota(path):
    return {"id": "3", "path": path, "limit": "1000000000", "capacity_usage": "0"}


def policy(name):
    return {"id": 1, "policy_name": name, "source_file_path": "/data/", "enabled": True}


def spoke(*local_roots, type_="PORTAL_READ_WRITE", state="ACCEPTED", status="ACTIVE", spoke_id=1, hub_uuid=HUB_UUID):
    roots = [{"local_root": file_id, "remote_root": "900", "remote_root_path": "/data/", "authorized": True} for file_id in local_roots]
    return {
        "id": spoke_id,
        "type": type_,
        "state": state,
        "status": status,
        "hub_hosts": [{"address": "10.0.0.10", "port": 3713}],
        "hub_id": 3,
        "hub_cluster_uuid": hub_uuid,
        "roots": roots,
    }


def source_status(rid, *, source="/src", target="/dst", target_uuid=HUB_UUID, state="ESTABLISHED", **extra):
    """A source status record as GET /v2/replication/source-relationships/status/ lists it, from this edge to a peer."""
    return {
        **SOURCE_STATUS,
        "id": rid,
        "source_cluster_uuid": CLUSTER_ID.upper(),
        "target_cluster_uuid": target_uuid,
        "source_root_path": source + "/",
        "target_root_path": target + "/",
        "state": state,
        **extra,
    }


def target_status(rid, *, source="/src", target="/dst", source_uuid=HUB_UUID, state="ESTABLISHED", read_only=True, **extra):
    """A target status record as GET /v2/replication/target-relationships/status/ lists it, from a peer into this edge."""
    return {
        **TARGET_STATUS,
        "id": rid,
        "source_cluster_uuid": source_uuid,
        "target_cluster_uuid": CLUSTER_ID,
        "source_root_path": source + "/",
        "target_root_path": target + "/",
        "state": state,
        "target_root_read_only": read_only,
        "recovery_point": "2026-11-01T10:00:00.000000000Z",
        **extra,
    }


def snapshot(sid, *owners):
    """A snapshot as GET /v4/snapshots/status/ lists it, owned by the relationships whose ids owners gives."""
    return replication_snapshot(sid, f"{sid}_replication", owners=owners)


def child(name, *, files=0, links=0, directory=True):
    """One child of a directory as GET aggregates lists it; files and links count everything under it."""
    return {
        "name": name,
        "type": "FS_FILE_TYPE_DIRECTORY" if directory else "FS_FILE_TYPE_FILE",
        "num_files": str(files if directory else 1),
        "num_directories": "0",
        "num_symlinks": str(links),
        "num_other_objects": "0",
    }


def entry(path, *, directory=False):
    """One entry of a directory as GET entries lists it."""
    return {"path": path + ("/" if directory else ""), "name": path.rsplit("/", 1)[1], "type": "FS_FILE_TYPE_DIRECTORY" if directory else "FS_FILE_TYPE_FILE"}


def expect_listing(fake, path, listed):
    """Scripts the entries reads of a directory the aggregates count empty, and of each directory under it."""
    entries = listed.get(path, [])
    fake.expect("GET", f"/v1/files/{path.replace('/', '%2F')}/entries/?limit=1000", response={"files": entries, "paging": {"next": ""}})
    for item in entries:
        if item["type"] == "FS_FILE_TYPE_DIRECTORY":
            expect_listing(fake, item["path"].rstrip("/"), listed)


def expect_edge(
    fake,
    *,
    tenants=(DEFAULT_TENANT,),
    shares=("Files",),
    exports=("/",),
    quotas=(),
    policies=(),
    users=(),
    groups=(),
    spoke_roots=None,
    spoke_fields=None,
    network=None,
    key_store=None,
    source=(),
    target=(),
    objects=(),
    s3_keys=(),
    tokens=(),
    local=None,
    listed=None,
    snapshots=0,
):
    """Scripts every read, in the module's order.

    source and target hold status records, or ids for a default record of each; snapshots is a count, or the
    snapshots themselves. shares and exports hold names, each in tenant 1, or (name, tenant id) pairs.

    spoke_roots maps each spoke root's file id to its path, or is a list of such maps, one per portal, each to a hub of
    its own; spoke_fields sets the first spoke's type, state or status;
    local maps each directory whose aggregates the module reads, "/" first, to its children; listed maps a directory the
    aggregates count empty, which the module then lists, to its entries.
    """
    fake.expect("GET", "/v3/network", response=network or DHCP, etag='"n1"')
    fake.expect("GET", "/v1/multitenancy/tenants/", response={"entries": list(tenants)})
    fake.expect("GET", "/v3/smb/shares/", response={"entries": [held(share, item) for item in shares]})
    fake.expect("GET", "/v3/nfs/exports/", response={"entries": [held(export, item) for item in exports]})
    fake.expect("GET", "/v1/files/quotas/status/?limit=1000", response={"quotas": [quota(path) for path in quotas], "paging": {"next": ""}})
    fake.expect("GET", "/v3/snapshots/policies/status/", response={"entries": [policy(name) for name in policies]})
    fake.expect("GET", "/v1/users/", response=FACTORY_USERS + [{"id": str(600 + i), "name": name} for i, name in enumerate(users)])
    fake.expect("GET", "/v1/groups/", response=FACTORY_GROUPS + [{"id": str(700 + i), "name": name} for i, name in enumerate(groups)])
    if spoke_roots is None:
        fake.expect("GET", "/v2/portal/spokes/", response={"entries": []})
    else:
        portals = spoke_roots if isinstance(spoke_roots, list) else [spoke_roots]
        entries = [
            spoke(
                *roots,
                spoke_id=index + 1,
                hub_uuid=HUB_UUID if index == 0 else f"00000000-0000-4000-8000-00000000010{index}",
                **((spoke_fields or {}) if index == 0 else {}),
            )
            for index, roots in enumerate(portals)
        ]
        fake.expect("GET", "/v2/portal/spokes/", response={"entries": entries})
        for roots in portals:
            for file_id, path in roots.items():
                fake.expect("GET", f"/v1/files/{file_id}/info/attributes", response={"id": file_id, "path": path, "type": "FS_FILE_TYPE_DIRECTORY"})
    fake.expect("GET", "/v2/encryption/key-store/status", response=key_store or LOCAL_KEY_STORE)
    fake.expect(
        "GET", "/v2/replication/source-relationships/status/", response=[record if isinstance(record, dict) else source_status(record) for record in source]
    )
    fake.expect(
        "GET", "/v2/replication/target-relationships/status/", response=[record if isinstance(record, dict) else target_status(record) for record in target]
    )
    fake.expect("GET", "/v3/replication/object-relationships/", response=[{"id": rid} for rid in objects])
    fake.expect("GET", "/v1/s3/access-keys/?limit=1000", response={"entries": [{"access_key_id": key} for key in s3_keys], "paging": {"next": None}})
    fake.expect("GET", "/v1/auth/access-tokens/?limit=1000", response={"entries": [{"id": token} for token in tokens], "paging": {"next": None}})
    roots = [path.rstrip("/") for portal in (spoke_roots if isinstance(spoke_roots, list) else [spoke_roots or {}]) for path in portal.values()]
    for directory, children in (local or {"/": []}).items():
        ref = directory.replace("/", "%2F")
        fake.expect("GET", f"/v1/files/{ref}/aggregates/", response={"path": directory, "files": children})
        for item in children:
            path = directory.rstrip("/") + "/" + item["name"]
            counted = int(item["num_files"]) + int(item["num_symlinks"]) + int(item["num_other_objects"])
            if item["type"] == "FS_FILE_TYPE_DIRECTORY" and path not in roots and not counted and not any(root.startswith(path + "/") for root in roots):
                expect_listing(fake, path, listed or {})
    entries = [snapshot(str(i)) for i in range(snapshots)] if isinstance(snapshots, int) else list(snapshots)
    fake.expect("GET", "/v4/snapshots/status/?limit=1000", response={"entries": entries, "paging": {"next": None}})


def test_an_edge_that_holds_only_what_the_inventory_declares_passes(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "projects"), exports=("/", "/projects"), quotas=("/data/",), policies=("hourly",))

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "smb_shares": [{"share_name": "projects", "fs_path": "/projects"}],
            "nfs_exports": [{"export_path": "/projects", "fs_path": "/projects"}],
            "quotas": ["/data"],
            "snapshot_policies": ["hourly"],
        },
    )

    assert not result.get("failed"), result["msg"]
    assert result["changed"] is False
    assert (result["drift"], result["unreplayable"], result["acknowledged"]) == ([], [], [])


def test_the_factory_share_and_export_and_the_built_in_identities_are_never_drift(fake_api, run_module):
    expect_edge(fake_api())

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_second_run_in_one_process_checks_as_the_first(fake_api, run_module):
    """An in-process runner reuses the module's argument spec, so a run must leave its defaults as it found them."""
    fake = fake_api()
    expect_edge(fake)
    expect_edge(fake)

    first = run_module(edge_rebuild_preflight, CONNECTION)
    second = run_module(edge_rebuild_preflight, CONNECTION)

    assert not first.get("failed"), first["msg"]
    assert second == first


@pytest.mark.parametrize(
    ("live", "drift", "listed"),
    [
        ({"shares": ("Files", "scratch")}, {"area": "smb_shares", "tenant": "Default", "name": "scratch"}, "smb_shares 'scratch' in tenant Default"),
        ({"exports": ("/", "/scratch")}, {"area": "nfs_exports", "tenant": "Default", "name": "/scratch"}, "nfs_exports '/scratch' in tenant Default"),
        ({"quotas": ("/scratch/",)}, {"area": "quotas", "name": "/scratch"}, "quotas '/scratch'"),
        ({"policies": ("nightly",)}, {"area": "snapshot_policies", "name": "nightly"}, "snapshot_policies 'nightly'"),
        ({"users": ("svc-backup",)}, {"area": "local_users", "name": "svc-backup"}, "local_users 'svc-backup'"),
        ({"groups": ("edge-admins",)}, {"area": "local_groups", "name": "edge-admins"}, "local_groups 'edge-admins'"),
        ({"spoke_roots": {"100": "/hub-data/"}}, {"area": "portal_roots", "name": "/hub-data"}, "portal_roots '/hub-data'"),
        ({"tenants": (DEFAULT_TENANT, tenant(2, "eng"))}, {"area": "tenants", "name": "eng"}, "tenants 'eng'"),
    ],
    ids=["share", "export", "quota", "policy", "user", "group", "portal-root", "tenant"],
)
def test_state_the_inventory_does_not_declare_is_drift_and_fails_naming_it(fake_api, run_module, live, drift, listed):
    expect_edge(fake_api(), **live)

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["failed"]
    assert result["drift"] == [{**drift, "declared_absent": False}]
    assert result["msg"] == (
        f"the edge holds state its inventory does not declare, which a rebuild would lose: {listed}. "
        "Declare it in the inventory, or set ignore_drift to rebuild without it"
    )


def test_drift_lists_every_undeclared_name_sorted_within_its_area(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "b-share", "a-share"), users=("svc-1",))

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["drift"] == [
        {"area": "smb_shares", "tenant": "Default", "name": "a-share", "declared_absent": False},
        {"area": "smb_shares", "tenant": "Default", "name": "b-share", "declared_absent": False},
        {"area": "local_users", "name": "svc-1", "declared_absent": False},
    ]
    assert "smb_shares 'a-share' in tenant Default, 'b-share' in tenant Default; local_users 'svc-1'." in result["msg"]


def test_share_names_compare_without_case_as_the_server_does(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "Projects"))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "smb_shares": [{"share_name": "projects"}]})

    assert not result.get("failed"), result["msg"]


def test_local_user_and_group_names_compare_without_case_as_the_server_does(fake_api, run_module):
    expect_edge(fake_api(), users=("svc-backup",), groups=("edge-admins",))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "local_users": ["SVC-Backup"], "local_groups": ["EDGE-Admins"]})

    assert not result.get("failed"), result["msg"]


def test_a_local_user_declared_absent_in_another_letter_case_is_drift(fake_api, run_module):
    expect_edge(fake_api(), users=("svc-old",))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "local_users": ["SVC-Old"], "declared_absent": {"local_users": ["SVC-Old"]}})

    assert result["failed"] is True
    assert "the edge still holds state its inventory declares absent: local_users 'svc-old'" in result["msg"]


def test_declared_paths_compare_without_a_trailing_slash(fake_api, run_module):
    expect_edge(fake_api(), quotas=("/data/",), spoke_roots={"100": "/hub-data/"})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "quotas": ["/data/"], "portal_roots": ["/hub-data/"]})

    assert not result.get("failed"), result["msg"]


MOVED_ROOT_DRIFT = (
    "the edge holds state its inventory does not declare, which a rebuild would lose: portal_roots '/projects-2026/data'. "
    "Declare it in the inventory, or set ignore_drift to rebuild without it"
)


# Renaming a directory above a spoke root moves the root (specs/005-portal-pairing, research R14), so the spoke reports
# it under the new path while the inventory still lists the old one; portal_spoke's rule tells such a root.
@pytest.mark.parametrize("hub_root", ["/data", "/data/"])
def test_an_undeclared_spoke_root_that_may_be_a_listed_root_moved_says_so(fake_api, run_module, hub_root):
    expect_edge(fake_api(), spoke_roots={"100": "/projects-2026/data/"})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/projects/data/"], "portal_hub_roots": {"/projects/data/": hub_root}})

    assert result["failed"]
    assert result["drift"] == [{"area": "portal_roots", "name": "/projects-2026/data", "declared_absent": False}]
    assert result["msg"] == (
        f"{MOVED_ROOT_DRIFT}. Portal root /projects-2026/data may be /projects/data, which qumulo_portal.roots lists, moved "
        "when a directory above it was renamed: rename the directory back, or change every inventory path under the renamed "
        "directory, not only qumulo_portal.roots"
    )


def test_the_moved_root_sentence_comes_after_the_drift_reason_and_before_the_tenant_1_sentence(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Corp", networks=[1]),), spoke_roots={"100": "/projects-2026/data/"})

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "Corp"}], "portal_roots": ["/projects/data"], "portal_hub_roots": {"/projects/data": "/data"}},
    )

    reason = result["msg"].index("Declare it in the inventory, or set ignore_drift to rebuild without it")
    moved = result["msg"].index("Portal root /projects-2026/data may be /projects/data")
    first = result["msg"].index("Tenant 1 is Corp on the edge")
    assert reason < moved < first


@pytest.mark.parametrize(
    ("roots", "options"),
    [
        ({"100": "/projects-2026/data/"}, {"portal_roots": ["/projects/data"]}),
        ({"100": "/projects-2026/data/"}, {"portal_roots": ["/projects/data"], "portal_hub_roots": {"/projects/data": "/other"}}),
        ({"100": "/projects-2026/data/", "101": "/projects/data/"}, {"portal_roots": ["/projects/data"], "portal_hub_roots": {"/projects/data": "/data"}}),
        ({"100": "/projects-2026/data/"}, {"portal_roots": ["/projects/data"], "portal_hub_roots": {"/projects/data": None}}),
        (
            [{"101": "/projects/data/"}, {"100": "/projects-2026/data/"}],
            {"portal_roots": ["/projects/data"], "portal_hub_roots": {"/projects/data": "/data"}},
        ),
    ],
    ids=["no-hub-roots-given", "another-hub-root", "the-listed-root-is-held", "a-listed-root-without-a-hub-root", "the-listed-root-is-held-by-another-portal"],
)
def test_an_undeclared_spoke_root_is_drift_alone_where_no_listed_root_may_have_moved_there(fake_api, run_module, roots, options):
    expect_edge(fake_api(), spoke_roots=roots)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **options})

    assert result["failed"]
    assert result["msg"] == MOVED_ROOT_DRIFT


def test_export_paths_compare_without_a_trailing_slash(fake_api, run_module):
    expect_edge(fake_api(), exports=("/", "/projects/"))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "nfs_exports": [{"export_path": "/projects"}]})

    assert not result.get("failed"), result["msg"]


def test_what_the_inventory_declares_absent_and_the_edge_holds_is_drift(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "projects", "scratch"))

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "smb_shares": [{"share_name": "projects"}, {"share_name": "Scratch", "state": "absent"}]},
    )

    assert result["failed"]
    assert result["drift"] == [{"area": "smb_shares", "tenant": "Default", "name": "scratch", "declared_absent": True}]
    assert result["msg"] == (
        "the edge still holds state its inventory declares absent: smb_shares 'scratch' in tenant Default. "
        "Apply the inventory to the edge first, or set ignore_drift to rebuild without it"
    )


def test_what_the_inventory_declares_absent_and_the_edge_lacks_passes(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "projects"))

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "smb_shares": [{"share_name": "projects"}, {"share_name": "scratch", "state": "absent"}]},
    )

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_declared_absent_takes_only_the_drift_areas(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "declared_absent": {"portal_roots": ["/data"]}})

    assert result["failed"]
    assert "declared_absent.portal_roots" in result["msg"]


def test_undeclared_and_declared_absent_drift_are_reported_in_one_message(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "scratch"), users=("svc-old",))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "local_users": ["svc-old"], "declared_absent": {"local_users": ["svc-old"]}})

    assert result["msg"] == (
        "the edge holds state its inventory does not declare, which a rebuild would lose: smb_shares 'scratch' in tenant Default. "
        "Declare it in the inventory, or set ignore_drift to rebuild without it. "
        "the edge still holds state its inventory declares absent: local_users 'svc-old'. "
        "Apply the inventory to the edge first, or set ignore_drift to rebuild without it"
    )


def test_ignore_drift_reports_drift_without_failing(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "scratch"))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == [{"area": "smb_shares", "tenant": "Default", "name": "scratch", "declared_absent": False}]


def test_ignore_drift_still_fails_on_unreplayable_state(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "scratch"), tokens=("t1",))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"] == (
        "the edge holds state the replay cannot create again: access_tokens (1 access token). "
        "List access_tokens in acknowledge to rebuild without it and recreate it by hand afterwards"
    )
    assert result["drift"] == [{"area": "smb_shares", "tenant": "Default", "name": "scratch", "declared_absent": False}]


STATIC_LOSES = "network 1 'Default' loses type STATIC, netmask 255.255.255.0, default_gateway 10.0.0.1 and ip_ranges [10.0.0.5]"
STATIC_REMEDY = (
    "; for network, list network 1 (Default) with its name, type, netmask, default_gateway and ip_ranges under the tenant that is "
    "to hold it in qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant, and with it every "
    "other network the edge is to keep"
)
VLAN_42_DETAIL = "VLAN 42 (network_id 3 'tagged', mtu 1500)"
VLAN_REMEDY = "; for network, list network 1, which VLAN 42 carries, under its tenant in qumulo_tenants with vlan_id 42, so the replay derives the VLAN"
# The same for a VLAN with an mtu, which the listing gives too, since a tenant network's mtu is its VLAN's.
VLAN_REMEDY_1500 = VLAN_REMEDY.replace("with vlan_id 42", "with vlan_id 42 and mtu 1500")
TAGGED = {
    "managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3, "mtu": 1500}]},
    "frontend_networks": [DHCP["frontend_networks"][0], {"id": 3, "name": "tagged", "addresses": {"type": "DHCP", "dhcp_addresses": {}}}],
}
# Network 1 on VLAN 42, which the rebuilt edge keeps with nothing listed, so the VLAN is the network area's.
TAGGED_1 = {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 1, "mtu": 1500}]}, "frontend_networks": DHCP["frontend_networks"]}
# The same VLAN with network 4 as its secondary network, which the rebuilt edge lacks with nothing listed.
TAGGED_1_AND_4 = {
    "managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 1, "secondary_network_id": 4, "mtu": 1500}]},
    "frontend_networks": [DHCP["frontend_networks"][0], {"id": 4, "name": "Default6", "addresses": {"type": "DHCP", "dhcp_addresses": {}}}],
}
# A STATIC network on the backend bond, which a listing under a tenant would move to the frontend bond in that tenant.
STATIC_ON_THE_BOND = {
    "managed_interfaces": {"backend_bond_config": {"interface_name": "bond1", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [5]}},
    "frontend_networks": [DHCP["frontend_networks"][0], {**STATIC, "id": 5, "name": "backend"}],
}


@pytest.mark.parametrize(
    ("live", "area", "detail", "remedy"),
    [
        ({"network": {"managed_interfaces": None, "frontend_networks": [STATIC]}}, "network", STATIC_LOSES, STATIC_REMEDY),
        (
            {"network": {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "mtu": 1500}]}, "frontend_networks": []}},
            "network",
            "VLAN 42 (no network, mtu 1500)",
            "; for network, declare VLAN 42 in qumulo_network.managed_interfaces.frontend_vlans",
        ),
        ({"network": TAGGED_1}, "network", "VLAN 42 (network_id 1 'Default', mtu 1500)", VLAN_REMEDY_1500),
        (
            {"network": {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 1}]}, "frontend_networks": DHCP["frontend_networks"]}},
            "network",
            "VLAN 42 (network_id 1 'Default')",
            VLAN_REMEDY,
        ),
        (
            {"network": TAGGED_1_AND_4},
            "network",
            "VLAN 42 (network_id 1 'Default', secondary_network_id 4 'Default6', mtu 1500)",
            VLAN_REMEDY_1500,  # network 4, which the rebuilt edge lacks, is the drift's
        ),
        ({"key_store": {**LOCAL_KEY_STORE, "type": "KMS"}}, "kmip", "the key store is KMS, not Local", ""),
        ({"objects": ("o1",)}, "replication", "object relationship o1", ""),
        ({"s3_keys": ("AK1", "AK2")}, "s3_keys", "2 S3 access keys", ""),
        ({"tokens": ("t1",)}, "access_tokens", "1 access token", ""),
    ],
    ids=["static-network", "vlan-of-no-network", "vlan", "vlan-no-mtu", "vlan-secondary", "kmip", "object-replication", "s3-keys", "access-tokens"],
)
def test_state_the_replay_cannot_create_fails_naming_its_area(fake_api, run_module, live, area, detail, remedy):
    """The network area's remedy is worded for each detail, a VLAN that carries no network's among them.
    ignore_drift waives the drift of a network the rebuilt edge lacks, which the drift tests cover."""
    expect_edge(fake_api(), **live)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert result["failed"]
    assert result["unreplayable"] == [{"area": area, "detail": detail}]
    assert result["msg"] == (
        f"the edge holds state the replay cannot create again: {area} ({detail}). "
        f"List {area} in acknowledge to rebuild without it and recreate it by hand afterwards{remedy}"
    )


def test_a_static_network_on_the_backend_bond_the_listing_leaves_out_is_drift_with_the_bond_hint(fake_api, run_module):
    expect_edge(fake_api(), network=STATIC_ON_THE_BOND)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1})

    assert result["unreplayable"] == []
    assert result["msg"].endswith(
        "List network 5 (backend), on this edge's backend bond, in qumulo_network.frontend_networks with no tenant, and the "
        "bond in qumulo_network.managed_interfaces"
    )


def test_the_network_remedy_is_tied_to_the_network_area_beside_another_area(fake_api, run_module):
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [STATIC]}, key_store={**LOCAL_KEY_STORE, "type": "KMS"})

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["msg"] == (
        f"the edge holds state the replay cannot create again: network ({STATIC_LOSES}); kmip (the key "
        "store is KMS, not Local). List network and kmip in acknowledge to rebuild without them and recreate them by hand "
        f"afterwards{STATIC_REMEDY}"
    )


def test_the_network_area_joins_its_details_with_semicolons(fake_api, run_module):
    """A network detail holds commas of its own."""
    static_on_42 = {"managed_interfaces": TAGGED_1["managed_interfaces"], "frontend_networks": [STATIC]}
    expect_edge(fake_api(), network=static_on_42)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert result["msg"] == (
        f"the edge holds state the replay cannot create again: network ({STATIC_LOSES}; VLAN 42 (network_id 1 'Default', mtu 1500)). "
        f"List network in acknowledge to rebuild without it and recreate it by hand afterwards{STATIC_REMEDY}; list network 1, which "
        "VLAN 42 carries, under its tenant in qumulo_tenants with vlan_id 42 and mtu 1500, so the replay derives the VLAN"
    )


def test_a_network_name_s_quotes_and_control_characters_are_escaped_in_the_network_area_s_details(fake_api, run_module):
    """As a snapshot name's are in the local data refusal: a quote, "; " or a newline in a name cannot end the detail or
    the one-line refusal."""
    named = {**DHCP["frontend_networks"][0], "name": "co'rp; x\nnext"}
    expect_edge(fake_api(), network={"managed_interfaces": TAGGED_1["managed_interfaces"], "frontend_networks": [named]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert result["unreplayable"] == [
        {"area": "network", "detail": "network 1 'co\\'rp; x\\nnext' loses its name"},
        {"area": "network", "detail": "VLAN 42 (network_id 1 'co\\'rp; x\\nnext', mtu 1500)"},
    ]


def test_a_network_name_s_quotes_and_control_characters_are_escaped_in_the_drift_reason_and_its_hints(fake_api, run_module):
    """Issue #630: the drift entry keeps the name as it is; the one-line reason and its hints escape it as the network
    area's details do."""
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(3, "co'rp\nnext")]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1})

    assert result["drift"] == [{"area": "unbound_networks", "name": "3 (co'rp\nnext)", "declared_absent": False}]
    assert result["msg"] == (
        "the edge holds state its inventory does not declare, which a rebuild would lose: unbound_networks '3 (co\\'rp\\nnext)'. "
        f"Declare it in the inventory, or set ignore_drift to rebuild without it. {LISTED_NETWORKS_ONLY}List network 3 "
        "(co\\'rp\\nnext), which this edge holds in no tenant, under the tenant that is to hold it in qumulo_tenants, or in "
        "qumulo_network.frontend_networks with tenant set to that tenant, since the replay leaves every frontend network in a tenant"
    )


def test_a_backend_bond_network_s_name_is_escaped_in_the_network_area_s_detail(fake_api, run_module):
    edge = {"managed_interfaces": {"backend_bond_config": BACKEND_BOND}, "frontend_networks": [dhcp(1, "Default"), dhcp(5, "back'end\n")]}
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=edge)
    tenants = [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}, {"id": 5, "name": "back'end\n", "type": "DHCP"}]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "ignore_drift": True})

    assert result["unreplayable"] == [{"area": "network", "detail": "network 5 'back\\'end\\n' on the backend bond"}]


LOCAL_DATA_SUFFIX = (
    "; the drain moves only the portal's spoke roots to the hub, so copy local data off the edge first, and know that"
    " acknowledging local_data gives up both its files and its snapshots"
)


@pytest.mark.parametrize(
    ("live", "detail"),
    [
        ({"local": {"/": [child("notes.txt", directory=False)]}}, "files: the file /notes.txt"),
        ({"local": {"/": [child("projects", files=3, links=1)]}}, "files: /projects holds 4 files"),
        (
            {
                "local": {"/": [child("fresh")]},
                "listed": {"/fresh": [entry("/fresh/a"), entry("/fresh/sub", directory=True)], "/fresh/sub": [entry("/fresh/sub/b")]},
            },
            "files: /fresh holds 2 files",
        ),
        ({"snapshots": 2}, "snapshots: 2 snapshots, id 0 '0_replication' of /dst and id 1 '1_replication' of /dst"),
        (
            {
                "spoke_roots": {"100": "/edge/hub-data"},
                "local": {"/": [child("edge", files=9)], "/edge": [child("hub-data", files=9), child("scratch", files=1)]},
            },
            "files: /edge/scratch holds 1 file",
        ),
    ],
    ids=["file", "directory", "not-yet-counted", "snapshots", "beside-a-nested-spoke-root"],
)
def test_data_outside_the_spoke_roots_fails_as_local_data(fake_api, run_module, live, detail):
    expect_edge(fake_api(), **live)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/hub-data"], "ignore_drift": True})

    assert result["failed"]
    assert result["unreplayable"] == [{"area": "local_data", "detail": detail}]
    assert result["msg"] == (
        f"the edge holds state the replay cannot create again: local_data ({detail}). "
        "List local_data in acknowledge to rebuild without it and recreate it by hand afterwards" + LOCAL_DATA_SUFFIX
    )


def test_empty_directories_and_the_spoke_roots_hold_no_local_data(fake_api, run_module):
    expect_edge(fake_api(), spoke_roots={"100": "/hub-data/"}, local={"/": [child("hub-data", files=40), child("empty")]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/hub-data"]})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


def test_acknowledged_local_data_passes_and_is_returned_for_the_report(fake_api, run_module):
    expect_edge(fake_api(), local={"/": [child("projects", files=1)]}, snapshots=1)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "acknowledge": ["local_data"]})

    assert not result.get("failed"), result["msg"]
    assert result["acknowledged"] == ["local_data"]
    assert result["unreplayable"] == [
        {"area": "local_data", "detail": "files: /projects holds 1 file"},
        {"area": "local_data", "detail": "snapshots: 1 snapshot, id 0 '0_replication' of /dst"},
    ]


def test_the_local_data_refusal_names_the_first_ten_snapshots_and_counts_the_rest(fake_api, run_module):
    snapshots = [replication_snapshot(str(i), f"hourly_{i}", path="/" if i == 1 else "/projects/") for i in range(1, 13)]
    expect_edge(fake_api(), snapshots=snapshots)

    result = run_module(edge_rebuild_preflight, CONNECTION)

    named = ", ".join(["id 1 'hourly_1' of /", *(f"id {i} 'hourly_{i}' of /projects" for i in range(2, 11))])
    detail = f"snapshots: 12 snapshots, {named} and 2 more; qumulo.cluster.snapshot_info lists them all"
    assert details(result, "local_data") == [detail]
    assert f"local_data ({detail})" in result["msg"]


def test_a_snapshot_name_s_quotes_backslashes_and_control_characters_are_escaped_in_the_one_line_refusal(fake_api, run_module):
    expect_edge(fake_api(), snapshots=[replication_snapshot("4", "it's\\new\nline\té", path="/projects/")])

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert details(result, "local_data") == ["snapshots: 1 snapshot, id 4 'it\\'s\\\\new\\nline\\té' of /projects"]
    assert "\n" not in result["msg"]


def test_a_snapshot_the_status_gives_no_source_path_is_named_without_one(fake_api, run_module):
    expect_edge(fake_api(), snapshots=[replication_snapshot("4", "weekly_4", path=None)])

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert details(result, "local_data") == ["snapshots: 1 snapshot, id 4 'weekly_4'"]


def test_dhcp_and_host_networks_are_replayable(fake_api, run_module):
    host = {"id": 2, "name": "host", "addresses": {"type": "HOST", "host_addresses": {}}}
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [*DHCP["frontend_networks"], host]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


def test_a_static_network_the_inventory_declares_is_replayable(fake_api, run_module):
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [STATIC]})
    listed = {"id": 1, "name": "Default", "type": "STATIC", "netmask": "255.255.255.0", "default_gateway": "10.0.0.1", "ip_ranges": ["10.0.0.5"]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "network": {"frontend_networks": [listed]}, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


def test_acknowledged_state_passes_and_is_returned_for_the_report(fake_api, run_module):
    expect_edge(fake_api(), tokens=("t1",), s3_keys=("AK1",))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "acknowledge": ["s3_keys", "access_tokens"]})

    assert not result.get("failed"), result["msg"]
    assert result["acknowledged"] == ["access_tokens", "s3_keys"]
    assert [entry["area"] for entry in result["unreplayable"]] == ["s3_keys", "access_tokens"]


def test_acknowledging_an_area_that_holds_nothing_returns_nothing(fake_api, run_module):
    expect_edge(fake_api())

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "acknowledge": ["replication"]})

    assert not result.get("failed"), result["msg"]
    assert result["acknowledged"] == []


def test_only_unacknowledged_areas_fail(fake_api, run_module):
    expect_edge(fake_api(), tokens=("t1",), source=("r1",))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "acknowledge": ["access_tokens"]})

    assert result["failed"]
    assert result["msg"].startswith("the edge holds state the replay cannot create again: replication (source relationship r1 ")
    assert "access_tokens" not in result["msg"]
    assert result["acknowledged"] == ["access_tokens"]


def test_drift_and_unreplayable_state_are_reported_in_one_message(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "scratch"), tokens=("t1",))

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["msg"] == (
        "the edge holds state its inventory does not declare, which a rebuild would lose: smb_shares 'scratch' in tenant Default. "
        "Declare it in the inventory, or set ignore_drift to rebuild without it. "
        "the edge holds state the replay cannot create again: access_tokens (1 access token). "
        "List access_tokens in acknowledge to rebuild without it and recreate it by hand afterwards"
    )


def test_check_mode_reads_the_same_and_fails_the_same(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "scratch"))

    result = run_module(edge_rebuild_preflight, CONNECTION, check_mode=True)

    assert result["failed"]
    assert result["drift"] == [{"area": "smb_shares", "tenant": "Default", "name": "scratch", "declared_absent": False}]


# Tenants, and the shares and exports of each, judged against what the replay builds (spec 014, User Story 5, scenario 6)

ENG = tenant(2, "eng")
# An edge whose one network, 2, no tenant holds: not network 1, which the formed edge keeps in tenant 1.
SPARE_ONLY = {"managed_interfaces": None, "frontend_networks": [{"id": 2, "name": "spare", "addresses": {"type": "DHCP", "dhcp_addresses": {}}}]}
# eng lists the network the edge holds in no tenant, which the rebuilt edge would otherwise lack (issue #577).
ENG_LISTS_SPARE = {"name": "eng", "networks": [{"id": 2, "name": "spare", "type": "DHCP"}]}


def test_each_tenants_nested_and_shared_entries_pass(fake_api, run_module):
    expect_edge(
        fake_api(),
        tenants=(DEFAULT_TENANT, ENG),
        shares=("Files", "home", ("home", 2), ("builds", 2)),
        exports=("/", ("/eng/", 2)),
    )

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            # tenants: all is every tenant qumulo_tenants declares present, so Default is declared too.
            "tenants": [{"name": "Default"}, {"name": "eng", "smb_shares": [{"share_name": "Builds"}], "nfs_exports": [{"export_path": "/eng"}]}],
            "smb_shares": [{"share_name": "home", "tenants": "all"}],
        },
    )

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_share_declared_in_one_tenant_does_not_cover_its_name_in_another(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG), shares=("Files", "projects", ("projects", 2)), exports=("/", "/data", ("/data", 2)))

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "eng", "smb_shares": [{"share_name": "projects"}]}],
            "nfs_exports": [{"export_path": "/data", "tenants": ["Default"]}],
        },
    )

    assert result["failed"]
    assert result["drift"] == [
        {"area": "smb_shares", "tenant": "Default", "name": "projects", "declared_absent": False},
        {"area": "nfs_exports", "tenant": "eng", "name": "/data", "declared_absent": False},
    ]
    assert "smb_shares 'projects' in tenant Default; nfs_exports '/data' in tenant eng." in result["msg"]


def test_only_tenant_1s_files_share_and_root_export_are_the_factory_ones(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG), shares=("Files", ("Files", 2)), exports=("/", ("/", 2)))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng"}]})

    assert result["drift"] == [
        {"area": "smb_shares", "tenant": "eng", "name": "Files", "declared_absent": False},
        {"area": "nfs_exports", "tenant": "eng", "name": "/", "declared_absent": False},
    ]


def test_an_undeclared_tenant_is_drift_listed_before_its_shares(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG, tenant(3, "finance")), shares=("Files", ("ledger", 3)))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng"}]})

    assert result["drift"] == [
        {"area": "tenants", "name": "finance", "declared_absent": False},
        {"area": "smb_shares", "tenant": "finance", "name": "ledger", "declared_absent": False},
    ]


def test_tenant_1_under_another_name_is_drift_unless_an_entry_renames_default_to_it(fake_api, run_module):
    # A rebuilt edge forms tenant 1 as Default, and the replay renames it only for previous_name: Default; an entry of
    # the name alone is a second tenant.
    expect_edge(fake_api(), tenants=(tenant(1, "Corp", networks=[1]),))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Corp"}]})

    assert result["drift"] == [{"area": "tenants", "name": "Corp", "declared_absent": False}]
    assert result["msg"].endswith(
        "Tenant 1 is Corp on the edge, and a newly formed edge names it Default; add previous_name: Default to "
        "qumulo_tenants' entry for Corp, so the replay renames it"
    )


def test_tenant_1_under_no_name_the_inventory_declares_is_drift_with_the_name_the_replay_gives_it(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Corp", networks=[1]),))

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["drift"] == [{"area": "tenants", "name": "Corp", "declared_absent": False}]
    assert result["msg"].endswith(
        "Tenant 1 is Corp on the edge, but the rebuilt edge's tenant 1 will be Default: a newly formed edge names it "
        "Default, and the replay renames it only for a qumulo_tenants entry with previous_name: Default"
    )


def test_tenant_1_is_drift_when_the_replay_renames_default_to_another_tenants_name(fake_api, run_module):
    # The edge holds Corp besides tenant 1, so the inventory's rename of Default to Corp is one already done there.
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, tenant(2, "Corp")))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Corp", "previous_name": "Default"}]})

    assert result["drift"] == [{"area": "tenants", "name": "Default", "declared_absent": False}]
    assert result["msg"].endswith("Tenant 1 is Default on the edge, but the replay renames the newly formed edge's tenant 1, Default, to Corp")


def test_a_tenant_named_default_that_is_not_tenant_1_is_replayed_by_name(fake_api, run_module):
    # Tenant 1 was deleted and a tenant named Default made since; the replay keeps the new edge's tenant 1 as Default.
    expect_edge(fake_api(), tenants=(tenant(7, "Default", networks=[1]), ENG))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default"}, {"name": "eng"}]})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_tenant_1_renamed_from_default_by_its_entry_passes(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Corp", networks=[1]),), shares=("Files", "projects"))

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "Corp", "previous_name": "Default"}], "smb_shares": [{"share_name": "projects"}]},
    )

    assert not result.get("failed"), result["msg"]


def test_a_tenant_and_its_entries_declared_absent_and_still_held_are_drift(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG), shares=("Files", ("scratch", 2)), exports=("/", ("/scratch", 2)))

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "eng", "state": "absent", "smb_shares": [{"share_name": "scratch"}], "nfs_exports": [{"export_path": "/scratch"}]}],
        },
    )

    assert result["drift"] == [
        {"area": "tenants", "name": "eng", "declared_absent": True},
        {"area": "smb_shares", "tenant": "eng", "name": "scratch", "declared_absent": True},
        {"area": "nfs_exports", "tenant": "eng", "name": "/scratch", "declared_absent": True},
    ]
    assert "declares absent: tenants 'eng'; smb_shares 'scratch' in tenant eng; nfs_exports '/scratch' in tenant eng." in result["msg"]


def test_tenants_all_claims_the_name_for_removal_in_a_tenant_declared_absent(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG), shares=("Files", "home", ("home", 2)))

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "Default"}, {"name": "eng", "state": "absent"}], "smb_shares": [{"share_name": "home", "tenants": "all"}]},
    )

    assert result["drift"] == [
        {"area": "tenants", "name": "eng", "declared_absent": True},
        {"area": "smb_shares", "tenant": "eng", "name": "home", "declared_absent": True},
    ]


def test_a_flat_entry_without_tenants_is_the_only_tenants(fake_api, run_module):
    expect_edge(fake_api(), shares=("Files", "projects"), exports=("/", "/projects"))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "smb_shares": [{"share_name": "projects"}], "nfs_exports": [{"export_path": "/projects"}]})

    assert not result.get("failed"), result["msg"]


def test_a_flat_entry_without_tenants_is_refused_when_the_inventory_adds_a_second_tenant(fake_api, run_module):
    # The edge holds one tenant, but the replay creates eng too, and then refuses the entry after the destroy.
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng"}], "smb_shares": [{"share_name": "projects"}]})

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_smb_shares[0] (projects) names no tenant, but "
        "this run has more than one tenant (Default and eng). Name them with tenants, such as tenants: all."
    )


def test_a_flat_entry_naming_a_tenant_only_the_old_edge_holds_is_refused(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "smb_shares": [{"share_name": "projects", "tenants": ["eng"]}]})

    assert result["failed"]
    assert result["msg"].startswith("the replay onto the rebuilt edge would refuse the inventory: qumulo_smb_shares[0] (projects) names tenant eng")


def test_a_flat_entry_s_tenant_id_is_refused_before_the_destroy_as_the_replay_refuses_it(fake_api, run_module):
    """Release 0.3.0 removed tenant_id. The rebuilt edge numbers its tenants again, so the replay names tenant 1 for id 1
    and no tenant for another id."""
    fake = fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default"}, {"name": "eng"}],
            "smb_shares": [{"share_name": "projects", "tenant_id": 1}, {"share_name": "builds", "tenant_id": 2}],
        },
    )

    assert result["failed"]
    assert result["msg"].startswith("the replay onto the rebuilt edge would refuse the inventory: ")
    assert (
        "qumulo_smb_shares[0] (projects) sets tenant_id 1, which release 0.3.0 of qumulo.cluster removed. Write tenants: [Default] in its place."
        in result["msg"]
    )
    assert (
        "qumulo_smb_shares[1] (builds) sets tenant_id 2, which release 0.3.0 of qumulo.cluster removed, and no tenant on the cluster has that id. "
        "Name the entry's tenants with tenants." in result["msg"]
    )
    assert fake.log == []


def test_qumulo_factory_defaults_claims_tenant_1s_files_share_as_the_baseline_does(fake_api, run_module):
    # The factory share's removal is a claim, so an entry declaring Files in tenant 1 claims the pair a second time.
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "smb_shares": [{"share_name": "Files", "tenants": ["Default"]}], "factory_defaults": {"smb_files_share": "absent"}},
    )

    assert result["failed"]
    assert result["msg"].startswith("the replay onto the rebuilt edge would refuse the inventory: Default's SMB share Files comes from both ")


def test_a_tenant_entry_without_a_name_is_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"previous_name": "eng"}]})

    assert result["failed"]
    assert result["msg"] == "qumulo_tenants[0] gives no name"


def test_a_tenant_entry_with_a_state_other_than_present_or_absent_is_refused(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng", "state": "Absent"}]})

    assert result["failed"]
    assert result["msg"] == "qumulo_tenants[0] (eng) sets state to 'Absent'; give present or absent"


def test_two_tenant_entries_of_one_name_are_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng"}, {"name": "eng"}]})

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_tenants[0] and qumulo_tenants[1] both declare "
        "tenant eng; declare each tenant once."
    )


def test_one_mistake_gives_one_refusal_as_the_baseline_stops_after_the_stage_that_refuses(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng"}], "smb_shares": [{"share_name": "projects", "tenant": "eng"}]})

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_smb_shares[0] (projects) sets tenant, which a "
        "qumulo_smb_shares entry does not take; write tenants: [eng]."
    )


def test_a_rename_still_to_be_done_reads_the_tenant_by_its_new_name(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, tenant(2, "engineering")), shares=("Files", ("projects", 2)))

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "eng", "previous_name": "engineering", "smb_shares": [{"share_name": "projects"}]}]},
    )

    assert not result.get("failed"), result["msg"]


def test_a_rename_already_done_leaves_the_tenant_its_name(fake_api, run_module):
    # Capture keeps writing previous_name after the rename, and a tenant of the old name made since is another tenant.
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG, tenant(3, "engineering")))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "eng", "previous_name": "engineering"}]})

    assert result["drift"] == [{"area": "tenants", "name": "engineering", "declared_absent": False}]


# Each tenant's networks, which the replay binds as the inventory declares them (spec 014, User Story 5, scenario 6)


def dhcp(network_id, name):
    return {"id": network_id, "name": name, "addresses": {"type": "DHCP", "dhcp_addresses": {}}}


TWO_NETWORKS = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(2, "eng-net")]}
BOUND = (tenant(1, "Default", networks=[1]), tenant(2, "eng", networks=[2]))


def test_a_network_another_tenant_holds_is_drift_when_the_inventory_declares_no_networks(fake_api, run_module):
    # The replay keeps the newly formed edge's networks, which are all tenant 1's.
    expect_edge(fake_api(), tenants=BOUND, network=TWO_NETWORKS)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default"}, {"name": "eng"}], "network_declared": True})

    assert result["drift"] == [{"area": "tenant_networks", "tenant": "eng", "name": "2 (eng-net)", "declared_absent": False}]
    assert "tenant_networks '2 (eng-net)' in tenant eng." in result["msg"]


def test_each_tenants_networks_declared_under_it_pass(fake_api, run_module):
    expect_edge(fake_api(), tenants=BOUND, network=TWO_NETWORKS)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [
                {"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]},
                {"name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]},
            ],
            "network_declared": True,
        },
    )

    assert not result.get("failed"), result["msg"]


def test_a_network_qumulo_network_gives_another_tenant_is_drift_for_the_tenant_that_holds_it(fake_api, run_module):
    expect_edge(fake_api(), tenants=BOUND, network=TWO_NETWORKS)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default"}, {"name": "eng"}],
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP", "tenant": "eng"}]},
            "network_declared": True,
        },
    )

    assert result["drift"] == [
        {"area": "tenant_networks", "tenant": "Default", "name": "1 (Default)", "declared_absent": False},
        {"area": "tenant_networks", "tenant": "eng", "name": "2 (eng-net)", "declared_absent": False},
    ]


def test_a_network_without_a_tenant_is_the_only_tenants(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]),))

    result = run_module(
        edge_rebuild_preflight, {**CONNECTION, "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP"}]}, "network_declared": True}
    )

    assert not result.get("failed"), result["msg"]


def test_a_tenant_that_is_drift_is_reported_without_its_networks(fake_api, run_module):
    expect_edge(fake_api(), tenants=BOUND, network=TWO_NETWORKS)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "network_declared": True})

    assert result["drift"] == [{"area": "tenants", "name": "eng", "declared_absent": False}]


def test_a_network_naming_a_tenant_the_replay_lacks_is_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(
        edge_rebuild_preflight, {**CONNECTION, "network": {"frontend_networks": [{"id": 2, "name": "eng-net", "type": "DHCP", "tenant": "eng"}]}}
    )

    assert result["failed"]
    assert result["msg"].startswith(
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_network.frontend_networks[0] (network 2) names tenant eng"
    )


def test_a_network_without_a_tenant_stays_tenant_1s_on_a_replay_of_two_tenants(fake_api, run_module):
    # Step 3 sends network 1, which the newly formed edge holds, with no tenant, so it keeps the tenant the formed edge
    # gives it, tenant 1.
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]), tenant(2, "eng", networks=[2])), network=TWO_NETWORKS)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default"}, {"name": "eng"}],
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP"}, {"id": 2, "name": "eng-net", "type": "DHCP", "tenant": "eng"}]},
            "network_declared": True,
        },
    )

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


NEW_WITHOUT_A_TENANT = (
    "the replay onto the rebuilt edge would refuse the inventory: qumulo_network.frontend_networks[0] (network 2) is a new "
    "network with no tenant, but this run has more than one tenant (Default and eng), so the cluster would hold it in no "
    "tenant and it would serve no client. Name its tenant with tenant, or list it under its tenant in qumulo_tenants."
)


@pytest.mark.parametrize("ignore_drift", [False, True], ids=["", "ignoring drift"])
def test_a_captured_network_no_tenant_holds_on_a_replay_of_two_tenants_is_refused_as_step_2_refuses_it(fake_api, run_module, ignore_drift):
    """Issue #305: the newly formed edge lacks network 2, so the replay's step 2 would refuse it after the destroy."""
    fake_api().expect("GET", "/v3/network", response=TWO_WITH_SPARE, etag='"n1"')

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **captured_inventory(TWO_WITH_SPARE_CAPTURE), "ignore_drift": ignore_drift})

    assert result["failed"]
    assert result["msg"] == NEW_WITHOUT_A_TENANT
    assert "drift" not in result


def test_a_network_without_a_tenant_on_the_inventory_s_backend_bond_passes_on_a_replay_of_two_tenants(fake_api, run_module):
    """Step 2 refuses only a frontend network: the backend bond takes no tenant."""
    backend = {"interface_name": "bond1", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [2]}
    edge = {**TWO_WITH_SPARE, "managed_interfaces": {**TWO_WITH_SPARE["managed_interfaces"], "backend_bond_config": backend}}
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]), ENG), shares=(), exports=(), network=edge)
    inventory = captured_inventory(TWO_WITH_SPARE_CAPTURE)
    interfaces = {**inventory["network"]["managed_interfaces"], "backend_bond_config": backend}
    inventory["network"] = {**inventory["network"], "managed_interfaces": interfaces}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory})

    assert not result.get("failed"), result["msg"]


def test_a_network_without_a_tenant_on_the_backend_bond_is_refused_when_the_run_does_not_own_interfaces(fake_api, run_module):
    """Without interfaces in owned_parts, step 2 keeps the formed edge's interfaces, so the inventory's backend bond does not count."""
    fake_api().expect("GET", "/v3/network", response=TWO_WITH_SPARE, etag='"n1"')
    inventory = captured_inventory(TWO_WITH_SPARE_CAPTURE)
    backend = {"interface_name": "bond1", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [2]}
    inventory["network"] = {**inventory["network"], "managed_interfaces": {"backend_bond_config": backend}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory, "owned_parts": ["networks", "floating_ips"]})

    assert result["failed"]
    assert result["msg"] == NEW_WITHOUT_A_TENANT


def test_a_flat_network_s_tenant_id_is_refused_before_the_edge_is_read(fake_api, run_module):
    """Release 0.3.0 removed tenant_id; an id the formed edge lacks names no tenant."""
    fake = fake_api()
    inventory = captured_inventory(TWO_WITH_SPARE_CAPTURE)
    inventory["network"] = {**inventory["network"], "frontend_networks": [{**inventory["network"]["frontend_networks"][0], "tenant_id": 7}]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory})

    assert result["failed"]
    assert result["msg"].startswith(
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_network.frontend_networks[0] (network 2) sets tenant_id 7, which "
        "release 0.3.0 of qumulo.cluster removed, and no tenant on the cluster has that id. Name the network's tenant with tenant. Or leave "
        "tenant out to keep the tenant the cluster reports."
    )
    assert [e.path for e in fake.log if e.path == "/v3/network"] == []


def test_network_1_listed_with_no_tenant_is_drift_for_the_tenant_that_holds_it_on_a_replay_of_two_tenants(fake_api, run_module):
    """The formed edge holds network 1, so the replay leaves it in tenant 1 and does not refuse it; eng loses it."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default"), tenant(2, "eng", networks=[1])))

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default"}, {"name": "eng"}],
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP"}]},
            "network_declared": True,
        },
    )

    assert result["failed"]
    assert result["drift"] == [{"area": "tenant_networks", "tenant": "eng", "name": "1 (Default)", "declared_absent": False}]


UNBOUND_GAINED = (
    "the rebuilt edge would put network 1 (Default), which this edge holds in no tenant, in tenant Default: the inventory "
    "lists it with no tenant, and the replay leaves such a network in tenant 1, Default. Name its tenant with tenant, or "
    "list it under its tenant in qumulo_tenants; or set ignore_drift to rebuild with it there"
)


@pytest.mark.parametrize("ignore_drift", [False, True], ids=["", "ignoring drift"])
def test_network_1_that_no_tenant_holds_listed_with_no_tenant_is_drift_for_the_tenant_1_it_lands_in(fake_api, run_module, ignore_drift):
    """Issue #327: the newly formed edge holds network 1, so step 3 leaves it in tenant 1, where the old edge held it in none."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default"), ENG))

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default"}, {"name": "eng"}],
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP"}]},
            "network_declared": True,
            "ignore_drift": ignore_drift,
        },
    )

    assert result["drift"] == [{"area": "tenant_networks", "tenant": "Default", "name": "1 (Default)", "declared_absent": False, "added": True}]
    assert result.get("failed", False) is not ignore_drift
    if not ignore_drift:
        assert result["msg"] == UNBOUND_GAINED


# Issue #354: once any network is listed, the replay's step 3 writes only the listed networks, so the rebuilt edge lacks a
# network the old edge holds in no tenant that the inventory leaves out.
DEFAULT_LISTS_1 = [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]}]
UNBOUND_SPARE = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(2, "spare")]}
LISTED_NETWORKS_ONLY = (
    "Once the inventory declares networks, even as an empty list under a present tenant or in "
    "qumulo_network.frontend_networks, the replay keeps only the networks it lists. "
)
SPARE_UNLISTED = (
    "the edge holds state its inventory does not declare, which a rebuild would lose: unbound_networks '2 (spare)'. Declare it in "
    f"the inventory, or set ignore_drift to rebuild without it. {LISTED_NETWORKS_ONLY}List network 2 (spare), which this "
    "edge holds in no tenant, under the tenant that is to hold it in qumulo_tenants, or in qumulo_network.frontend_networks "
    "with tenant set to that tenant, since the replay leaves every frontend network in a tenant"
)


@pytest.mark.parametrize("ignore_drift", [False, True], ids=["", "ignoring drift"])
def test_a_network_no_tenant_holds_that_the_inventory_leaves_out_is_drift_once_any_network_is_listed(fake_api, run_module, ignore_drift):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT,), network=UNBOUND_SPARE)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network_declared": True, "ignore_drift": ignore_drift})

    assert result["drift"] == [{"area": "unbound_networks", "name": "2 (spare)", "declared_absent": False}]
    assert result.get("failed", False) is not ignore_drift
    if not ignore_drift:
        assert result["msg"] == SPARE_UNLISTED


@pytest.mark.parametrize(
    "listing",
    [{"tenants": [{"name": "Default", "networks": []}]}, {"network": {"frontend_networks": []}}],
    ids=["under a tenant", "in qumulo_network"],
)
def test_an_empty_list_of_networks_is_a_listing_that_leaves_out_every_network_no_tenant_holds(fake_api, run_module, listing):
    """Step 3 sends a document of no network, so the rebuilt edge loses both, the formed network 1 among them."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default"),), network=UNBOUND_SPARE)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **listing, "network_declared": True})

    assert result["drift"] == [
        {"area": "unbound_networks", "name": "1 (Default)", "declared_absent": False},
        {"area": "unbound_networks", "name": "2 (spare)", "declared_absent": False},
    ]
    assert result["msg"] == (
        "the edge holds state its inventory does not declare, which a rebuild would lose: unbound_networks '1 (Default)', "
        f"'2 (spare)'. Declare it in the inventory, or set ignore_drift to rebuild without it. {LISTED_NETWORKS_ONLY}List "
        "network 1 (Default) and network 2 (spare), which this edge holds in no tenant, under the tenant that is to hold each "
        "in qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant, since the replay leaves "
        "every frontend network in a tenant"
    )


def test_a_backend_bond_network_the_inventory_leaves_out_is_drift_with_its_own_remedy(fake_api, run_module):
    backend = {**STATIC, "id": 5, "name": "backend"}
    bond = {"interface_name": "bond1", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [5]}
    edge = {"managed_interfaces": {"backend_bond_config": bond, "frontend_vlans": []}, "frontend_networks": [*UNBOUND_SPARE["frontend_networks"], backend]}
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT,), network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network_declared": True})

    assert result["drift"] == [
        {"area": "unbound_networks", "name": "2 (spare)", "declared_absent": False},
        {"area": "unbound_networks", "name": "5 (backend)", "declared_absent": False},
    ]
    assert result["msg"].startswith(
        "the edge holds state its inventory does not declare, which a rebuild would lose: unbound_networks '2 (spare)', '5 (backend)'. "
    )
    assert result["msg"].endswith(
        f"{LISTED_NETWORKS_ONLY}List network 2 (spare), which this edge holds in no tenant, under the tenant that is to hold it "
        "in qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant, since the replay leaves "
        "every frontend network in a tenant. List network 5 (backend), on this edge's backend bond, in qumulo_network.frontend_networks with "
        "no tenant, and the bond in qumulo_network.managed_interfaces"
    )


# A cluster of one tenant puts a backend-bond network in its only tenant, though the network takes no tenant.
BACKEND_BOND = {"interface_name": "bond1", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [5]}
ONE_TENANT_BACKEND = {
    "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": []},
    "frontend_networks": [dhcp(1, "Default"), dhcp(5, "backend")],
}


def test_a_backend_bond_network_listed_under_a_tenant_is_refused_before_any_read_as_step_2_refuses_it(fake_api, run_module):
    """Step 2 takes the backend bond from the inventory's owned interfaces and refuses a network on it under a tenant."""
    fake_api()
    tenants = [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}, {"id": 5, "name": "backend", "type": "DHCP"}]}]

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": tenants, "network": {"managed_interfaces": {"backend_bond_config": BACKEND_BOND}}, "network_declared": True},
    )

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: network 5 of tenant Default is on the backend bond, and a "
        "backend network takes no tenant: with two tenants a tenant network without a frontend interface aborts every node "
        "(G-TENANT-BACKEND). List it in qumulo_network.frontend_networks instead."
    )
    assert "drift" not in result


@pytest.mark.parametrize(
    ("eng", "flat", "refusal"),
    [
        ([{"id": 5, "name": "backend", "type": "DHCP"}], [], "network 5 of tenant eng is on the backend bond"),
        ([], [{"id": 5, "name": "backend", "type": "DHCP", "tenant": "eng"}], "Leave tenant out."),
    ],
    ids=["under a tenant", "flat with tenant"],
)
def test_a_backend_bond_network_given_a_tenant_on_a_replay_of_two_tenants_is_refused_before_any_read(fake_api, run_module, eng, flat, refusal):
    fake_api()
    tenants = [*DEFAULT_LISTS_1, {"name": "eng", "networks": eng}]
    network = {"frontend_networks": flat, "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True})

    assert result["failed"]
    assert result["msg"].startswith("the replay onto the rebuilt edge would refuse the inventory: ")
    assert refusal in result["msg"]
    assert "(G-TENANT-BACKEND)" in result["msg"]


def test_a_backend_bond_network_the_only_tenant_holds_is_reported_as_held_in_no_tenant_with_the_bond_remedy(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network_declared": True})

    assert result["drift"] == [{"area": "unbound_networks", "name": "5 (backend)", "declared_absent": False}]
    assert result["msg"].endswith(
        f"{LISTED_NETWORKS_ONLY}List network 5 (backend), on this edge's backend bond, in qumulo_network.frontend_networks with "
        "no tenant, and the bond in qumulo_network.managed_interfaces"
    )


def test_a_backend_bond_network_the_only_tenant_holds_listed_with_no_tenant_beside_the_bond_passes(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)
    network = {"frontend_networks": [{"id": 5, "name": "backend", "type": "DHCP"}], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_backend_bond_network_listed_with_no_tenant_beside_the_bond_passes_with_tenant_1_declared_absent(fake_api, run_module):
    """An edge whose one tenant is not tenant 1 rebuilds with Default absent; step 2 gives a backend network no tenant, so
    Default's absence holds none of it. The replay creates eng, which tenant creates with REST off unless its entry
    turns it on, and deleting Default would then leave it the only tenant with REST off."""
    edge = {"managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": []}, "frontend_networks": [dhcp(2, "eng-net"), dhcp(5, "backend")]}
    expect_edge(fake_api(), tenants=(tenant(2, "eng", networks=[2, 5]),), shares=(), exports=(), network=edge)
    tenants = [{"name": "Default", "state": "absent"}, {"name": "eng", "rest_api_enabled": True, "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]}]
    network = {"frontend_networks": [{"id": 5, "name": "backend", "type": "DHCP"}], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": tenants,
            "network": network,
            "network_declared": True,
            "factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"},
        },
    )

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_frontend_network_the_inventory_moves_to_the_backend_bond_of_a_one_tenant_edge_is_not_drift(fake_api, run_module):
    """A cluster of one tenant shows a backend-bond network in its only tenant, so the tenant loses nothing."""
    edge = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(5, "backend")]}
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=edge)
    network = {"frontend_networks": [{"id": 5, "name": "backend", "type": "DHCP"}], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_frontend_network_the_inventory_moves_to_the_backend_bond_of_a_two_tenant_edge_is_drift_with_its_own_remedy(fake_api, run_module):
    """On more than one tenant a backend-bond network takes no tenant, so the tenant that holds it loses it, and listing
    it under that tenant is refused while the bond keeps it (G-TENANT-BACKEND)."""
    edge = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(2, "eng-net"), dhcp(5, "backend")]}
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]), tenant(2, "eng", networks=[2, 5])), network=edge)
    tenants = [*DEFAULT_LISTS_1, {"name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]}]
    network = {"frontend_networks": [{"id": 5, "name": "backend", "type": "DHCP"}], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True})

    assert result["drift"] == [{"area": "tenant_networks", "tenant": "eng", "name": "5 (backend)", "declared_absent": False}]
    assert result["msg"] == (
        "the edge holds state its inventory does not declare, which a rebuild would lose: tenant_networks '5 (backend)' in "
        "tenant eng. Declare it in the inventory, or set ignore_drift to rebuild without it. Network 5 (backend) is on the "
        "backend bond of qumulo_network.managed_interfaces, where it takes no tenant: take it off backend_bond_config to "
        "keep it in tenant eng, or set ignore_drift to rebuild with it on the bond"
    )


STATIC_3 = {**STATIC, "id": 3, "name": "spare"}
LISTED_STATIC_3 = {"id": 3, "name": "spare", "type": "STATIC", "netmask": "255.255.255.0", "default_gateway": "10.0.0.1", "ip_ranges": ["10.0.0.5"]}


@pytest.mark.parametrize("held", [[1], [1, 3]], ids=["held in no tenant", "held by Default"])
def test_a_static_network_the_inventory_lists_under_a_tenant_is_one_the_replay_creates_again(fake_api, run_module, held):
    """With qumulo_network undeclared, step 3 still writes the networks the tenants list, STATIC ones among them."""
    expect_edge(
        fake_api(), tenants=(tenant(1, "Default", networks=held),), network={"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), STATIC_3]}
    )
    tenants = [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], LISTED_STATIC_3]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


def test_a_static_network_the_inventory_leaves_out_is_drift_only(fake_api, run_module):
    """Issue #630, item 6: the network is lost whole, which its drift reports, however the inventory lists networks."""
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), STATIC_3]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1})

    assert result["drift"] == [{"area": "unbound_networks", "name": "3 (spare)", "declared_absent": False}]
    assert result["unreplayable"] == []
    assert result["msg"].endswith(
        f"{LISTED_NETWORKS_ONLY}List network 3 (spare), which this edge holds in no tenant, under the tenant that is to hold it in "
        "qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant, since the replay leaves every "
        "frontend network in a tenant"
    )


@pytest.mark.parametrize(
    ("vlan", "owned", "unreplayable"),
    [
        ({"vlan_id": 42, "mtu": 1500}, {}, []),
        ({}, {}, [{"area": "network", "detail": VLAN_42_DETAIL}]),
        ({"vlan_id": 42}, {"owned_parts": ["networks", "floating_ips"]}, [{"area": "network", "detail": VLAN_42_DETAIL}]),
    ],
    ids=["with its vlan_id", "untagged", "interfaces not owned"],
)
def test_a_vlan_whose_network_the_inventory_lists_under_a_tenant_with_its_vlan_id_is_one_the_replay_creates_again(
    fake_api, run_module, vlan, owned, unreplayable
):
    """Step 3 derives a frontend VLAN from the tenant networks listed with its vlan_id, when the run owns interfaces;
    listed untagged, or without interfaces owned, the VLAN is lost."""
    edge = {
        "managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3, "mtu": 1500}]},
        "frontend_networks": [dhcp(1, "Default"), dhcp(3, "tagged")],
    }
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3]),), network=edge)
    tenants = [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], {"id": 3, "name": "tagged", "type": "DHCP", **vlan}]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, **owned})

    assert result["unreplayable"] == unreplayable


# Issue #630: step 3 derives a VLAN's mtu from its listings alone, since the newly formed edge has no VLAN to keep it from.
VLAN_42_MTU_9000 = {
    "managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3, "mtu": 9000}]},
    "frontend_networks": [dhcp(1, "Default"), dhcp(3, "tagged")],
}
LISTED_3_ON_42 = {"id": 3, "name": "tagged", "type": "DHCP", "vlan_id": 42}


def test_a_vlan_step_3_derives_from_listings_that_give_no_mtu_loses_this_edge_s_mtu(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3]),), network=VLAN_42_MTU_9000)
    tenants = [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], LISTED_3_ON_42]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants})

    assert result["unreplayable"] == [{"area": "network", "detail": "VLAN 42 loses mtu 9000"}]
    assert result["msg"] == (
        "the edge holds state the replay cannot create again: network (VLAN 42 loses mtu 9000). List network in acknowledge to "
        "rebuild without it and recreate it by hand afterwards; for network, give network 3 (tagged) mtu 9000 in the "
        "inventory's listing"
    )


@pytest.mark.parametrize(
    ("listed", "network"),
    [
        pytest.param({**LISTED_3_ON_42, "mtu": 9000}, None, id="the remedy followed"),
        pytest.param({**LISTED_3_ON_42, "mtu": 1500}, None, id="another mtu listed"),
        pytest.param(
            {"id": 3, "name": "tagged", "type": "DHCP"},
            {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3}]}},
            id="the vlan declared without an mtu, its network listed flat",
        ),
    ],
)
def test_a_vlan_whose_mtu_the_inventory_gives_or_declares_loses_none(fake_api, run_module, listed, network):
    """A listing's mtu is the inventory's to set, and a VLAN that step 3 does not derive, as one declared for a network
    listed flat, keeps what its entry declares."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3]),), network=VLAN_42_MTU_9000)
    tenants = [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], *([listed] if network is None else [])]}]
    if network is not None:
        network = {**network, "frontend_networks": [listed]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": network is not None})

    assert result["unreplayable"] == []


# One tenant holding networks 1, 3 and 5: 3 on VLAN 42, 5 on the backend bond.
VLAN_42 = {"vlan_id": 42, "network_id": 3, "mtu": 1500}
VLAN_AND_BOND = {
    "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": [VLAN_42]},
    "frontend_networks": [dhcp(1, "Default"), dhcp(3, "tagged"), dhcp(5, "backend")],
}
LISTS_1_AND_3 = [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], {"id": 3, "name": "tagged", "type": "DHCP"}]}]
LISTS_1_AND_3_ON_42 = [
    {"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], {"id": 3, "name": "tagged", "type": "DHCP", "vlan_id": 42, "mtu": 1500}]}
]
FLAT_5 = {"id": 5, "name": "backend", "type": "DHCP"}
FLAT_3 = {"id": 3, "name": "tagged", "type": "DHCP"}
FLAT_4 = {"id": 4, "name": "tagged6", "type": "STATIC", "netmask": "2001:db8:42::/64", "ip_ranges": ["2001:db8:42::11-14"]}
VLAN_42_ON_1 = {**VLAN_42, "network_id": 1}


@pytest.mark.parametrize(
    ("tenants", "network", "owned_parts", "unreplayable"),
    [
        (
            LISTS_1_AND_3,
            {"frontend_networks": [FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}},
            None,
            [{"area": "network", "detail": VLAN_42_DETAIL}],
        ),
        (
            LISTS_1_AND_3,
            {"frontend_networks": [FLAT_5]},
            None,
            [{"area": "network", "detail": "network 5 'backend' on the backend bond"}, {"area": "network", "detail": VLAN_42_DETAIL}],
        ),
        (
            DEFAULT_LISTS_1,
            {"frontend_networks": [FLAT_3, FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}},
            None,
            [{"area": "network", "detail": VLAN_42_DETAIL}],
        ),
        (
            DEFAULT_LISTS_1,
            {"frontend_networks": [FLAT_3, FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": [VLAN_42]}},
            None,
            [],
        ),
        (
            DEFAULT_LISTS_1,
            {
                "frontend_networks": [FLAT_3, FLAT_4, FLAT_5],
                "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": [{**VLAN_42, "secondary_network_id": 4}]},
            },
            None,
            [],
        ),
        (
            DEFAULT_LISTS_1,
            {"frontend_networks": [FLAT_3, FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": [VLAN_42_ON_1]}},
            None,
            [{"area": "network", "detail": VLAN_42_DETAIL}],
        ),
        (LISTS_1_AND_3_ON_42, {"frontend_networks": [FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": []}}, None, []),
        (
            DEFAULT_LISTS_1,
            {"frontend_networks": [FLAT_3, FLAT_5], "managed_interfaces": {"frontend_vlans": [VLAN_42]}},
            ["networks", "floating_ips"],
            [{"area": "network", "detail": "network 5 'backend' on the backend bond"}, {"area": "network", "detail": VLAN_42_DETAIL}],
        ),
    ],
    ids=[
        "bond hint followed",
        "the bond left out",
        "the vlan's network flat",
        "the vlan declared",
        "the vlan declared with a network beside its own",
        "the vlan declared on another network",
        "the vlan declared on another network, its entry removed and its network listed with its vlan_id",
        "interfaces not owned",
    ],
)
def test_a_vlan_the_replay_does_not_create_again_is_unreplayable_with_qumulo_network_declared(
    fake_api, run_module, tenants, network, owned_parts, unreplayable
):
    """With frontend_vlans undeclared, step 3 keeps only the VLANs the newly formed edge holds, none, and those it derives
    from tenant networks listed with a vlan_id; a declared frontend_vlans entry counts when it carries each network the
    old VLAN carries, and only with interfaces owned."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3, 5]),), network=VLAN_AND_BOND)
    owned = {} if owned_parts is None else {"owned_parts": owned_parts}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True, "ignore_drift": True, **owned})

    assert result["unreplayable"] == unreplayable
    assert result.get("failed", False) is bool(unreplayable)


def test_the_remedy_for_a_vlan_declared_on_other_networks_names_its_frontend_vlans_entry(fake_api, run_module):
    """Step 3 keeps a declared frontend_vlans entry as given and refuses a tenant network whose vlan_id it also declares,
    so listing the VLAN's network with the vlan_id alone would be refused after the destroy."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3, 5]),), network=VLAN_AND_BOND)
    network = {"frontend_networks": [FLAT_3, FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND, "frontend_vlans": [VLAN_42_ON_1]}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True, "ignore_drift": True})

    assert result["msg"] == (
        f"the edge holds state the replay cannot create again: network ({VLAN_42_DETAIL}). List network in acknowledge to rebuild "
        "without it and recreate it by hand afterwards; for network, make the entry for VLAN 42 in "
        "qumulo_network.managed_interfaces.frontend_vlans carry network 3, or remove that entry and list network 3 under its "
        "tenant in qumulo_tenants with vlan_id 42 and mtu 1500, so the replay derives the VLAN"
    )


CANNOT_TELL = "the preflight refuses the inventory's interfaces, since it cannot tell how the rebuilt edge applies them: "


@pytest.mark.parametrize(
    ("interfaces", "refusal"),
    [
        pytest.param(
            {"backend_bond_config": BACKEND_BOND, "frontend_vlans": [VLAN_42, {**VLAN_42, "mtu": 9000}]},
            "qumulo_network.managed_interfaces.frontend_vlans declares VLAN 42 twice. The cluster's network validation does "
            "not reliably refuse that, and the replay would write it at step 3, after the destroy. Declare each VLAN once.",
            id="a vlan declared twice",
        ),
        pytest.param(
            {"backend_bond_config": {**BACKEND_BOND, "networks": [3, 5]}, "frontend_vlans": [VLAN_42]},
            "VLAN 42 of qumulo_network.managed_interfaces.frontend_vlans carries network 3, which backend_bond_config carries "
            "too. The cluster's network validation does not refuse that, and the replay would write it at step 3, after the "
            "destroy. Take network 3 off one of them.",
            id="a vlan's network on the backend bond",
        ),
    ],
)
def test_a_declared_vlan_the_preflight_cannot_judge_is_refused_before_any_read(fake_api, run_module, interfaces, refusal):
    """Issue #590: the cluster's validation does not reliably refuse such a VLAN, so the replay would write it; the
    preflight cannot tell how the edge applies it, and refuses rather than guesses."""
    fake_api()
    network = {"frontend_networks": [FLAT_3, FLAT_5], "managed_interfaces": interfaces}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert result["failed"]
    assert result["msg"] == CANNOT_TELL + refusal


@pytest.mark.parametrize("vlan", [{"network_id": 3}, {"vlan_id": "42", "network_id": 3}], ids=["no vlan_id", "a vlan_id that is no integer"])
def test_a_declared_vlan_without_an_integer_vlan_id_is_refused_before_any_read(fake_api, run_module, vlan):
    fake_api()
    network = {"frontend_networks": [FLAT_3], "managed_interfaces": {"frontend_vlans": [VLAN_42, vlan]}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert result["failed"]
    assert result["msg"] == "qumulo_network.managed_interfaces.frontend_vlans[1] gives no vlan_id"


def test_a_vlan_lost_on_a_run_that_does_not_own_interfaces_has_no_remedy_but_the_acknowledge(fake_api, run_module):
    """Without interfaces owned step 3 derives no VLAN, so the remedy does not ask again for the listing with the vlan_id
    that the inventory already gives."""
    edge = {
        "managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3, "mtu": 1500}]},
        "frontend_networks": [dhcp(1, "Default"), dhcp(3, "tagged")],
    }
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3]),), network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": LISTS_1_AND_3_ON_42, "owned_parts": ["networks", "floating_ips"]})

    assert result["msg"] == (
        f"the edge holds state the replay cannot create again: network ({VLAN_42_DETAIL}). List network in acknowledge to rebuild "
        "without it and recreate it by hand afterwards"
    )


# Issue #590: the rebuilt edge puts a network on its backend bond only as the inventory's owned interfaces declare it.
FLAT_5_ONLY = {"frontend_networks": [FLAT_5]}
ON_THE_BOND = (
    "the edge holds state the replay cannot create again: network (network 5 'backend' on the backend bond). List network "
    "in acknowledge to rebuild without it and recreate it by hand afterwards"
)


@pytest.mark.parametrize(
    ("network", "owned", "msg"),
    [
        pytest.param(
            FLAT_5_ONLY,
            {},
            f"{ON_THE_BOND}; for network, list network 5 (backend), on this edge's backend bond, in qumulo_network.frontend_networks "
            "with no tenant, and the bond in qumulo_network.managed_interfaces",
            id="the bond undeclared",
        ),
        pytest.param(
            FLAT_5_ONLY,
            {"owned_parts": ["networks", "floating_ips"]},
            ON_THE_BOND,
            id="interfaces not owned",
        ),
    ],
)
def test_a_network_the_replay_keeps_off_the_old_edge_s_backend_bond_is_unreplayable(fake_api, run_module, network, owned, msg):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True, **owned})

    assert result["drift"] == []
    assert result["unreplayable"] == [{"area": "network", "detail": "network 5 'backend' on the backend bond"}]
    assert result["msg"] == msg


def test_a_network_the_replay_keeps_on_the_old_edge_s_backend_bond_is_replayable(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)
    network = {**FLAT_5_ONLY, "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


def test_a_network_the_inventory_leaves_out_on_the_old_edge_s_backend_bond_is_drift_alone(fake_api, run_module):
    """The network is lost whole, which the drift reports; its place on the bond is not reported apart."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network_declared": True})

    assert result["drift"] == [{"area": "unbound_networks", "name": "5 (backend)", "declared_absent": False}]
    assert result["unreplayable"] == []


def test_a_network_the_inventory_lists_under_another_id_is_drift_for_the_id_the_old_edge_gives_it(fake_api, run_module):
    """The rebuilt edge's ids are the inventory's, so network 3 is a new network and network 2 is lost."""
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT,), network=UNBOUND_SPARE)
    network = {"frontend_networks": [{"id": 3, "name": "spare", "type": "DHCP", "tenant": "Default"}]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert result["drift"] == [{"area": "unbound_networks", "name": "2 (spare)", "declared_absent": False}]


def test_a_network_no_tenant_holds_listed_with_the_tenant_that_is_to_hold_it_passes(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT,), network=UNBOUND_SPARE)
    network = {"frontend_networks": [{"id": 2, "name": "spare", "type": "DHCP", "tenant": "Default"}]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_network_of_a_tenant_that_is_drift_is_not_reported_apart_once_networks_are_listed(fake_api, run_module):
    expect_edge(fake_api(), tenants=BOUND, network=TWO_NETWORKS)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network_declared": True})

    assert result["drift"] == [{"area": "tenants", "name": "eng", "declared_absent": False}]


def test_the_inventory_capture_writes_of_one_tenant_beside_a_network_no_tenant_holds_is_drift_for_tenant_1(fake_api, run_module):
    """Issue #354: capture writes the network flat with no tenant, and notes that a rebuild puts it in tenant 1."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]),), shares=(), exports=(), network=ONE_WITH_SPARE)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **captured_inventory(ONE_WITH_SPARE_CAPTURE)})

    assert result["failed"]
    assert result["drift"] == [{"area": "tenant_networks", "tenant": "Default", "name": "2 (spare)", "declared_absent": False, "added": True}]


# Issue #577: with no network listed, step 3 sends no network document, so the rebuilt edge keeps only the networks it
# forms with: network 1 on managed networking, none on host-managed networking.
def host(network_id, name):
    return {"id": network_id, "name": name, "addresses": {"type": "HOST", "host_addresses": {}}}


KEEPS_NETWORK_1 = "The inventory lists no network, so the replay keeps only network 1, which the newly formed edge holds. "
KEEPS_NONE = "The inventory lists no network, so the replay keeps none: like this edge, the newly formed edge is host-managed and holds no frontend network. "


def with_the_others(managed=True):
    """The no-network-listed hint's closing sentence."""
    among = ", network 1 among them" if managed else ""
    return (
        f"List with them every other network the edge is to keep{among}, since once the inventory lists a network the replay keeps only the networks it lists"
    )


def none_listed(networks, count, managed=True):
    """The hint for networks, worded list of count frontend networks the rebuilt edge lacks with no network listed."""
    held = "it" if count == 1 else "each"
    return (
        f"{KEEPS_NETWORK_1 if managed else KEEPS_NONE}List {networks} under the tenant that is to hold {held} in qumulo_tenants, or in "
        f"qumulo_network.frontend_networks with tenant set to that tenant. {with_the_others(managed)}"
    )


@pytest.mark.parametrize(
    ("tenants", "network", "inventory", "drift", "hint"),
    [
        pytest.param(
            (tenant(1, "Default", networks=[1, 2]),),
            TWO_NETWORKS,
            {},
            [{"area": "tenant_networks", "tenant": "Default", "name": "2 (eng-net)", "declared_absent": False}],
            none_listed("network 2 (eng-net)", 1),
            id="tenant 1's second network",
        ),
        pytest.param(
            (DEFAULT_TENANT,),
            UNBOUND_SPARE,
            {},
            [{"area": "unbound_networks", "name": "2 (spare)", "declared_absent": False}],
            none_listed("network 2 (spare)", 1),
            id="a network no tenant holds",
        ),
        pytest.param(
            (tenant(1, "Default", networks=[1, 2]),),
            TWO_NETWORKS,
            {"network": {"managed_interfaces": None}, "network_declared": True},
            [{"area": "tenant_networks", "tenant": "Default", "name": "2 (eng-net)", "declared_absent": False}],
            none_listed("network 2 (eng-net)", 1),
            id="qumulo_network without frontend_networks",
        ),
        pytest.param(
            (tenant(1, "Default", networks=[0]),),
            {"managed_interfaces": None, "frontend_networks": [host(0, "Default"), host(1, "spare")]},
            {},
            [
                {"area": "tenant_networks", "tenant": "Default", "name": "0 (Default)", "declared_absent": False},
                {"area": "unbound_networks", "name": "1 (spare)", "declared_absent": False},
            ],
            none_listed("network 0 (Default) and network 1 (spare)", 2, managed=False),
            id="host-managed",
        ),
    ],
)
def test_with_no_network_listed_a_network_the_formed_edge_lacks_is_drift(fake_api, run_module, tenants, network, inventory, drift, hint):
    expect_edge(fake_api(), tenants=tenants, network=network)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory})

    assert result["failed"]
    assert result["drift"] == drift
    assert result["unreplayable"] == []
    assert result["msg"].endswith(f"Declare it in the inventory, or set ignore_drift to rebuild without it. {hint}")


LISTS_1_AND_2 = [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}, {"id": 2, "name": "eng-net", "type": "DHCP"}]}]


@pytest.mark.parametrize(
    ("tenants", "network", "inventory"),
    [
        pytest.param((tenant(1, "Default", networks=[1, 2]),), TWO_NETWORKS, {"tenants": LISTS_1_AND_2}, id="tenant 1's second network"),
        pytest.param((DEFAULT_TENANT,), TWO_NETWORKS, {"tenants": LISTS_1_AND_2}, id="a network no tenant holds"),
        pytest.param(
            (tenant(1, "Default", networks=[0]),),
            {"managed_interfaces": None, "frontend_networks": [host(0, "Default"), host(1, "spare")]},
            {"tenants": [{"name": "Default", "networks": [{"id": 0, "name": "Default", "type": "HOST"}, {"id": 1, "name": "spare", "type": "HOST"}]}]},
            id="host-managed",
        ),
        pytest.param(
            (tenant(1, "Default", networks=[1, 5]),),
            ONE_TENANT_BACKEND,
            {
                "tenants": DEFAULT_LISTS_1,
                "network": {"frontend_networks": [{"id": 5, "name": "backend", "type": "DHCP"}], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}},
            },
            id="a backend-bond network",
        ),
    ],
)
def test_an_inventory_that_follows_the_no_network_listed_hint_passes(fake_api, run_module, tenants, network, inventory):
    expect_edge(fake_api(), tenants=tenants, network=network)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory, "network_declared": "network" in inventory})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_with_no_network_listed_ignore_drift_rebuilds_without_the_networks_the_formed_edge_lacks(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 2]),), network=TWO_NETWORKS)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == [{"area": "tenant_networks", "tenant": "Default", "name": "2 (eng-net)", "declared_absent": False}]


def test_with_no_network_listed_a_backend_bond_network_is_drift_with_the_bond_remedy(fake_api, run_module):
    """A cluster of one tenant shows a backend-bond network in its only tenant, but the network takes no tenant."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["drift"] == [{"area": "unbound_networks", "name": "5 (backend)", "declared_absent": False}]
    assert result["msg"].endswith(
        f"{KEEPS_NETWORK_1}List network 5 (backend), on this edge's backend bond, in qumulo_network.frontend_networks with "
        f"no tenant, and the bond in qumulo_network.managed_interfaces. {with_the_others()}"
    )


def test_with_no_network_listed_following_the_bond_sentence_alone_loses_network_1(fake_api, run_module):
    """Once network 5 is listed the replay keeps only the listed networks, which is why the hint ends as it does."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 5]),), network=ONE_TENANT_BACKEND)
    network = {"frontend_networks": [FLAT_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "network": network, "network_declared": True})

    assert result["failed"]
    assert result["drift"] == [{"area": "tenant_networks", "tenant": "Default", "name": "1 (Default)", "declared_absent": False}]


def test_with_no_network_listed_a_static_network_the_formed_edge_lacks_is_drift_and_not_unreplayable(fake_api, run_module):
    """The network is lost whole, so it is reported once, as drift."""
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), STATIC_3]})

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["drift"] == [{"area": "unbound_networks", "name": "3 (spare)", "declared_absent": False}]
    assert result["unreplayable"] == []


def test_a_static_network_1_is_unreplayable_under_a_qumulo_network_that_lists_no_network(fake_api, run_module):
    """The rebuilt edge keeps network 1 as it forms with it, on DHCP, so its STATIC addresses are lost although
    qumulo_network is declared."""
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [STATIC]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "network": {"managed_interfaces": None}, "network_declared": True})

    assert result["failed"]
    assert result["unreplayable"] == [{"area": "network", "detail": STATIC_LOSES}]
    assert result["drift"] == []


def test_with_no_network_listed_under_terraform_owned_network_the_hint_says_how_to_list_or_waive(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 2]),), network=TWO_NETWORKS)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "terraform_owned_areas": ["network"]})

    assert result["msg"].endswith(
        f"{none_listed('network 2 (eng-net)', 1)}. Terraform owns network by qumulo_terraform_owned_areas, whose ownership "
        "check refuses that listing, so take network out of qumulo_terraform_owned_areas for the rebuild and put it back "
        "afterwards with the listing taken out in the same change, or, if Terraform writes these networks on the new edge, "
        "set ignore_drift, which waives every drift this message reports"
    )


STATIC_1 = {"managed_interfaces": None, "frontend_networks": [STATIC]}
LISTED_STATIC_1 = {"id": 1, "name": "Default", "type": "STATIC", "netmask": "255.255.255.0", "default_gateway": "10.0.0.1", "ip_ranges": ["10.0.0.5"]}
TERRAFORM_WAY_OUT = (
    "; Terraform owns network by qumulo_terraform_owned_areas, whose ownership check refuses qumulo_network and a networks "
    "key under a tenant, so take network out of qumulo_terraform_owned_areas for the rebuild and put it back afterwards with "
    "that listing taken out in the same change"
)


@pytest.mark.parametrize(
    ("edge", "detail", "remedy"),
    [(TAGGED_1, "VLAN 42 (network_id 1 'Default', mtu 1500)", VLAN_REMEDY_1500), (STATIC_1, STATIC_LOSES, STATIC_REMEDY)],
    ids=["a vlan of network 1", "a static network 1"],
)
def test_under_terraform_owned_network_the_network_area_s_remedy_says_how_to_take_the_area_back(fake_api, run_module, edge, detail, remedy):
    """PR 626's review (H9): the ownership check refuses the listing the remedy asks for. Under Terraform's network the
    preflight compares only a STATIC network 1, which the edge forms on DHCP (#630, item 7b)."""
    expect_edge(fake_api(), network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "terraform_owned_areas": ["network"], "ignore_drift": True})

    assert result["unreplayable"] == [{"area": "network", "detail": detail}]
    assert result["msg"].endswith(remedy + TERRAFORM_WAY_OUT)


@pytest.mark.parametrize(
    ("edge", "listed"),
    [(TAGGED_1, {"id": 1, "name": "Default", "type": "DHCP", "vlan_id": 42, "mtu": 1500}), (STATIC_1, LISTED_STATIC_1)],
    ids=["a vlan of network 1", "a static network 1"],
)
def test_the_network_area_s_remedy_followed_with_network_taken_back_from_terraform_passes(fake_api, run_module, edge, listed):
    expect_edge(fake_api(), network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default", "networks": [listed]}]})

    assert not result.get("failed"), result["msg"]
    assert (result["drift"], result["unreplayable"]) == ([], [])


@pytest.mark.parametrize(
    ("edge", "tenants", "ignore_drift"),
    [
        pytest.param(TAGGED, (DEFAULT_TENANT, tenant(2, "eng", networks=[3])), True, id="the vlan of a tenant declared absent, ignoring drift"),
        pytest.param(DHCP, (DEFAULT_TENANT,), False, id="the inventory applied first"),
    ],
)
def test_a_vlan_whose_networks_a_tenant_declared_absent_holds_leaves_the_network_area(fake_api, run_module, edge, tenants, ignore_drift):
    """#630, item 7a: the tenant's drift says to apply the inventory first, which removes the tenant, its networks and
    the VLAN; the network area's remedy, to list the VLAN's networks under their tenant, could not work for it."""
    expect_edge(fake_api(), tenants=tenants, network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [*DEFAULT_LISTS_1, {"name": "eng", "state": "absent"}], "ignore_drift": ignore_drift})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []
    assert result["drift"] == ([{"area": "tenants", "name": "eng", "declared_absent": True}] if ignore_drift else [])


# Issue #630, item 6: a network the rebuilt edge lacks is drift only, and so is a VLAN all of whose networks it lacks.
# Network 3 is on VLAN 42 in each shape; the drift hint asks for the listing that brings the VLAN back with it.
ON_42 = (
    "List network 3 (tagged), which this edge carries on VLAN 42, under the tenant that is to hold it in qumulo_tenants "
    "with vlan_id 42 and mtu 1500, so the replay derives the VLAN"
)
UNDECLARED = "the edge holds state its inventory does not declare, which a rebuild would lose: "
OR_IGNORE = ". Declare it in the inventory, or set ignore_drift to rebuild without it. "
LACKED_ON_A_VLAN = {
    "no network listed": ((DEFAULT_TENANT,), {}, "unbound_networks '3 (tagged)'", f"{KEEPS_NETWORK_1}{ON_42}. {with_the_others()}"),
    "network 1 listed": ((DEFAULT_TENANT,), {"tenants": DEFAULT_LISTS_1}, "unbound_networks '3 (tagged)'", LISTED_NETWORKS_ONLY + ON_42),
    "tenant 1's network left out": (
        (tenant(1, "Default", networks=[1, 3]),),
        {"tenants": DEFAULT_LISTS_1},
        "tenant_networks '3 (tagged)' in tenant Default",
        ON_42,
    ),
    "a tenant left out": ((DEFAULT_TENANT, tenant(2, "eng", networks=[3])), {"tenants": DEFAULT_LISTS_1}, "tenants 'eng'", ON_42),
}
FOLLOWED_ON_42 = {
    "a tenant left out": [*DEFAULT_LISTS_1, {"name": "eng", "networks": [{"id": 3, "name": "tagged", "type": "DHCP", "vlan_id": 42, "mtu": 1500}]}]
}


@pytest.mark.parametrize("shape", LACKED_ON_A_VLAN)
def test_a_vlan_whose_networks_the_rebuilt_edge_lacks_is_drift_only(fake_api, run_module, shape):
    tenants, inventory, _drift, _hint = LACKED_ON_A_VLAN[shape]
    expect_edge(fake_api(), tenants=tenants, network=TAGGED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


@pytest.mark.parametrize("shape", LACKED_ON_A_VLAN)
def test_the_drift_hint_for_a_network_this_edge_carries_on_a_vlan_gives_its_vlan_id(fake_api, run_module, shape):
    tenants, inventory, drift, hint = LACKED_ON_A_VLAN[shape]
    expect_edge(fake_api(), tenants=tenants, network=TAGGED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory})

    assert result["msg"] == UNDECLARED + drift + OR_IGNORE + hint


@pytest.mark.parametrize("shape", LACKED_ON_A_VLAN)
def test_the_vlan_hint_followed_keeps_the_network_and_its_vlan(fake_api, run_module, shape):
    tenants, _inventory, _drift, _hint = LACKED_ON_A_VLAN[shape]
    expect_edge(fake_api(), tenants=tenants, network=TAGGED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": FOLLOWED_ON_42.get(shape, LISTS_1_AND_3_ON_42)})

    assert not result.get("failed"), result["msg"]
    assert (result["drift"], result["unreplayable"]) == ([], [])


# Issue #630: VLAN 42 carries network 1 and, as its secondary network, network 4, which the listing leaves out as drift.
LISTED_1_ON_42 = {"id": 1, "name": "Default", "type": "DHCP", "vlan_id": 42, "mtu": 1500}


def test_a_vlan_whose_secondary_network_is_dropped_as_drift_is_kept_by_its_listed_network_alone(fake_api, run_module):
    """Step 3 derives VLAN 42 from network 1's listing, and network 4 goes as drift, not again as a lost VLAN."""
    expect_edge(fake_api(), network=TAGGED_1_AND_4)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default", "networks": [LISTED_1_ON_42]}], "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []
    assert result["drift"] == [{"area": "unbound_networks", "name": "4 (Default6)", "declared_absent": False}]


def test_a_vlan_whose_secondary_network_is_dropped_as_drift_is_kept_by_a_declared_entry_of_its_kept_network(fake_api, run_module):
    """The declared entry need carry only the networks the rebuilt edge keeps; network 4 goes as drift."""
    expect_edge(fake_api(), network=TAGGED_1_AND_4)
    network = {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 1, "mtu": 1500}]}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "network": network, "network_declared": True, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []
    assert result["drift"] == [{"area": "unbound_networks", "name": "4 (Default6)", "declared_absent": False}]


def test_the_remedy_for_a_vlan_whose_secondary_network_is_drift_names_its_kept_network_alone(fake_api, run_module):
    """Listed without its vlan_id, network 1 leaves the VLAN; listing network 4 too would only keep what the drift lets go."""
    expect_edge(fake_api(), network=TAGGED_1_AND_4)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "ignore_drift": True})

    assert result["msg"] == (
        "the edge holds state the replay cannot create again: network (VLAN 42 (network_id 1 'Default', secondary_network_id 4 "
        "'Default6', mtu 1500)). List network in acknowledge to rebuild without it and recreate it by hand afterwards" + VLAN_REMEDY_1500
    )


# Issue #630: a quote, a backslash or a newline in a network's name is escaped wherever a one-line message names it.
ODD = "co'rp\nnext"
ODD_ESCAPED = "co\\'rp\\nnext"
ODD_ON_42 = {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3, "mtu": 1500}]}, "frontend_networks": [dhcp(1, "Default"), dhcp(3, ODD)]}
ODD_UNBOUND = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(3, ODD)]}
ODD_ON_THE_BOND = {"managed_interfaces": {"backend_bond_config": BACKEND_BOND}, "frontend_networks": [dhcp(1, "Default"), dhcp(5, ODD)]}
ODD_1 = {"managed_interfaces": None, "frontend_networks": [dhcp(1, ODD)]}
ODD_BACKEND_OF_ENG = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(2, "eng-net"), dhcp(5, ODD)]}
ODD_MTU = {**VLAN_42_MTU_9000, "frontend_networks": [dhcp(1, "Default"), dhcp(3, ODD)]}
LISTED_ODD_5 = {"id": 5, "name": ODD, "type": "DHCP"}
ODD_NAMES = {
    "the vlan sentence of the no-listing hint": ({"network": ODD_ON_42}, {}, f"List network 3 ({ODD_ESCAPED}), which this edge carries on VLAN 42"),
    "the frontend sentence of the no-listing hint": ({"network": ODD_UNBOUND}, {}, f"List network 3 ({ODD_ESCAPED}) under the tenant"),
    "the bond sentence of the no-listing hint": ({"network": ODD_ON_THE_BOND}, {}, f"List network 5 ({ODD_ESCAPED}), on this edge's backend bond"),
    "the loss remedy": ({"network": ODD_1}, {"ignore_drift": True}, f"list network 1 ({ODD_ESCAPED}) with its name and type"),
    "the backend-bond remedy": (
        {"network": ODD_ON_THE_BOND, "tenants": (tenant(1, "Default", networks=[1, 5]),)},
        {"tenants": [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], LISTED_ODD_5]}], "ignore_drift": True},
        f"list network 5 ({ODD_ESCAPED}), on this edge's backend bond",
    ),
    "the backend-bond drift hint": (
        {"network": ODD_BACKEND_OF_ENG, "tenants": (tenant(1, "Default", networks=[1]), tenant(2, "eng", networks=[2, 5]))},
        {
            "tenants": [*DEFAULT_LISTS_1, {"name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]}],
            "network": {"frontend_networks": [LISTED_ODD_5], "managed_interfaces": {"backend_bond_config": BACKEND_BOND}},
            "network_declared": True,
        },
        f"Network 5 ({ODD_ESCAPED}) is on the backend bond",
    ),
    "the gained networks reason": (
        {"network": ODD_1, "tenants": (tenant(1, "Default"), ENG)},
        {
            "tenants": [{"name": "Default"}, {"name": "eng"}],
            "network": {"frontend_networks": [{"id": 1, "name": ODD, "type": "DHCP"}]},
            "network_declared": True,
        },
        f"would put network 1 ({ODD_ESCAPED}), which this edge holds in no tenant",
    ),
    "the mtu remedy": (
        {"network": ODD_MTU, "tenants": (tenant(1, "Default", networks=[1, 3]),)},
        {"tenants": [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], {**LISTED_3_ON_42, "name": ODD}]}]},
        f"give network 3 ({ODD_ESCAPED}) mtu 9000",
    ),
}


@pytest.mark.parametrize("shape", ODD_NAMES)
def test_a_network_name_s_quotes_and_control_characters_are_escaped_in_each_hint_and_remedy(fake_api, run_module, shape):
    edge, options, said = ODD_NAMES[shape]
    expect_edge(fake_api(), **edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **options})

    assert said in result["msg"], result["msg"]
    assert "\n" not in result["msg"]


def test_a_network_name_is_escaped_in_a_shape_refusal(fake_api, run_module):
    fake_api().expect("GET", "/v3/network", response=DHCP, etag='"n1"')

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "Default", "networks": [DEFAULT_LISTS_1[0]["networks"][0], {"id": 3, "name": ODD, "type": "STATIC"}]}]},
    )

    assert f"step 3 would send network 3 ({ODD_ESCAPED}) as STATIC with no ip_ranges" in result["msg"]
    assert "\n" not in result["msg"]


def test_on_a_run_that_does_not_own_interfaces_the_drift_hint_for_a_vlan_network_is_the_generic_one(fake_api, run_module):
    """Step 3 derives no VLAN there, so a vlan_id would not bring it back."""
    expect_edge(fake_api(), network=TAGGED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "owned_parts": ["networks", "floating_ips"]})

    assert result["msg"].endswith(
        f"{LISTED_NETWORKS_ONLY}List network 3 (tagged), which this edge holds in no tenant, under the tenant that is to hold it in "
        "qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant, since the replay leaves every "
        "frontend network in a tenant"
    )
    assert result["unreplayable"] == []


def test_a_static_network_a_tenant_listing_leaves_out_passes_with_ignore_drift_alone(fake_api, run_module):
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), STATIC_3]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": DEFAULT_LISTS_1, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []


# Issue #630, item 1: step 3 merges each listing over the newly formed edge's network of its id, or over nothing, so a
# network the rebuilt edge keeps loses each field this edge sets that the listing leaves unset; with nothing listed, it
# keeps network 1 as it forms, Default on DHCP with no ranges.
def dhcp_floating(network_id, name, floating, netmask):
    return {"id": network_id, "name": name, "addresses": {"type": "DHCP", "dhcp_addresses": {"floating_ip_ranges": floating, "netmask": netmask}}}


def hosted_0(floating, netmask):
    """A host-managed edge's one HOST network, network 0 in tenant 1."""
    addresses = {"type": "HOST", "host_addresses": {"floating_ip_ranges": floating, "netmask": netmask}}
    return {"managed_interfaces": None, "frontend_networks": [{"id": 0, "name": "Default", "tenant_id": 1, "addresses": addresses}]}


def under_default(*networks):
    return {"tenants": [{"name": "Default", "networks": list(networks)}]}


def captured_default(*networks):
    """The host_vars capture writes of an edge whose one tenant, Default, holds networks."""
    tenants = [{"name": "Default", **dict.fromkeys(SWITCHES, True), "networks": list(networks), "smb_settings": "inherit", "nfs_settings": "inherit"}]
    return {
        "qumulo_tenants": tenants,
        "qumulo_factory_defaults": {},
        "qumulo_network": {"frontend_networks": []},
        "qumulo_smb_shares": [],
        "qumulo_nfs_exports": [],
    }


MASK = "255.255.255.0"
CORP_FLOATING = ["10.0.0.20-10.0.0.29"]
CORP_EDGE = {"managed_interfaces": None, "frontend_networks": [dhcp_floating(1, "corp", CORP_FLOATING, MASK)]}
CORP_DHCP = {"id": 1, "name": "corp", "type": "DHCP"}
CORP_WHOLE = {**CORP_DHCP, "netmask": MASK, "floating_ip_ranges": CORP_FLOATING}
CORP_LOSES = f"network 1 'corp' loses its name, netmask {MASK} and floating_ip_ranges [10.0.0.20-29]"
CORP_LOSES_FLOATING = f"network 1 'corp' loses netmask {MASK} and floating_ip_ranges [10.0.0.20-29]"
CORP_AND_ENG = {"managed_interfaces": None, "frontend_networks": [*CORP_EDGE["frontend_networks"], dhcp(2, "eng-net")]}
HOST_0 = {"id": 0, "name": "Default", "type": "HOST"}
HOST_0_TENANT = (tenant(1, "Default", networks=[0]),)
HOST_0_MASKED = hosted_0(["192.0.2.21"], MASK)
NETWORK_1 = {"id": 1, "name": "Default", "type": "DHCP"}
SPARE = {"id": 3, "name": "spare", "type": "STATIC"}
STATIC_3_NULL = {**STATIC_3, "addresses": {"type": "STATIC", "static_addresses": {**STATIC["addresses"]["static_addresses"], "netmask": None}}}
TERRAFORM_FLOATING = {"owned_parts": ["interfaces", "networks"], "terraform_owned_areas": ["network.floating_ips"]}
NETWORK_AREA = (
    "the edge holds state the replay cannot create again: network ({}). List network in acknowledge to rebuild without it "
    "and recreate it by hand afterwards; for network, {}"
)
LIST_UNDER_A_TENANT = (
    "under the tenant that is to hold it in qumulo_tenants, or in qumulo_network.frontend_networks with tenant set to that tenant, and "
    "with it every other network the edge is to keep"
)
LIST_CORP = f"list network 1 (corp) with its name, type, netmask and floating_ip_ranges {LIST_UNDER_A_TENANT}"
LOSSES = {
    "nothing listed": (CORP_EDGE, (DEFAULT_TENANT,), {}, CORP_LOSES, LIST_CORP, under_default(CORP_WHOLE)),
    # A listing needs a name and a type, so the remedy names them where they are not lost.
    "nothing listed, network 1 under the name it forms with": (
        {"managed_interfaces": None, "frontend_networks": [dhcp_floating(1, "Default", CORP_FLOATING, MASK)]},
        (DEFAULT_TENANT,),
        {},
        f"network 1 'Default' loses netmask {MASK} and floating_ip_ranges [10.0.0.20-29]",
        f"list network 1 (Default) with its name, type, netmask and floating_ip_ranges {LIST_UNDER_A_TENANT}",
        under_default({**NETWORK_1, "netmask": MASK, "floating_ip_ranges": CORP_FLOATING}),
    ),
    "a listing that leaves them unset": (
        CORP_EDGE,
        (DEFAULT_TENANT,),
        under_default(CORP_DHCP),
        CORP_LOSES_FLOATING,
        "give network 1 (corp) its netmask and floating_ip_ranges in the inventory's listing",
        under_default(CORP_WHOLE),
    ),
    "a host network listed without its floating range": (
        hosted_0(["192.0.2.21"], None),
        HOST_0_TENANT,
        under_default(HOST_0),
        "network 0 'Default' loses floating_ip_ranges [192.0.2.21]",
        "give network 0 (Default) its floating_ip_ranges in the inventory's listing",
        under_default({**HOST_0, "floating_ip_ranges": ["192.0.2.21"]}),
    ),
    "two tenants and no managed interfaces": (
        CORP_AND_ENG,
        (DEFAULT_TENANT, tenant(2, "eng", networks=[2])),
        {"tenants": [{"name": "Default"}, {"name": "eng"}]},
        CORP_LOSES,
        LIST_CORP,
        {"tenants": [{"name": "Default", "networks": [CORP_WHOLE]}, {"name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]}]},
    ),
}


@pytest.mark.parametrize("shape", LOSSES)
def test_a_kept_network_s_fields_the_inventory_leaves_unset_are_lost_in_the_network_area_with_their_values(fake_api, run_module, shape):
    edge, held, inventory, detail, remedy, _followed = LOSSES[shape]
    expect_edge(fake_api(), tenants=held, network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory, "ignore_drift": True})

    assert result["unreplayable"] == [{"area": "network", "detail": detail}]
    assert result["msg"] == NETWORK_AREA.format(detail, remedy)


@pytest.mark.parametrize("shape", LOSSES)
def test_a_listing_that_gives_the_lost_fields_passes(fake_api, run_module, shape):
    edge, held, _inventory, _detail, _remedy, followed = LOSSES[shape]
    expect_edge(fake_api(), tenants=held, network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **followed})

    assert not result.get("failed"), result["msg"]
    assert (result["drift"], result["unreplayable"]) == ([], [])


# Issue #630: a network of many separate floating addresses, every other address of 10.0.0.0/24.
SCATTERED = [f"10.0.0.{host}" for host in range(1, 200, 2)]


@pytest.mark.parametrize(
    ("count", "suffix"),
    [(10, ""), (11, " and 1 more, which qumulo.cluster.network_info lists")],
    ids=["ten, named in full", "eleven, one counted"],
)
def test_a_lost_field_names_ten_ranges_in_full_and_counts_an_eleventh(fake_api, run_module, count, suffix):
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [dhcp_floating(1, "corp", SCATTERED[:count], MASK)]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **under_default(CORP_DHCP)})

    named = ", ".join(SCATTERED[:10])
    assert result["unreplayable"] == [{"area": "network", "detail": f"network 1 'corp' loses netmask {MASK} and floating_ip_ranges [{named}{suffix}]"}]


def test_a_lost_field_of_many_ranges_names_the_first_ten_and_counts_the_rest(fake_api, run_module):
    expect_edge(fake_api(), network={"managed_interfaces": None, "frontend_networks": [dhcp_floating(1, "corp", SCATTERED, MASK)]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **under_default(CORP_DHCP)})

    named = ", ".join(SCATTERED[:10])
    assert result["unreplayable"] == [
        {
            "area": "network",
            "detail": f"network 1 'corp' loses netmask {MASK} and floating_ip_ranges [{named} and 90 more, which qumulo.cluster.network_info lists]",
        }
    ]


def test_a_refusal_naming_many_floating_ranges_names_the_first_ten_and_counts_the_rest(fake_api, run_module):
    fake_api().expect(
        "GET", "/v3/network", response={"managed_interfaces": None, "frontend_networks": [dhcp_floating(1, "corp", SCATTERED, MASK)]}, etag='"n1"'
    )

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **under_default({**CORP_DHCP, "netmask": MASK})})

    assert result["failed"]
    assert f"floating_ip_ranges [{', '.join(SCATTERED[:10])} and 90 more, which qumulo.cluster.network_info lists]. Give" in result["msg"]


@pytest.mark.parametrize(
    ("edge", "held", "inventory", "detail"),
    [
        pytest.param(CORP_EDGE, (DEFAULT_TENANT,), {}, CORP_LOSES, id="nothing listed"),
        pytest.param(CORP_EDGE, (DEFAULT_TENANT,), under_default(CORP_DHCP), CORP_LOSES_FLOATING, id="the dhcp form's netmask left out"),
        pytest.param(
            HOST_0_MASKED,
            HOST_0_TENANT,
            under_default(HOST_0),
            f"network 0 'Default' loses netmask {MASK} and floating_ip_ranges [192.0.2.21]",
            id="the host form's netmask left out",
        ),
    ],
)
def test_an_acknowledged_loss_passes_and_its_detail_keeps_the_old_values(fake_api, run_module, edge, held, inventory, detail):
    expect_edge(fake_api(), tenants=held, network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory, "acknowledge": ["network"]})

    assert not result.get("failed"), result["msg"]
    assert (result["acknowledged"], result["unreplayable"]) == (["network"], [{"area": "network", "detail": detail}])


NETWORKS_CANNOT_TELL = "the preflight refuses the inventory's networks, since it cannot tell how the rebuilt edge applies them: "
NO_IP_RANGES = (
    "the replay's baseline would fail at its step 3, after the destroy: step 3 would send network 3 (spare) as STATIC with no "
    "ip_ranges, since the inventory's listing gives none and the newly formed edge has none to keep, and the cluster refuses a "
    'STATIC network without an address for each node ("Provide at least one dedicated persistent address per node."). Give '
    "network 3 (spare) its {} in the inventory's listing"
)
HOST_FAILS = (
    "the replay would fail at its first write of network 0 (Default), the tenant 1 pass's or step 3's, after the destroy: it "
    f"would send network 0 as HOST with netmask {MASK} and no floating_ip_ranges, since {{}}, and the cluster refuses a HOST "
    'network with a netmask and no floating address ("Provide at least one floating address."). {}'
)
NOTHING_TO_KEEP = "the inventory's listing gives none and the newly formed edge has none to keep"
SHAPES = {
    "a static network without netmask or ip_ranges": (DHCP, under_default(NETWORK_1, SPARE), {}, NO_IP_RANGES.format("netmask and ip_ranges")),
    "a static network this edge holds with no netmask, without ip_ranges": (
        {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), STATIC_3_NULL]},
        under_default(NETWORK_1, {**SPARE, "default_gateway": "10.0.0.1"}),
        {},
        NO_IP_RANGES.format("ip_ranges"),
    ),
    "a new static network without a netmask": (
        DHCP,
        under_default(NETWORK_1, {**SPARE, "ip_ranges": ["10.0.0.5"]}),
        {},
        NETWORKS_CANNOT_TELL + "step 3 would send network 3 (spare) as STATIC with no netmask, since the inventory's listing gives "
        "none and the newly formed edge has none to keep. Give network 3 (spare) its netmask in the inventory's listing",
    ),
    "floating ranges without the netmask this edge gives": (
        CORP_EDGE,
        under_default({**CORP_DHCP, "floating_ip_ranges": CORP_FLOATING}),
        {},
        NETWORKS_CANNOT_TELL + "step 3 would send network 1 (corp) with floating_ip_ranges and no netmask, where this edge gives it "
        f"netmask {MASK}. Give network 1 (corp) its netmask in the inventory's listing",
    ),
    "a host network with a netmask and no floating range": (
        HOST_0_MASKED,
        under_default({**HOST_0, "netmask": MASK}),
        {},
        HOST_FAILS.format(NOTHING_TO_KEEP, "Give network 0 (Default) its floating_ip_ranges in the inventory's listing, or leave netmask out of that listing"),
    ),
    "the same, as capture writes it under terraform-owned floating ranges": (
        HOST_0_MASKED,
        captured_default({**HOST_0, "netmask": MASK}),
        TERRAFORM_FLOATING,
        HOST_FAILS.format(
            "Terraform owns the floating ranges by qumulo_terraform_owned_areas and the replay does not write them",
            "Leave netmask out of the inventory's listing of network 0 (Default)",
        ),
    ),
    "a dhcp network with a netmask and no floating range": (
        CORP_EDGE,
        under_default({**CORP_DHCP, "netmask": MASK}),
        {},
        NETWORKS_CANNOT_TELL + f"step 3 would send network 1 (corp) as DHCP with netmask {MASK} and no floating_ip_ranges, where this "
        "edge gives it floating_ip_ranges [10.0.0.20-29]. Give network 1 (corp) its floating_ip_ranges in the inventory's listing, or "
        "leave netmask out of that listing",
    ),
    # Issue #630: refused until it is measured how the cluster takes a HOST network on managed networking.
    "a host network listed for an edge on managed networking": (
        DHCP,
        under_default(NETWORK_1, {"id": 3, "name": "spare", "type": "HOST", "floating_ip_ranges": ["10.0.0.30"], "netmask": MASK}),
        {},
        NETWORKS_CANNOT_TELL + "step 3 would send network 3 (spare) as HOST to the newly formed edge, which like this edge is on managed "
        "networking, where how the cluster takes a HOST network is not measured. Give network 3 (spare) type DHCP or STATIC in the "
        "inventory's listing",
    ),
    "network 1 listed as host, its netmask left out, on managed networking": (
        CORP_EDGE,
        under_default({**CORP_DHCP, "type": "HOST", "floating_ip_ranges": CORP_FLOATING}),
        {},
        NETWORKS_CANNOT_TELL + "step 3 would send network 1 (corp) as HOST to the newly formed edge, which like this edge is on managed "
        "networking, where how the cluster takes a HOST network is not measured. Give network 1 (corp) type DHCP or STATIC in the "
        "inventory's listing",
    ),
    # Each refusal after the first starts a sentence of its own.
    "two networks, each refused": (
        DHCP,
        under_default(NETWORK_1, SPARE, {**SPARE, "id": 4, "name": "spare2", "ip_ranges": ["10.0.0.6"]}),
        {},
        NO_IP_RANGES.format("netmask and ip_ranges") + ". The preflight refuses the inventory's networks, since it cannot tell how the rebuilt "
        "edge applies them: step 3 would send network 4 (spare2) as STATIC with no netmask, since the inventory's listing gives none and the "
        "newly formed edge has none to keep. Give network 4 (spare2) its netmask in the inventory's listing",
    ),
}


@pytest.mark.parametrize("shape", SHAPES)
@pytest.mark.parametrize("consents", [{}, {"ignore_drift": True, "acknowledge": ["network"]}], ids=["", "with both consents"])
def test_a_network_the_replay_would_fail_on_or_cannot_tell_is_refused_before_the_destroy(fake_api, run_module, shape, consents):
    edge, inventory, owned, msg = SHAPES[shape]
    fake_api().expect("GET", "/v3/network", response=edge, etag='"n1"')

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **as_options(inventory), **owned, **consents})

    assert result["failed"]
    assert result["msg"] == msg
    assert "drift" not in result


def test_a_host_network_this_managed_edge_holds_as_host_is_not_refused_for_its_type(fake_api, run_module):
    """The cluster already holds that network as HOST on managed networking, so its type is no shape the preflight
    cannot tell."""
    held = {"id": 3, "name": "spare", "addresses": {"type": "HOST", "host_addresses": {"floating_ip_ranges": ["10.0.0.30"], "netmask": MASK}}}
    expect_edge(
        fake_api(), tenants=(tenant(1, "Default", networks=[1, 3]),), network={"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), held]}
    )
    listed = {"id": 3, "name": "spare", "type": "HOST", "floating_ip_ranges": ["10.0.0.30"], "netmask": MASK}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **under_default(NETWORK_1, listed)})

    assert not result.get("failed"), result["msg"]


def as_options(inventory):
    """inventory, the preflight's options or the host_vars capture writes, as the preflight's options."""
    return captured_inventory(inventory) if "qumulo_tenants" in inventory else inventory


# A STATIC refusal's remedy names each field this edge sets that the listing leaves out, so following it passes rather
# than reporting the rest as lost.
STATIC_3_EDGE = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), STATIC_3]}
STATIC_3_HELD = (tenant(1, "Default", networks=[1, 3]),)
STATIC_REMEDIES = {
    "no ip_ranges": (under_default(NETWORK_1, SPARE), NO_IP_RANGES.format("netmask, default_gateway and ip_ranges")),
    "no netmask": (
        under_default(NETWORK_1, {**SPARE, "ip_ranges": ["10.0.0.5"]}),
        NETWORKS_CANNOT_TELL + "step 3 would send network 3 (spare) as STATIC with no netmask, since the inventory's listing gives none and "
        "the newly formed edge has none to keep. Give network 3 (spare) its netmask and default_gateway in the inventory's listing",
    ),
}


@pytest.mark.parametrize("shape", STATIC_REMEDIES)
def test_a_static_refusal_names_each_field_this_edge_sets_that_the_listing_leaves_out(fake_api, run_module, shape):
    inventory, msg = STATIC_REMEDIES[shape]
    fake_api().expect("GET", "/v3/network", response=STATIC_3_EDGE, etag='"n1"')

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **inventory})

    assert result["failed"]
    assert result["msg"] == msg


def test_a_static_refusal_s_remedy_followed_passes(fake_api, run_module):
    """Each refusal above, followed, gives the listing every field it names."""
    expect_edge(fake_api(), tenants=STATIC_3_HELD, network=STATIC_3_EDGE)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **under_default(NETWORK_1, LISTED_STATIC_3)})

    assert not result.get("failed"), result["msg"]
    assert (result["drift"], result["unreplayable"]) == ([], [])


@pytest.mark.parametrize(
    ("edge", "held", "inventory", "owned"),
    [
        pytest.param(
            DHCP, (DEFAULT_TENANT,), under_default(NETWORK_1, {**SPARE, "netmask": MASK, "ip_ranges": ["10.0.0.5"]}), {}, id="netmask and ip_ranges given"
        ),
        pytest.param(CORP_EDGE, (DEFAULT_TENANT,), under_default(CORP_WHOLE), {}, id="the netmask given beside the floating ranges"),
        pytest.param(
            HOST_0_MASKED, HOST_0_TENANT, under_default({**HOST_0, "netmask": MASK, "floating_ip_ranges": ["192.0.2.21"]}), {}, id="the floating range given"
        ),
        pytest.param(HOST_0_MASKED, HOST_0_TENANT, captured_default(HOST_0), TERRAFORM_FLOATING, id="the netmask left out, floating ranges terraform's"),
        # What passes today and loses nothing passes still.
        pytest.param(
            {"managed_interfaces": None, "frontend_networks": [dhcp_floating(1, "Default", CORP_FLOATING, MASK)]},
            (DEFAULT_TENANT,),
            {},
            TERRAFORM_FLOATING,
            id="nothing listed, floating ranges terraform's",
        ),
        pytest.param(CORP_EDGE, (DEFAULT_TENANT,), under_default(CORP_DHCP), TERRAFORM_FLOATING, id="listed without them, floating ranges terraform's"),
        pytest.param(
            CORP_EDGE,
            (DEFAULT_TENANT,),
            captured_default({**CORP_DHCP, "netmask": MASK}),
            TERRAFORM_FLOATING,
            id="as capture writes it, floating ranges terraform's",
        ),
        pytest.param(CORP_EDGE, (DEFAULT_TENANT,), {}, {"terraform_owned_areas": ["network"]}, id="nothing listed, network terraform's"),
        pytest.param(
            {"managed_interfaces": None, "frontend_networks": [dhcp(1, "corp")]},
            (DEFAULT_TENANT,),
            under_default({**CORP_DHCP, "netmask": MASK}),
            {},
            id="a dhcp netmask where this edge gives no floating range",
        ),
    ],
)
def test_a_network_listing_that_loses_nothing_passes(fake_api, run_module, edge, held, inventory, owned):
    expect_edge(fake_api(), tenants=held, network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **as_options(inventory), **owned})

    assert not result.get("failed"), result["msg"]
    assert (result["drift"], result["unreplayable"]) == ([], [])


@pytest.mark.parametrize(
    "interfaces", [None, {"frontend_bond_config": {**BACKEND_BOND, "interface_name": "bond0", "networks": [1, 3]}}], ids=["none", "managed"]
)
def test_a_static_network_this_edge_holds_with_no_netmask_listed_as_capture_writes_it_passes(fake_api, run_module, interfaces):
    """This edge shows the cluster takes the network so, and the merge plans what this edge holds."""
    edge = {"managed_interfaces": interfaces, "frontend_networks": [dhcp(1, "Default"), STATIC_3_NULL]}
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1, 3]),), network=edge)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **under_default(NETWORK_1, {**SPARE, "default_gateway": "10.0.0.1", "ip_ranges": ["10.0.0.5"]})})

    assert not result.get("failed"), result["msg"]
    assert (result["drift"], result["unreplayable"]) == ([], [])


def test_a_flat_network_with_tenant_id_1_is_refused_naming_tenant_1(fake_api, run_module):
    """Before the edge is read: the newly formed edge's tenant 1 is Default."""
    fake = fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "networks": []}, {"name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]}],
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP", "tenant_id": 1}]},
            "network_declared": True,
        },
    )

    assert result["failed"]
    assert (
        "qumulo_network.frontend_networks[0] (network 1) sets tenant_id 1, which release 0.3.0 of qumulo.cluster removed. Write tenant: "
        "Default in its place. Or leave tenant out to keep the tenant the cluster reports." in result["msg"]
    )
    assert fake.log == []


def test_a_renamed_tenants_networks_are_read_by_its_new_name(fake_api, run_module):
    expect_edge(fake_api(), tenants=BOUND, network=TWO_NETWORKS)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [
                {"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]},
                {"name": "engineering", "previous_name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]},
            ],
            "network_declared": True,
        },
    )

    assert not result.get("failed"), result["msg"]


def test_one_tenant_declaring_networks_while_another_leaves_them_out_is_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(
        edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default"}, {"name": "eng", "networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]}]}
    )

    assert result["failed"]
    assert result["msg"].startswith(
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_tenants[0] (Default) leaves out networks, but "
        "qumulo_tenants[1] (eng) declares them."
    )


def test_a_network_listed_twice_is_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]}],
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP"}]},
        },
    )

    assert result["failed"]
    assert "network 1 is listed in qumulo_network.frontend_networks[0] and under tenant Default; list each network once." in result["msg"]


def test_a_flat_network_without_a_tenant_while_default_is_declared_absent_is_refused(fake_api, run_module):
    # It stays tenant 1's, the tenant the run deletes.
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "state": "absent"}, {"name": "eng", "networks": []}],
            "factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"},
            "network": {"frontend_networks": [{"id": 1, "name": "Default", "type": "DHCP"}]},
        },
    )

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: tenant Default is state: absent but holds network 1, "
        "kept in qumulo_network.frontend_networks[0]. Give the network a tenant that stays, or leave it out so the run "
        "removes it."
    )


def test_a_network_entry_without_an_id_is_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "network": {"frontend_networks": [{"name": "Default", "type": "DHCP"}]}})

    assert result["failed"]
    assert result["msg"] == "qumulo_network.frontend_networks[0] gives no id"


def test_a_tenant_network_is_refused_before_any_read_when_the_owned_parts_leave_out_networks(fake_api, run_module):
    # The baseline passes tenancy_plan the parts of the network document it writes, which Terraform can own.
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]}],
            "owned_parts": ["interfaces", "floating_ips"],
        },
    )

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: qumulo_tenants[0] (Default) declares networks, but "
        "owned_parts leaves out networks, so the run cannot give a network to a tenant. Add networks to owned_parts, or "
        "leave networks out of the entry."
    )


def test_floating_ranges_are_refused_before_any_read_when_the_owned_parts_leave_out_floating_addresses(fake_api, run_module):
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "HOST", "floating_ip_ranges": ["192.0.2.50"]}]}],
            "owned_parts": ["interfaces", "networks"],
        },
    )

    assert result["failed"]
    assert result["msg"].startswith("the replay onto the rebuilt edge would refuse the inventory: qumulo_tenants[0].networks[0]")
    assert "floating_ips" in result["msg"]


def test_the_owned_parts_leaving_out_floating_addresses_pass_an_inventory_that_declares_none(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]),))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "owned_parts": ["interfaces", "networks"]})

    assert not result.get("failed"), result["msg"]


# An old edge without tenant 1, whose rebuilt edge would gain it (spec 014, FR-028, decision D6)


def test_an_edge_without_tenant_1_is_drift_for_the_tenant_1_the_replay_keeps(fake_api, run_module):
    expect_edge(fake_api(), tenants=(ENG,), shares=(), exports=(), network=SPARE_ONLY)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [ENG_LISTS_SPARE]})

    assert result["failed"]
    assert result["drift"] == [{"area": "tenants", "name": "Default", "declared_absent": False, "added": True}]
    assert result["msg"] == (
        "the rebuilt edge would gain tenant Default, which this edge lacks: a newly formed edge has tenant 1, Default, with "
        "the factory Files share and / export, and the replay keeps it. Declare Default with state absent in "
        "qumulo_tenants, claim the factory share and export for removal, with qumulo_factory_defaults smb_files_share "
        "and nfs_root_export set to absent or by declaring them under that entry, and list each network under a tenant "
        "that stays; or set ignore_drift to rebuild with it"
    )


def test_a_gained_tenant_1_that_an_entry_renames_is_named_by_its_new_name(fake_api, run_module):
    expect_edge(fake_api(), tenants=(ENG,), shares=(), exports=(), network=SPARE_ONLY)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Corp", "previous_name": "Default", "networks": []}, ENG_LISTS_SPARE]})

    assert result["drift"] == [{"area": "tenants", "name": "Corp", "declared_absent": False, "added": True}]
    assert result["msg"].startswith(
        "the rebuilt edge would gain tenant Corp, which this edge lacks: a newly formed edge has tenant 1, Default, with the "
        "factory Files share and / export, and the replay renames it to Corp and keeps it. Drop qumulo_tenants' entry for "
        "Corp, or its previous_name, and declare Default with state absent"
    )


def test_an_edge_without_tenant_1_passes_once_the_inventory_declares_default_absent(fake_api, run_module):
    expect_edge(fake_api(), tenants=(ENG,), shares=(), exports=(), network=SPARE_ONLY)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            # Declaring networks lists every network, so eng lists the one the edge holds in no tenant (issue #354).
            "tenants": [{"name": "Default", "state": "absent"}, {"name": "eng", "networks": [{"id": 2, "name": "spare", "type": "DHCP"}]}],
            "factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"},
        },
    )

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_default_declared_absent_with_no_network_listed_is_refused_since_it_keeps_the_formed_networks(fake_api, run_module):
    # Tenant 1 holds every network of a newly formed edge, and with no network listed step 3 keeps them.
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "state": "absent"}, {"name": "eng"}],
            "factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"},
        },
    )

    assert result["failed"]
    assert result["msg"] == (
        "the replay onto the rebuilt edge would refuse the inventory: tenant Default is state: absent but holds the newly "
        "formed edge's networks, which this run keeps: no present tenant declares networks and "
        "qumulo_network.frontend_networks is unset, so the run sends no network document. Declare networks under every "
        "present tenant, or set qumulo_network.frontend_networks, listing each network under a tenant that stays."
    )


def test_a_tenant_lost_and_a_tenant_gained_are_both_in_one_message(fake_api, run_module):
    expect_edge(fake_api(), tenants=(ENG, tenant(3, "finance")), shares=(), exports=(), network=SPARE_ONLY)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [ENG_LISTS_SPARE]})

    assert result["drift"] == [
        {"area": "tenants", "name": "finance", "declared_absent": False},
        {"area": "tenants", "name": "Default", "declared_absent": False, "added": True},
    ]
    assert result["msg"].startswith("the edge holds state its inventory does not declare, which a rebuild would lose: tenants 'finance'.")
    assert ". the rebuilt edge would gain tenant Default, which this edge lacks:" in result["msg"]


def test_ignore_drift_rebuilds_an_edge_without_tenant_1_with_default(fake_api, run_module):
    expect_edge(fake_api(), tenants=(ENG,), shares=(), exports=(), network=SPARE_ONLY)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [ENG_LISTS_SPARE], "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == [{"area": "tenants", "name": "Default", "declared_absent": False, "added": True}]


# Replication relationships the inventory declares (spec 011, User Story 3, scenario 8)

REPLICA = {"side": "target", "peer_host": "hub01", "peer_cluster_uuid": HUB_UUID, "source_path": "/src", "target_path": "/replica"}
SOURCE = {"side": "source", "peer_host": "dr01", "peer_cluster_uuid": HUB_UUID, "source_path": "/projects", "target_path": "/dr/projects"}
# The UUID a peer had before it was rebuilt, which its host's qumulo_previous_cluster_uuids holds.
OLD_PEER_UUID = "00000000-0000-4000-8000-0000000000aa"


def replica(state="ESTABLISHED", **extra):
    return target_status("7", target="/replica", state=state, **extra)


def hub_source(state="ESTABLISHED", rid="7"):
    """The hub's own record of the replica's relationship, as replication_info returns it."""
    record = source_status(rid, target="/replica", target_uuid=CLUSTER_ID, state=state, recovery_point="2026-11-01T10:00:00Z")
    return describe_source({**record, "source_cluster_uuid": HUB_UUID})


def dr_target(state="ESTABLISHED", rid="12", recovery_point="2026-11-01T09:00:00Z"):
    """dr01's own record of the edge's /projects relationship, as replication_info returns it."""
    record = target_status(rid, source="/projects", target="/dr/projects", state=state, recovery_point=recovery_point or "")
    return describe_target({**record, "source_cluster_uuid": CLUSTER_ID, "target_cluster_uuid": HUB_UUID})


def details(result, area):
    return [entry["detail"] for entry in result["unreplayable"] if entry["area"] == area]


def test_the_preflight_reads_the_status_routes_and_lists_each_relationship_for_the_record(fake_api, run_module):
    expect_edge(fake_api(), target=(replica(),), local={"/": [child("replica", files=5)]}, snapshots=[snapshot("2", "7")])

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**REPLICA, "peer_relationships": [hub_source()]}]})

    assert not result.get("failed"), result["msg"]
    assert result["unreplayable"] == []
    [relationship] = result["replication"]
    assert {key: value for key, value in relationship.items() if key != "detail"} == {
        "id": "7",
        "side": "target",
        "peer_cluster_uuid": HUB_UUID,
        "source_path": "/src",
        "target_path": "/replica",
        "state": "ESTABLISHED",
        "outcome": "replayable",
        "peer": {"state": "ESTABLISHED", "recovery_point": "2026-11-01T10:00:00Z", "error_from_last_job": None},
    }
    assert "hub01" in relationship["detail"]


def test_a_replayable_replica_and_its_own_snapshot_are_not_local_data_but_other_snapshots_are(fake_api, run_module):
    snapshots = [snapshot("2", "7"), snapshot("3"), snapshot("4", "7", "9")]
    expect_edge(fake_api(), target=(replica(),), local={"/": [child("replica", files=5)]}, snapshots=snapshots)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**REPLICA, "peer_relationships": [hub_source()]}]})

    assert result["unreplayable"] == [{"area": "local_data", "detail": "snapshots: 2 snapshots, id 3 '3_replication' of /dst and id 4 '4_replication' of /dst"}]


def test_a_replayable_replica_below_the_root_is_not_local_data_but_its_sibling_is(fake_api, run_module):
    expect_edge(
        fake_api(),
        target=(target_status("7", target="/data/replica"),),
        local={"/": [child("data", files=7)], "/data": [child("replica", files=5), child("other", files=2)]},
    )
    declared = {**REPLICA, "target_path": "/data/replica", "peer_relationships": [hub_source()]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    assert result["unreplayable"] == [{"area": "local_data", "detail": "files: /data/other holds 2 files"}]


def test_a_failed_over_replica_below_the_root_is_local_data_with_its_sibling(fake_api, run_module):
    expect_edge(
        fake_api(),
        target=(target_status("7", target="/data/replica", state="DISCONNECTED", read_only=False),),
        local={"/": [child("data", files=7)], "/data": [child("replica", files=5), child("other", files=2)]},
    )
    declared = {**REPLICA, "target_path": "/data/replica", "peer_relationships": [hub_source()]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    replica_detail, other_detail = details(result, "local_data")
    assert replica_detail.startswith("files: /data/replica holds 5 files, ")
    assert "DISCONNECTED" in replica_detail
    assert other_detail == "files: /data/other holds 2 files"


@pytest.mark.parametrize(
    ("record", "peers", "names"),
    [
        (replica("DISCONNECTED", read_only=False), [hub_source()], ["DISCONNECTED", "writable", "hub01's record is ESTABLISHED"]),
        (replica(read_only=False), [hub_source()], ["ESTABLISHED", "writable", "hub01's record is ESTABLISHED"]),
        (replica("AWAITING_AUTHORIZATION"), [hub_source("AWAITING_AUTHORIZATION")], ["AWAITING_AUTHORIZATION", "hub01's record is AWAITING_AUTHORIZATION"]),
        (replica("ENDED", read_only=False), [], ["ENDED", "writable", "hub01 holds no record"]),
        (replica(), [hub_source("ENDED")], ["hub01's record is ENDED"]),
        (replica(), [hub_source("DISCONNECTED")], ["hub01's record is DISCONNECTED"]),
        (replica(), [hub_source(rid="8")], ["hub01 holds no record"]),
        (replica(), None, ["hub01 did not answer"]),
    ],
    ids=["failed-over", "made-writable", "pending", "ended", "source-ended", "source-failed-over", "source-another-id", "source-unread"],
)
def test_a_declared_replica_in_any_other_state_is_local_data_naming_both_states(fake_api, run_module, record, peers, names):
    expect_edge(fake_api(), target=(record,), local={"/": [child("replica", files=2)]}, snapshots=[snapshot("2", "7")])

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**REPLICA, "peer_relationships": peers}]})

    assert result["failed"]
    [relationship] = result["replication"]
    assert (relationship["outcome"], relationship["state"]) == ("local_data", record["state"])
    files, snapshots = details(result, "local_data")
    assert files.startswith("files: /replica holds 2 files, ")
    assert [name for name in names if name not in files] == []
    assert snapshots == "snapshots: 1 snapshot, id 2 '2_replication' of /dst"


def test_a_declared_replica_the_replay_cannot_rebuild_is_listed_even_when_it_holds_nothing(fake_api, run_module):
    expect_edge(fake_api(), target=(replica("ENDED"),), local={"/": [child("replica")]})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**REPLICA, "peer_relationships": []}]})

    [files] = details(result, "local_data")
    assert files.startswith("files: /replica holds 0 files, ")
    assert "ENDED" in files


def test_local_data_acknowledged_lets_a_replica_the_replay_cannot_rebuild_go(fake_api, run_module):
    expect_edge(fake_api(), target=(replica("DISCONNECTED", read_only=False),), local={"/": [child("replica", files=2)]})

    result = run_module(
        edge_rebuild_preflight, {**CONNECTION, "acknowledge": ["local_data"], "replication_declared": [{**REPLICA, "peer_relationships": [hub_source()]}]}
    )

    assert not result.get("failed"), result["msg"]
    assert result["acknowledged"] == ["local_data"]


def test_a_declared_source_is_held_with_its_replica_and_its_source_directory_stays_local_data(fake_api, run_module):
    record = source_status("12", source="/projects", target="/dr/projects")
    expect_edge(fake_api(), source=(record,), local={"/": [child("projects", files=3)]}, snapshots=[snapshot("5", "12")])

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**SOURCE, "peer_relationships": [dr_target()]}]})

    assert result["unreplayable"] == [{"area": "local_data", "detail": "files: /projects holds 3 files"}]
    [relationship] = result["replication"]
    assert relationship["outcome"] == "held"
    assert relationship["peer"] == {"state": "ESTABLISHED", "recovery_point": "2026-11-01T09:00:00Z", "error_from_last_job": None}
    assert "2026-11-01T09:00:00Z" in relationship["detail"]


@pytest.mark.parametrize(
    ("peers", "why"),
    [([dr_target("ENDED", recovery_point=None)], "ENDED"), ([], "holds no record"), (None, "did not answer")],
    ids=["ended", "missing", "unread"],
)
def test_a_declared_source_whose_target_holds_no_live_replica_says_there_may_be_none_and_its_snapshots_count(fake_api, run_module, peers, why):
    expect_edge(fake_api(), source=(source_status("12", source="/projects", target="/dr/projects"),), snapshots=[snapshot("5", "12")])

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**SOURCE, "peer_relationships": peers}]})

    [relationship] = result["replication"]
    assert relationship["outcome"] == "held"
    assert "there may be none to restore from" in relationship["detail"]
    assert why in relationship["detail"]
    # The snapshot may hold the only copy left of the source's data.
    assert result["unreplayable"] == [{"area": "local_data", "detail": "snapshots: 1 snapshot, id 5 '5_replication' of /dst"}]


@pytest.mark.parametrize("state", ["ENDED", "AWAITING_AUTHORIZATION"])
def test_a_declared_source_whose_record_is_ended_or_pending_needs_replication_acknowledged(fake_api, run_module, state):
    expect_edge(fake_api(), source=(source_status("12", source="/projects", target="/dr/projects", state=state),))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**SOURCE, "peer_relationships": []}]})

    assert result["failed"]
    [relationship] = result["replication"]
    assert (relationship["outcome"], relationship["state"]) == ("unreplayable", state)
    [detail] = details(result, "replication")
    assert "source relationship 12 " in detail
    assert state in detail


def test_one_relationship_of_each_kind_is_held_and_replayable_and_only_their_own_snapshots_are_exempt(fake_api, run_module):
    expect_edge(
        fake_api(),
        source=(source_status("12", source="/projects", target="/dr/projects"),),
        target=(replica(),),
        local={"/": [child("projects", files=3), child("replica", files=5)]},
        snapshots=[snapshot("2", "7"), snapshot("5", "12"), snapshot("6", "7", "12"), snapshot("8", "7", "99")],
    )
    declared = [{**REPLICA, "peer_relationships": [hub_source()]}, {**SOURCE, "peer_relationships": [dr_target()]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": declared})

    assert result["unreplayable"] == [
        {"area": "local_data", "detail": "files: /projects holds 3 files"},
        {"area": "local_data", "detail": "snapshots: 1 snapshot, id 8 '8_replication' of /dst"},
    ]
    assert [item["outcome"] for item in result["replication"]] == ["held", "replayable"]


def test_a_declared_source_whose_target_was_rebuilt_is_matched_by_its_previous_uuid_and_may_have_no_replica(fake_api, run_module):
    record = source_status("12", source="/projects", target="/dr/projects", target_uuid=OLD_PEER_UUID)
    expect_edge(fake_api(), source=(record,), local={"/": [child("projects", files=3)]}, snapshots=[snapshot("5", "12")])
    # dr01's new cluster happens to hold a record with the same id; it is not this relationship's.
    declared = {**SOURCE, "peer_previous_cluster_uuids": [OLD_PEER_UUID.upper()], "peer_relationships": [dr_target()]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    [relationship] = result["replication"]
    assert relationship["outcome"] == "held"
    assert "peer" not in relationship
    assert OLD_PEER_UUID in relationship["detail"]
    assert "there may be none to restore from" in relationship["detail"]
    assert result["unreplayable"] == [
        {"area": "local_data", "detail": "files: /projects holds 3 files"},
        {"area": "local_data", "detail": "snapshots: 1 snapshot, id 5 '5_replication' of /dst"},
    ]


def test_a_replica_whose_source_was_rebuilt_is_the_only_copy_and_needs_local_data_and_replication(fake_api, run_module):
    expect_edge(fake_api(), target=(replica(source_uuid=OLD_PEER_UUID),), local={"/": [child("replica", files=5)]}, snapshots=[snapshot("2", "7")])
    # The hub's new cluster happens to hold an ESTABLISHED record with the same id, which would make it replayable.
    declared = {**REPLICA, "peer_previous_cluster_uuids": [OLD_PEER_UUID], "peer_relationships": [hub_source()]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    assert result["failed"]
    [relationship] = result["replication"]
    assert relationship["outcome"] == "only_copy"
    assert "peer" not in relationship
    files, snapshots = details(result, "local_data")
    assert files.startswith("files: /replica holds 5 files, ")
    assert OLD_PEER_UUID in files
    assert "only copy" in files
    assert snapshots == "snapshots: 1 snapshot, id 2 '2_replication' of /dst"
    # Rebuilding the edge ends the hold on the source's side, so replication must be acknowledged too.
    [hold] = details(result, "replication")
    assert "hub01" in hold
    assert "hold" in hold


# Spec User Story 8, scenario 13: a replica the source's restore can come back from names that restore first.
ONLY_COPY_NAME = f"target relationship 7 from {OLD_PEER_UUID}:/src into /replica"
RESTORE_TAIL = (
    ", which copies this replica back into hub01:/src and reverses the relationship, after which this rebuild finds it replayable. "
    "To give the replica up instead, acknowledge both local_data and replication."
)


def only_copy_detail(result):
    [relationship] = result["replication"]
    assert relationship["outcome"] == "only_copy"
    return relationship["detail"]


@pytest.mark.parametrize(
    ("in_edges", "restore"),
    [
        (
            True,
            (
                "ansible-playbook qumulo.cluster.edge_license_complete -i <inventory> -l hub01, once hub01's license applies, or at once if "
                "hub01 declares qumulo_capacity.license: none"
            ),
        ),
        (False, "ansible-playbook qumulo.cluster.replication_restore -i <inventory> -l hub01"),
    ],
    ids=["source_in_qumulo_edges", "any_other_source"],
)
def test_an_only_copy_replica_the_sources_restore_can_come_back_from_names_that_restore(fake_api, run_module, in_edges, restore):
    expect_edge(fake_api(), target=(replica(source_uuid=OLD_PEER_UUID),), local={"/": [child("replica", files=5)]})
    declared = {
        **REPLICA,
        "peer_previous_cluster_uuids": [OLD_PEER_UUID],
        "peer_relationships": [],
        "peer_replication_address": "203.0.113.30",
        "peer_in_edges": in_edges,
    }

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    assert result["failed"]
    detail = (
        f"the target directory of {ONLY_COPY_NAME}, which may hold the only copy of the data hub01 had before it was rebuilt. Restore hub01 "
        f"from it first: {restore}{RESTORE_TAIL}"
    )
    assert only_copy_detail(result) == detail
    assert details(result, "replication") == [detail]
    assert details(result, "local_data") == [f"files: /replica holds 5 files, {detail}"]


@pytest.mark.parametrize(
    ("record", "address"),
    [
        ({"state": "DISCONNECTED", "read_only": False}, "203.0.113.30"),
        ({"read_only": False}, "203.0.113.30"),
        ({"recovery_point": None}, "203.0.113.30"),
        ({}, "hub01.example.com"),
        ({}, None),
    ],
    ids=["failed_over", "writable", "no_recovery_point", "address_a_name", "no_address"],
)
def test_an_only_copy_replica_that_does_not_allow_a_restore_keeps_rs_text(fake_api, run_module, record, address):
    expect_edge(fake_api(), target=(replica(source_uuid=OLD_PEER_UUID, **record),), local={"/": [child("replica", files=5)]})
    declared = {**REPLICA, "peer_previous_cluster_uuids": [OLD_PEER_UUID], "peer_relationships": [], "peer_in_edges": True}
    if address is not None:
        declared["peer_replication_address"] = address

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    assert only_copy_detail(result) == (
        f"the target directory of {ONLY_COPY_NAME}, which may hold the only copy of the data hub01 had before: hub01 was rebuilt since, "
        f"and the record names its previous UUID {OLD_PEER_UUID}. The edge's record is the hold on hub01's side; rebuilding the edge ends "
        "it, and the second pass then creates the relationship from hub01's source directory as it is"
    )


@pytest.mark.parametrize(
    ("acknowledge", "refused"),
    [(["local_data"], ["replication"]), (["replication"], ["local_data"]), (["local_data", "replication"], [])],
    ids=["local-data-alone", "replication-alone", "both"],
)
def test_a_replica_whose_source_was_rebuilt_goes_only_with_both_acknowledged(fake_api, run_module, acknowledge, refused):
    expect_edge(fake_api(), target=(replica(source_uuid=OLD_PEER_UUID),), local={"/": [child("replica", files=5)]})
    declared = {**REPLICA, "peer_previous_cluster_uuids": [OLD_PEER_UUID], "peer_relationships": []}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "acknowledge": acknowledge, "replication_declared": [declared]})

    assert bool(result.get("failed")) == bool(refused)
    assert result["acknowledged"] == sorted(acknowledge)
    if refused:
        [area] = refused
        assert result["msg"].startswith(f"the edge holds state the replay cannot create again: {area} (")


def test_the_current_uuid_wins_over_a_previous_one_when_two_entries_share_a_key(fake_api, run_module):
    expect_edge(fake_api(), source=(source_status("12", source="/projects", target="/dr/projects"),))
    # dr02's host_vars were copied from dr01's, previous UUIDs and all.
    copied = {**SOURCE, "peer_host": "dr02", "peer_cluster_uuid": OLD_PEER_UUID, "peer_previous_cluster_uuids": [HUB_UUID], "peer_relationships": []}
    declared = [copied, {**SOURCE, "peer_relationships": [dr_target()]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": declared})

    [relationship] = result["replication"]
    assert relationship["outcome"] == "held"
    assert relationship["peer"]["state"] == "ESTABLISHED"
    assert "dr01" in relationship["detail"]
    assert "dr02" not in relationship["detail"]


@pytest.mark.parametrize(
    ("live", "declared", "host"),
    [
        ({"source": (source_status("12", source="/projects", target="/dr/projects", target_uuid=OLD_PEER_UUID),)}, SOURCE, "dr01"),
        ({"target": (replica(source_uuid=OLD_PEER_UUID),)}, REPLICA, "hub01"),
    ],
    ids=["source", "target"],
)
def test_a_declared_relationship_whose_peer_inventory_lacks_the_uuid_says_to_apply_the_peers_patch(fake_api, run_module, live, declared, host):
    expect_edge(fake_api(), **live)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**declared, "peer_relationships": []}]})

    [relationship] = result["replication"]
    assert relationship["outcome"] == "unreplayable"
    [detail] = details(result, "replication")
    assert [token for token in (host, OLD_PEER_UUID, "host_vars_patch") if token not in detail] == []


@pytest.mark.parametrize(("live", "rid"), [({"source": ("r1",)}, "r1"), ({"target": ("r2",)}, "r2")], ids=["source", "target"])
def test_an_undeclared_relationship_needs_replication_listed_by_its_id_peer_and_paths(fake_api, run_module, live, rid):
    expect_edge(fake_api(), **live)

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["failed"]
    [detail] = details(result, "replication")
    assert [token for token in (f" {rid} ", HUB_UUID, "/src", "/dst") if token not in detail] == []
    assert [item["outcome"] for item in result["replication"]] == ["unreplayable"]


@pytest.mark.parametrize(
    "declared",
    [
        {**REPLICA, "target_path": "/elsewhere"},
        {**REPLICA, "source_path": "/other"},
        {**REPLICA, "peer_cluster_uuid": "00000000-0000-4000-8000-000000000009"},
        {**REPLICA, "side": "source"},
    ],
    ids=["another-target-path", "another-source-path", "another-peer", "the-other-side"],
)
def test_a_relationship_no_entry_declares_needs_replication_acknowledged(fake_api, run_module, declared):
    expect_edge(fake_api(), target=(replica(),), local={"/": [child("replica", files=1)]}, snapshots=[snapshot("2", "7")])

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [{**declared, "peer_relationships": [hub_source()]}]})

    [detail] = details(result, "replication")
    assert "target relationship 7 " in detail
    assert details(result, "local_data") == ["files: /replica holds 1 file", "snapshots: 1 snapshot, id 2 '2_replication' of /dst"]
    assert [item["outcome"] for item in result["replication"]] == ["unreplayable"]


def test_declared_paths_and_uuids_compare_as_the_server_reports_them(fake_api, run_module):
    expect_edge(fake_api(), target=(replica(source_uuid=HUB_UUID.upper()),), local={"/": [child("replica", files=1)]})
    declared = {**REPLICA, "peer_cluster_uuid": HUB_UUID.upper(), "source_path": "/src/", "target_path": "/replica/", "peer_relationships": [hub_source()]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "replication_declared": [declared]})

    assert not result.get("failed"), result["msg"]
    assert [item["outcome"] for item in result["replication"]] == ["replayable"]


# A host-managed edge forms again with no frontend network, and the replay first writes every network the inventory
# lists, all in tenant 1, so that step 2 does not refuse the second tenant's create with message 1 after the destroy
# (issues #294, #306). An inventory that lists none leaves that pass nothing to write, which the preflight refuses
# whatever ignore_drift says.
HOSTED = {"managed_interfaces": None, "frontend_networks": [{"id": 0, "name": "Default", "addresses": {"type": "HOST", "host_addresses": {}}}]}
HOSTED_TENANTS = (tenant(1, "it-one", networks=[0]), tenant(2, "it-second"))
HOST0 = {"id": 0, "name": "Default", "type": "HOST"}
NO_NETWORK_OPENING = (
    "the replay would create tenant it-second on the newly formed edge, which like this edge is host-managed and forms "
    "with no frontend network, but the inventory lists no network for a tenant that stays, so the baseline's step 2 "
    "would refuse the create after the destroy. "
)
FIRST_NETWORK = NO_NETWORK_OPENING + "List the edge's HOST network under a tenant in qumulo_tenants, or in qumulo_network.frontend_networks"
FORMED_EDGE = ([{"id": 1, "name": "Default"}], {"managed_interfaces": None, "frontend_networks": []})
# The play reaches the edge on the host's own address, which step 2 places on a HOST network only by the network status.
PLAY_ADDRESS = "192.0.2.11"
AT_ADDRESS = {**CONNECTION, "api_host": PLAY_ADDRESS}


def network_status(*host_networks, host_addresses=(PLAY_ADDRESS,)):
    """/v3/network/status for one node whose one frontend device carries the HOST networks given and the host's addresses."""
    entries = [{"network_id": network_id, "assigned_by": "HOST", "netmask": "", "address": "", "floating_addresses": []} for network_id in host_networks]
    details = {"host_routable_ip_addresses": list(host_addresses), "qumulo_ip_addresses": entries, "use_for": "FRONTEND_AND_BACKEND"}
    return [{"node_id": 1, "node_name": "node1", "network_statuses": {}, "devices": [{"name": "eth0", "network_details": details}]}]


@pytest.mark.parametrize(
    ("tenants", "network"),
    [
        pytest.param([{"name": "it-one", "previous_name": "Default"}, {"name": "it-second"}], None, id="no networks listed"),
        pytest.param([{"name": "it-one", "previous_name": "Default", "networks": []}, {"name": "it-second", "networks": []}], None, id="none for any tenant"),
    ],
)
@pytest.mark.parametrize("ignore_drift", [False, True], ids=["", "ignoring drift"])
def test_a_host_managed_edge_whose_replay_creates_a_tenant_needs_a_network_listed(fake_api, run_module, tenants, network, ignore_drift):
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True, "ignore_drift": ignore_drift})

    assert result["failed"]
    # Last, after any drift, which ignore_drift waives and this does not.
    assert result["msg"].endswith(FIRST_NETWORK)
    if ignore_drift:
        assert result["msg"] == FIRST_NETWORK


@pytest.mark.parametrize(
    ("tenants", "network"),
    [
        pytest.param([{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}], None, id="under tenant 1"),
        pytest.param(
            [{"name": "it-one", "previous_name": "Default", "networks": []}, {"name": "it-second", "networks": [HOST0]}], None, id="under the second tenant"
        ),
        pytest.param(
            [{"name": "it-one", "previous_name": "Default"}, {"name": "it-second"}],
            {"frontend_networks": [{**HOST0, "tenant": "it-second"}]},
            id="flat for the second tenant",
        ),
    ],
)
def test_a_host_managed_edge_whose_inventory_lists_its_network_anywhere_passes(fake_api, run_module, tenants, network):
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True, "ignore_drift": True})

    assert "forms with no frontend network" not in result.get("msg", ""), result["msg"]


@pytest.mark.parametrize(
    ("network", "tenants", "edge"),
    [
        pytest.param(DHCP, [{"name": "Default"}, {"name": "eng"}], (DEFAULT_TENANT, ENG), id="managed networking"),
        pytest.param(HOSTED, [{"name": "it-one", "previous_name": "Default"}], (tenant(1, "it-one", networks=[0]),), id="no tenant to create"),
    ],
)
def test_no_network_for_tenant_1_is_needed_on_managed_networking_or_without_a_create(fake_api, run_module, network, tenants, edge):
    """ignore_drift waives the drift of a network the rebuilt edge lacks, which the drift tests cover."""
    expect_edge(fake_api(), tenants=edge, network=network)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]


FLAT0 = {"frontend_networks": [HOST0]}
ABSENT_FACTORY = {"smb_files_share": "absent", "nfs_root_export": "absent"}


@pytest.mark.parametrize(
    ("tenants", "network"),
    [
        pytest.param([{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}], None, id="under tenant 1"),
        pytest.param([{"name": "it-one", "previous_name": "Default"}, {"name": "it-second"}], None, id="no networks listed"),
        pytest.param([{"name": "it-second", "networks": []}], FLAT0, id="tenant 1 undeclared, the network flat with no tenant"),
        pytest.param(
            [{"name": "it-second", "networks": []}], {"frontend_networks": [{**HOST0, "tenant": "Default"}]}, id="tenant 1 undeclared, tenant Default"
        ),
        pytest.param(
            [{"name": "it-one", "previous_name": "Default"}, {"name": "it-second"}],
            {"frontend_networks": [{**HOST0, "tenant": "it-second"}]},
            id="the network flat for the second tenant",
        ),
        pytest.param([{"name": "Default", "state": "absent"}, {"name": "it-second", "networks": [HOST0]}], None, id="tenant 1 absent"),
        pytest.param(
            [{"name": "it-one", "previous_name": "Default", "networks": []}, {"name": "it-second", "networks": []}], None, id="no network for any tenant"
        ),
    ],
)
def test_the_preflight_refuses_exactly_where_the_replay_would_run_no_tenant_1_pass(fake_api, run_module, tenants, network):
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True, "ignore_drift": True, "factory_defaults": ABSENT_FACTORY},
    )

    refused = "forms with no frontend network, but " in result.get("msg", "")
    assert refused == (tenancy_first_pass(tenants, *FORMED_EDGE, network) == {}), result.get("msg")


def test_a_host_managed_edge_s_network_without_a_tenant_passes_on_a_replay_of_two_tenants(fake_api, run_module):
    """The tenant 1 pass writes the HOST network, which the edge forms without, before the replay's step 2 runs.

    Today the pass writes every listed network with no tenant, so on host-managed networking the refusal of a new network
    with no tenant cannot fire; this pins that the networks the pass writes count as the formed edge's."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))
    tenants = [{"name": "it-one", "previous_name": "Default", "networks": []}, {"name": "it-second", "networks": []}]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network": FLAT0, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_network_no_tenant_holds_that_the_formed_edge_lacks_is_drift_on_a_replay_of_one_tenant(fake_api, run_module):
    """With one tenant at step 3 nothing refuses the new network, and step 3 puts it in that tenant."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]),), network=TWO_NETWORKS)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]}],
            "network": {"frontend_networks": [{"id": 2, "name": "eng-net", "type": "DHCP"}]},
            "network_declared": True,
        },
    )

    assert result["drift"] == [{"area": "tenant_networks", "tenant": "Default", "name": "2 (eng-net)", "declared_absent": False, "added": True}]
    assert result["msg"] == (
        "the rebuilt edge would put network 2 (eng-net), which this edge holds in no tenant, in tenant Default: the inventory "
        "lists it with no tenant, and the replay leaves such a network in tenant 1, Default. Name its tenant with tenant, or "
        "list it under its tenant in qumulo_tenants; or set ignore_drift to rebuild with it there"
    )


def test_two_networks_no_tenant_holds_are_drift_in_one_reason_on_a_replay_of_one_tenant(fake_api, run_module):
    network = {"managed_interfaces": None, "frontend_networks": [dhcp(1, "Default"), dhcp(2, "a"), dhcp(3, "b")]}
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[1]),), network=network)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP"}]}],
            "network": {"frontend_networks": [{"id": 2, "name": "a", "type": "DHCP"}, {"id": 3, "name": "b", "type": "DHCP"}]},
            "network_declared": True,
        },
    )

    assert [entry["name"] for entry in result["drift"]] == ["2 (a)", "3 (b)"]
    assert result["msg"].startswith(
        "the rebuilt edge would put network 2 (a) and network 3 (b), which this edge holds in no tenant, in tenant Default: "
        "the inventory lists them with no tenant, and the replay leaves such a network in tenant 1, Default. Name each one's "
        "tenant with tenant, or list them under each one's tenant in qumulo_tenants"
    )


def test_network_1_that_no_tenant_holds_is_drift_when_the_inventory_lists_no_network(fake_api, run_module):
    """With no network listed the replay keeps the formed edge's network 1, in tenant 1."""
    expect_edge(fake_api(), tenants=(tenant(1, "Default"),))

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert result["drift"] == [{"area": "tenant_networks", "tenant": "Default", "name": "1 (Default)", "declared_absent": False, "added": True}]
    assert result["msg"] == (
        "the rebuilt edge would put network 1 (Default), which this edge holds in no tenant, in tenant Default: the inventory "
        "lists no network, so the replay keeps the newly formed edge's network 1 in tenant 1, Default. List it under its "
        "tenant in qumulo_tenants, or in qumulo_network.frontend_networks with tenant, with every other network the edge "
        "holds; or set ignore_drift to rebuild with it there"
    )


def test_a_host_managed_edge_s_network_that_no_tenant_holds_is_drift_for_the_tenant_1_the_pass_puts_it_in(fake_api, run_module):
    """Issue #327: the tenant 1 pass writes the flat network into tenant 1, where the old edge held it in none."""
    expect_edge(fake_api(), tenants=(tenant(1, "it-one"), tenant(2, "it-second")), network=HOSTED)
    tenants = [{"name": "it-one", "previous_name": "Default", "networks": []}, {"name": "it-second", "networks": []}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": FLAT0, "network_declared": True})

    assert result["failed"]
    assert result["drift"] == [{"area": "tenant_networks", "tenant": "it-one", "name": "0 (Default)", "declared_absent": False, "added": True}]
    assert result["msg"].startswith("the rebuilt edge would put network 0 (Default), which this edge holds in no tenant, in tenant it-one")


def test_tenant_1_declared_absent_rebuilds_with_the_formed_default_holding_the_networks_until_the_baseline_binds_them(fake_api, run_module):
    """Step 3 moves network 0 into it-one, so it-one keeps the play's connection with REST on."""
    tenants = [{"name": "Default", "state": "absent"}, {"name": "it-one", "networks": [HOST0], "rest_api_enabled": True}, {"name": "it-second", "networks": []}]
    fake = fake_api()
    expect_edge(fake, tenants=(tenant(2, "it-one", networks=[0]), tenant(3, "it-second")), network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "factory_defaults": ABSENT_FACTORY, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []
    assert tenancy_first_pass(tenants, *FORMED_EDGE) == {"tenants": [{"name": "Default"}], "network": {"frontend_networks": [HOST0]}}


def test_the_rename_an_edge_without_tenant_1_is_told_to_make_passes_and_runs_the_pass(fake_api, run_module):
    tenants = [{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}]
    fake = fake_api()
    expect_edge(fake, tenants=(tenant(2, "it-one", networks=[0]), tenant(3, "it-second")), network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "factory_defaults": ABSENT_FACTORY, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []
    assert tenancy_first_pass(tenants, *FORMED_EDGE) == {"tenants": [{"name": "it-one", "previous_name": "Default"}], "network": {"frontend_networks": [HOST0]}}


def test_an_edge_without_tenant_1_passes_with_the_inventory_capture_writes_of_it(fake_api, run_module):
    """Issue #287: capture_info writes Default absent and the factory share and export absent, which the replay applies."""
    expect_edge(fake_api(), tenants=(ENG_WITHOUT_TENANT_1,), shares=(), exports=(), network=WITHOUT_TENANT_1)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **captured_inventory(WITHOUT_TENANT_1_CAPTURE)})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def captured_inventory(captured):
    """The preflight's options from a capture's host_vars, as predestroy.yml passes the inventory's."""
    return {
        "tenants": captured["qumulo_tenants"],
        "smb_shares": captured["qumulo_smb_shares"],
        "nfs_exports": captured["qumulo_nfs_exports"],
        "factory_defaults": captured["qumulo_factory_defaults"],
        "network": captured["qumulo_network"],
        "network_declared": True,
    }


def test_an_edge_whose_other_tenant_is_named_default_passes_with_the_inventory_capture_writes_of_it(fake_api, run_module):
    """The newly formed edge's Default becomes that tenant, without the factory share and export."""
    expect_edge(fake_api(), tenants=(NAMED_DEFAULT, NAMED_ENG), shares=(), exports=(), network=NAMED_DEFAULT_DOCUMENT)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **captured_inventory(NAMED_DEFAULT_CAPTURE)})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_an_edge_without_tenant_1_beside_a_network_no_tenant_holds_is_refused_before_the_destroy(fake_api, run_module):
    """The rebuilt edge would hold Default beside eng, and step 2 refuses the new network without a tenant; with Default
    absent the replay refuses it here instead, with the remedy, and ignore_drift does not waive it."""
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **captured_inventory(WITH_SPARE_CAPTURE), "ignore_drift": True})

    assert result["failed"]
    assert "tenant Default is state: absent but holds network 2" in result["msg"]
    assert "Give the network a tenant that stays" in result["msg"]


def test_claims_under_the_absent_default_entry_do_not_reach_the_renamed_tenant_1():
    # Why an inventory that renames tenant 1 claims the factory share and export in qumulo_factory_defaults: once tenant 1
    # is renamed, a claim under the absent Default entry names a tenant the replay no longer holds, and removes nothing.
    tenants = [
        {"name": "Default", "state": "absent", "smb_shares": [{"share_name": "Files"}], "nfs_exports": [{"export_path": "/"}]},
        {"name": "it-one", "previous_name": "Default", "networks": [HOST0]},
        {"name": "it-second", "networks": []},
    ]

    built = replay(tenants, [], [], {})

    assert built.findings.refusals == []
    assert (built.smb.removals, built.nfs.removals) == ([], [])


# A host-managed edge without tenant 1: Default declared absent, as an inventory written by hand may declare it, and the
# rename, which capture_info writes of such an edge, both pass.
HOSTED_ENG = tenant(2, "eng", networks=[0])
HOSTED_WITHOUT_TENANT_1 = {
    "managed_interfaces": None,
    "frontend_networks": [{"id": 0, "name": "eng", "tenant_id": 2, "addresses": {"type": "HOST", "host_addresses": {}}}],
}
HOST_ENG = {"id": 0, "name": "eng", "type": "HOST"}
HOSTED_ABSENT = {
    **WITHOUT_TENANT_1_CAPTURE,
    "qumulo_tenants": [
        {"name": "Default", "state": "absent"},
        {"name": "eng", "networks": [HOST_ENG], "smb_settings": "inherit", "nfs_settings": "inherit", "rest_api_enabled": True},
    ],
    "qumulo_network": {"frontend_networks": []},
}


def test_default_absent_on_a_host_managed_edge_without_tenant_1_passes(fake_api, run_module):
    """Once the baseline deletes Default, eng is the only tenant, so it keeps the play's connection with REST on."""
    fake = fake_api()
    expect_edge(fake, tenants=(HOSTED_ENG,), shares=(), exports=(), network=HOSTED_WITHOUT_TENANT_1)
    fake.expect("GET", "/v3/network/status", response=network_status(0))

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, **captured_inventory(HOSTED_ABSENT)})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_a_host_managed_edge_without_tenant_1_passes_with_the_inventory_capture_writes_of_it(fake_api, run_module):
    expect_edge(fake_api(), tenants=(HOSTED_ENG,), shares=(), exports=(), network=HOSTED_WITHOUT_TENANT_1)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **captured_inventory(HOSTED_WITHOUT_TENANT_1_CAPTURE)})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


# Step 2's host-managed check of each tenant network, which the newly formed edge, host-managed as this one is, would
# otherwise make only after the destroy.
@pytest.mark.parametrize(
    ("listed", "refused"),
    [
        pytest.param(
            {**HOST0, "vlan_id": 10},
            "network 0 of tenant it-one has vlan_id 10, but the host manages this cluster's networking, so a tenant network takes no VLAN. Remove vlan_id.",
            id="vlan",
        ),
        pytest.param(
            {"id": 0, "name": "Default", "type": "STATIC", "netmask": "255.255.255.0", "ip_ranges": ["192.0.2.11-14"]},
            "network 0 of tenant it-one is STATIC, but the host manages this cluster's networking, so a tenant network is HOST. Give it type: HOST.",
            id="static",
        ),
    ],
)
@pytest.mark.parametrize("ignore_drift", [False, True], ids=["", "ignoring drift"])
def test_a_tenant_network_a_host_managed_edge_cannot_take_is_refused_before_the_destroy(fake_api, run_module, listed, refused, ignore_drift):
    fake_api().expect("GET", "/v3/network", response=HOSTED, etag='"n1"')

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "it-one", "previous_name": "Default", "networks": [listed]}, {"name": "it-second", "networks": []}],
            "network_declared": True,
            "ignore_drift": ignore_drift,
        },
    )

    assert result["failed"]
    assert result["msg"] == "the replay onto the rebuilt edge would refuse the inventory: " + refused


def test_the_host_managed_check_waits_for_the_replay_when_the_inventory_declares_managed_interfaces(fake_api, run_module):
    """The tenant 1 pass writes the declared interfaces, after which the baseline's step 2 makes no host-managed check."""
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)
    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "it-one", "previous_name": "Default", "networks": [{**HOST0, "vlan_id": 10}]}, {"name": "it-second", "networks": []}],
            "network": {"managed_interfaces": INTERFACES},
            "network_declared": True,
            "ignore_drift": True,
        },
    )

    assert "the host manages" not in result.get("msg", ""), result["msg"]


INTERFACES = {"frontend_bond_config": {"interface_name": "bond0", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [0]}}


def test_declared_interfaces_no_pass_writes_leave_the_host_managed_check_before_the_destroy(fake_api, run_module):
    """With no tenant to create there is no pass, so the baseline's step 2 judges the formed, host-managed edge."""
    fake_api().expect("GET", "/v3/network", response=HOSTED, etag='"n1"')

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "it-one", "previous_name": "Default", "networks": [{**HOST0, "vlan_id": 10}]}],
            "network": {"managed_interfaces": INTERFACES},
            "network_declared": True,
        },
    )

    assert result["failed"]
    assert "network 0 of tenant it-one has vlan_id 10, but the host manages this cluster's networking" in result["msg"]


def test_declared_interfaces_do_not_lift_the_refusal_of_an_inventory_listing_no_network(fake_api, run_module):
    """No pass runs, so nothing writes the interfaces before the create."""
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "it-one", "previous_name": "Default", "networks": []}, {"name": "it-second", "networks": []}],
            "network": {"managed_interfaces": INTERFACES},
            "network_declared": True,
            "ignore_drift": True,
        },
    )

    assert result["failed"]
    assert result["msg"] == FIRST_NETWORK


# With two or more networks in tenant 1 after the pass, the baseline's step 2 cannot tell from the HOST networks which
# one the play reaches the edge on, so it needs qumulo_management_network. The pass writes two when tenant 1 holds two,
# or when tenant 1 holds none and the inventory lists two.
HOST1 = {"id": 1, "name": "second", "type": "HOST"}
TWO_HOSTED = [{"name": "it-one", "previous_name": "Default", "networks": [HOST0, HOST1]}, {"name": "it-second", "networks": []}]
# A second tenant with its own HOST network beside tenant 1's: the pass writes tenant 1's alone, and step 3 adds the other.
OWN_HOSTS = [{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": [HOST1]}]


@pytest.mark.parametrize("management", [None, [0]], ids=["unset", "tenant 1's"])
def test_a_second_tenant_with_its_own_host_network_needs_no_management_network(fake_api, run_module, management):
    """The pass writes tenant 1's network alone, which step 2 places the play's address on, for a play on tenant 1's
    network: by this edge's network status, when the variable is unset."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)
    if management is None:
        fake.expect("GET", "/v3/network/status", response=network_status(0, 1))
    else:  # read where it may tell the declared network from the one this edge's switches put the play on
        fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": OWN_HOSTS, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == management
    # Unset, neither the status nor the switches, all on, tell network 0 from network 1 (#567).
    assert (WARNED_I in result.get("warnings", [])) == (management is None)
    assert result["unconfirmed"] == ([] if management else [WARNED_I])


def test_a_management_network_the_pass_leaves_to_step_3_is_refused(fake_api, run_module):
    """The baseline's step 2 judges the first create against the document the pass leaves, which lacks network 1 until
    step 3 adds it after the create."""
    expect_edge(fake_api(), tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": OWN_HOSTS, "network_declared": True, "ignore_drift": True, "management_network": [1]})

    assert result["failed"]
    # This edge serves REST on network 0, which the pass writes; where the controller has no route there, the `networks:
    # []` way keeps the play on network 1 (#567).
    assert result["msg"] == DECLARED_OPENING + SERVED_ROW + (
        ". Where the controller has no route to network 0, the row for this message in docs/reference/troubleshooting.md gives another way, "
        "which moves network 0 to it-second, with rest_api_enabled on, until a later run moves it back"
    )


MANAGEMENT_OPENING = (
    "the replay's tenant 1 pass would write networks 0 and 1 into tenant 1 on the newly formed edge before it creates "
    "tenant it-second, and with more than one HOST network the baseline's step 2 cannot tell which one this play reaches "
    "the edge on, nor can the preflight tell from this edge, since "
)
MANAGEMENT_CLOSING = ", so step 2 would refuse the create after the destroy. Set qumulo_management_network to the id of the network qumulo_api_host is on"


def host_network(network_id, name, tenant_id, floating=()):
    return {"id": network_id, "name": name, "tenant_id": tenant_id, "addresses": {"type": "HOST", "host_addresses": {"floating_ip_ranges": list(floating)}}}


TWO_HOSTS = {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", 1), host_network(1, "second", 2)]}
TWO_HOST_TENANTS = (tenant(1, "it-one", networks=[0]), tenant(2, "it-second", networks=[1]))


def test_the_management_network_is_inferred_from_the_network_the_play_reaches_this_edge_on(fake_api, run_module):
    """One HOST network on the old edge places the play's address; the inventory adds a second network to tenant 1, and
    lists network 0 under another name, which the rebuilt edge's host gives the same id."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))
    tenants = [{**TWO_HOSTED[0], "networks": [{**HOST0, "name": "eng"}, HOST1]}, TWO_HOSTED[1]]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == [0]


def test_a_floating_address_of_a_host_network_places_the_play_among_two(fake_api, run_module):
    fake = fake_api()
    floating = {**TWO_HOSTS, "frontend_networks": [host_network(0, "Default", 1), host_network(1, "second", 2, floating=["192.0.2.21"])]}
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=floating)
    fake.expect("GET", "/v3/network/status", response=network_status(0, 1, host_addresses=()))

    # Network 1 is listed with its floating range, which the rebuilt edge would otherwise lose (#630).
    tenants = [{**TWO_HOSTED[0], "networks": [HOST0, {**HOST1, "floating_ip_ranges": ["192.0.2.21"]}]}, TWO_HOSTED[1]]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "api_host": "192.0.2.21", "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == [1]


@pytest.mark.parametrize(
    ("document", "edge", "status", "why"),
    [
        pytest.param(
            TWO_HOSTS,
            TWO_HOST_TENANTS,
            {"response": network_status(0, 1)},
            "this edge holds HOST networks 0 and 1 and the play reaches it on the host's own address, 192.0.2.11, which the "
            "network status does not place on any one of them",
            id="two HOST networks",
        ),
        pytest.param(
            HOSTED,
            HOSTED_TENANTS,
            {"status": 500, "response": {"error_class": "net_read_error", "description": "net_read_error"}},
            "this edge does not answer its network status",
            id="status unavailable",
        ),
    ],
)
@pytest.mark.parametrize("ignore_drift", [False, True], ids=["", "ignoring drift"])
def test_a_pass_of_two_host_networks_needs_the_management_network_when_this_edge_cannot_tell(fake_api, run_module, document, edge, status, why, ignore_drift):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.expect("GET", "/v3/network/status", **status)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": TWO_HOSTED, "network_declared": True, "ignore_drift": ignore_drift})

    assert result["failed"]
    assert result["msg"].endswith(MANAGEMENT_OPENING + why + MANAGEMENT_CLOSING), result["msg"]
    assert result["management_network"] is None


@pytest.mark.parametrize(
    ("api_host", "status", "tenants", "why"),
    [
        pytest.param(
            PLAY_ADDRESS,
            {"response": network_status(host_addresses=(PLAY_ADDRESS,))},
            TWO_HOSTED,
            "this edge's network status shows network 0 served on no device",
            id="not served",
        ),
        pytest.param("unresolvable.invalid", {"response": network_status(0)}, TWO_HOSTED, "qumulo_api_host resolves to no address", id="no address"),
    ],
)
def test_the_inference_gives_up_where_step_2_could_not_trust_it(fake_api, run_module, monkeypatch, api_host, status, tenants, why):
    monkeypatch.setattr(edge_rebuild_continuity.socket, "getaddrinfo", lambda *args, **kwargs: [])
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", **status)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "api_host": api_host, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"] == MANAGEMENT_OPENING + why + MANAGEMENT_CLOSING, result["msg"]


def test_a_play_on_a_network_the_pass_does_not_write_this_edge_lacks_is_told_to_give_its_id_or_list_it_under_tenant_1(fake_api, run_module):
    """The old edge places the play on network 0, which the pass does not write: the inventory lists it under no tenant
    that stays, or renumbered. This edge holds neither network the pass writes, so no address there reaches it (#567)."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))
    tenants = [
        {"name": "it-one", "previous_name": "Default", "networks": [{"id": 5, "name": "five", "type": "HOST"}, HOST1]},
        {"name": "it-second", "networks": []},
    ]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"] == (
        "the play reaches this edge on network 0, which the replay's tenant 1 pass does not write before it creates tenant "
        "it-second, so the baseline's step 2 would refuse the create after the destroy. This edge holds neither network 1 "
        "nor network 5, which the pass writes, so this play cannot reach it there. If the inventory lists network 0 under "
        "another id, set qumulo_management_network to that id; otherwise list network 0 under it-one, which holds it on "
        "this edge"
    )


@pytest.mark.parametrize(
    ("status", "declared", "expected"),
    [
        pytest.param(
            {"status": 403, "response": {"error_class": "api_access_denied_error", "description": "denied"}},
            None,
            "this edge's network status read failed",
            id="status read error",
        ),
        pytest.param(None, [], "qumulo_management_network is declared with no network", id="declared empty"),
    ],
)
def test_a_status_read_error_and_an_empty_management_network_are_refused_before_the_destroy(fake_api, run_module, status, declared, expected):
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    if status:
        fake.expect("GET", "/v3/network/status", **status)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": TWO_HOSTED, "network_declared": True, "ignore_drift": True, "management_network": declared},
    )

    assert result["failed"]
    assert expected in result["msg"], result["msg"]
    assert "Set qumulo_management_network to the id of the network qumulo_api_host is on" in result["msg"]


@pytest.mark.parametrize(
    "status",
    [
        pytest.param({"response": network_status(0)}, id="agrees"),
        pytest.param({"status": 500, "response": {"error_class": "net_read_error", "description": "net_read_error"}}, id="status unavailable"),
    ],
)
def test_a_declared_management_network_warns_only_when_the_inference_disagrees(fake_api, run_module, status):
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", **status)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": TWO_HOSTED, "network_declared": True, "ignore_drift": True, "management_network": [0]}
    )

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == [0]
    assert not any("qumulo_management_network names" in warning for warning in result.get("warnings", []))


def test_a_declared_management_network_wins_over_the_inferred_one_with_a_warning(fake_api, run_module):
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": TWO_HOSTED, "network_declared": True, "ignore_drift": True, "management_network": [1]}
    )

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == [1]
    assert any(
        "qumulo_management_network names network 1, but the play reaches the old edge on network 0; the replay uses qumulo_management_network" in w
        for w in result["warnings"]
    ), result["warnings"]


def test_on_managed_networking_no_management_network_is_inferred(fake_api, run_module):
    """No pass runs there, and step 2 places the play's address by the networks' ranges."""
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, ENG), network=DHCP)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": [{"name": "Default"}, {"name": "eng"}], "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] is None


@pytest.mark.parametrize(
    ("tenants", "management", "writes"),
    [
        pytest.param(TWO_HOSTED, [2], "networks 0 and 1", id="two written"),
        pytest.param([{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}], [1], "network 0", id="one"),
    ],
)
def test_a_management_network_no_tenant_lists_and_this_edge_lacks_is_refused_saying_so(fake_api, run_module, tenants, management, writes):
    """Step 2 would find the play's address outside every network it judges, which it refuses after the destroy. This
    edge holds only network 0, so the named network is on neither, and the play cannot be on it (#653)."""
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(
        edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    assert result["failed"]
    assert result["msg"] == (
        f"qumulo_management_network names network {management[0]}, which the inventory lists for no tenant that stays, "
        f"and the replay's tenant 1 pass writes only {writes} before it creates tenant it-second, so the baseline's step 2 "
        "could not find the network this play reaches the edge on and would refuse the create after the destroy. This "
        f"edge does not hold network {management[0]} either, so the play does not reach it there. Set "
        "qumulo_management_network to the id the inventory gives the network qumulo_api_host is on, or leave it unset for "
        "the preflight to find that network on this edge"
    )


def test_a_management_network_no_tenant_lists_that_this_edge_holds_is_refused_with_the_unset_case_s_ways(fake_api, run_module):
    """The inventory gives this edge's network 1 no id, so naming the inventory's id for it leads nowhere; the ways through
    network 0, which the pass writes, are the ones the refusal with the variable unset offers (#653). This edge's
    switches place the play on network 1 for the unset run: network 0's tenant has REST off."""
    tenants = [{**OWN_HOSTS_ON[0]}, {**OWN_HOSTS_ON[1], "networks": []}]
    edge = (tenant(1, "it-one", networks=[0], rest_api_enabled=False), tenant(2, "it-second", networks=[1]))
    results = {}
    for management in (None, [1]):
        fake = fake_api()
        expect_edge(fake, tenants=edge, network=TWO_HOSTS)
        fake.serve("/v3/network/status", network_status(0, 1), optional=True)
        results[management is None] = run_module(
            edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management}
        )

    unset, declared = results[True], results[False]
    assert unset["msg"].startswith("the play reaches this edge on network 1, "), unset["msg"]
    assert declared["msg"].startswith(
        "qumulo_management_network names network 1, which the inventory lists for no tenant that stays, and the replay's "
        "tenant 1 pass writes only network 0 before it creates tenant it-second, so the baseline's step 2 could not find "
        "the network this play reaches the edge on and would refuse the create after the destroy. "
    ), declared["msg"]
    assert declared["msg"].split("after the destroy. ", 1)[1] == unset["msg"].split("after the destroy. ", 1)[1]
    assert "the id the inventory gives" not in declared["msg"]


# The replay runs step 2 twice where the tenant 1 pass runs: in the pass, on the edge as it forms, and in the baseline, on
# the edge as the pass leaves it, which holds only the networks the pass writes, all in tenant 1. The preflight judges
# both with tenancy_plan itself (issues #355, #366). Every tenant here has REST on unless the shape turns it off.
REST = {"rest_api_enabled": True, "web_ui_enabled": True}
ONE_WRITTEN = [{"name": "it-one", "previous_name": "Default", "networks": [HOST0], **REST}, {"name": "it-second", "networks": [], **REST}]
OWN_HOSTS_ON = [{**OWN_HOSTS[0], **REST}, {**OWN_HOSTS[1], **REST}]
TWO_WRITTEN = [{**TWO_HOSTED[0], **REST}, {**TWO_HOSTED[1], **REST}]
REST_OFF = [{**OWN_HOSTS_ON[0], "rest_api_enabled": False}, OWN_HOSTS_ON[1]]
WEB_UI_OFF = [{**OWN_HOSTS_ON[0], "web_ui_enabled": False}, OWN_HOSTS_ON[1]]
# Tenant 1 holds no network, so the pass writes the second tenant's into it, and step 3 moves it before step 3b turns
# tenant 1's REST off.
REST_OFF_HOLDING_NONE = [
    {"name": "it-one", "previous_name": "Default", "networks": [], **REST, "rest_api_enabled": False},
    {"name": "it-second", "networks": [HOST0], **REST},
]
# The pass writes network 0 into tenant 1, and step 3 moves it to it-second, which 3a created with REST off: only the
# network write's verdict refuses.
MOVED_TO_REST_OFF = [
    {"name": "it-one", "previous_name": "Default", "networks": [], **REST},
    {"name": "it-second", "networks": [HOST0], **REST, "rest_api_enabled": False},
]
# Tenant 1's own export under the factory / export, nested once qumulo_nfs_settings turns NFSv4.1 on.
NESTED_EXPORT = [{**ONE_WRITTEN[0], "nfs_exports": [{"export_path": "/eng", "fs_path": "/eng"}]}, ONE_WRITTEN[1]]
NO_NETWORK_KEYS = [{"name": "it-one", "previous_name": "Default", **REST}, {"name": "it-second", **REST}]
SECOND_HOLDS_0 = (tenant(1, "it-one"), tenant(2, "it-second", networks=[0]))
ANSWERED_0 = {"response": network_status(0)}
ANSWERED_0_1 = {"response": network_status(0, 1)}
UNAVAILABLE = {"status": 500, "response": {"error_class": "net_read_error", "description": "net_read_error"}}
CONSENT = {"allow_management_disruption": True}
AFTER_ADDRESS = "192.0.2.12"
AFTER = {**CONSENT, "api_host_after": AFTER_ADDRESS}
# Tenant 1 holds no network, so the pass writes networks 0 and 1 into it, and step 3 moves network 0, which the play
# reaches on qumulo_api_host, to it-second with REST off, and network 1, whose floating range holds qumulo_api_host_after,
# to it-third with REST on.
HOST1_AFTER = {**HOST1, "floating_ip_ranges": [AFTER_ADDRESS]}
AFTER_KEPT = [
    {"name": "it-one", "previous_name": "Default", "networks": [], **REST},
    {"name": "it-second", "networks": [HOST0], **REST, "rest_api_enabled": False},
    {"name": "it-third", "networks": [HOST1_AFTER], **REST},
]
TWO_HOSTS_AFTER = {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", 1), host_network(1, "second", 2, floating=[AFTER_ADDRESS])]}
# The other way round: network 0 stays with REST on, and step 3 binds network 1 to it-third, which 3a creates with REST
# off (issue #591).
AFTER_TO_REST_OFF = [AFTER_KEPT[0], {**AFTER_KEPT[1], "rest_api_enabled": True}, {**AFTER_KEPT[2], "rest_api_enabled": False}]
ONLY_AFTER = {"api_host_after": AFTER_ADDRESS}


class Shape(NamedTuple):
    tenants: list  # the inventory's qumulo_tenants
    edge: tuple  # the old edge's tenants
    document: dict  # the old edge's network document
    status: dict  # its network status, as fake.serve takes it
    management: list | None  # qumulo_management_network
    options: dict  # the other options, given to the preflight and to step 2 alike
    refused: bool  # whether the preflight refuses
    replay_management: list | None  # the management network the preflight returns, which the replay passes step 2


STEP_2_SHAPES = {
    "one network, status answered, unset": Shape(ONE_WRITTEN, HOSTED_TENANTS, HOSTED, ANSWERED_0, None, {}, False, None),
    "one network, status unavailable, unset": Shape(ONE_WRITTEN, HOSTED_TENANTS, HOSTED, UNAVAILABLE, None, {}, True, None),
    "one network, status unavailable, set": Shape(ONE_WRITTEN, HOSTED_TENANTS, HOSTED, UNAVAILABLE, [0], {}, False, [0]),
    "two HOST networks, one written, status answered, unset": Shape(OWN_HOSTS_ON, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {}, False, None),
    "two HOST networks, one written, status unavailable, unset": Shape(OWN_HOSTS_ON, TWO_HOST_TENANTS, TWO_HOSTS, UNAVAILABLE, None, {}, True, None),
    "two HOST networks, one written, status unavailable, set": Shape(OWN_HOSTS_ON, TWO_HOST_TENANTS, TWO_HOSTS, UNAVAILABLE, [0], {}, False, [0]),
    "two written, status answered, unset": Shape(TWO_WRITTEN, HOSTED_TENANTS, HOSTED, ANSWERED_0, None, {}, False, [0]),
    "two written, status unavailable, unset": Shape(TWO_WRITTEN, HOSTED_TENANTS, HOSTED, UNAVAILABLE, None, {}, True, None),
    "two written, status unavailable, set": Shape(TWO_WRITTEN, HOSTED_TENANTS, HOSTED, UNAVAILABLE, [0], {}, False, [0]),
    "tenant 1 with REST off, status answered, unset": Shape(REST_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {}, True, None),
    "tenant 1 with REST off, status unavailable, set": Shape(REST_OFF, TWO_HOST_TENANTS, TWO_HOSTS, UNAVAILABLE, [0], {}, True, [0]),
    # tenancy_plan's argument spec reads these as false, the preflight's as well.
    "tenant 1 with REST off as the string false": Shape(
        [{**REST_OFF[0], "rest_api_enabled": "false"}, REST_OFF[1]], TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {}, True, None
    ),
    "tenant 1 with REST off as 0": Shape(
        [{**REST_OFF[0], "rest_api_enabled": 0}, REST_OFF[1]], TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {}, True, None
    ),
    "tenant 1 with REST off, holding no network, status answered, unset": Shape(
        REST_OFF_HOLDING_NONE, SECOND_HOLDS_0, HOSTED, ANSWERED_0, None, {}, False, None
    ),
    "tenant 1 with REST off, holding no network, status unavailable, set": Shape(
        REST_OFF_HOLDING_NONE, SECOND_HOLDS_0, HOSTED, UNAVAILABLE, [0], {}, False, [0]
    ),
    # The flag lets the replay's step 2 accept the disable at step 3b, after which nothing reconnects the replay.
    "tenant 1 with REST off, management disruption allowed": Shape(REST_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, CONSENT, True, None),
    "tenant 1 with REST off, management disruption allowed, api_host_after set": Shape(
        REST_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, AFTER, True, None
    ),
    "a network moved to a tenant with REST off": Shape(MOVED_TO_REST_OFF, SECOND_HOLDS_0, HOSTED, ANSWERED_0, None, {}, True, None),
    "a network moved to a tenant with REST off, management disruption allowed": Shape(
        MOVED_TO_REST_OFF, SECOND_HOLDS_0, HOSTED, ANSWERED_0, None, CONSENT, True, None
    ),
    # The network step connects again to qumulo_api_host_after, on which step 3 and every write after it are judged: no
    # network carries this one, and network 0 is the only network.
    "a network moved to a tenant with REST off, management disruption allowed, api_host_after set": Shape(
        MOVED_TO_REST_OFF, SECOND_HOLDS_0, HOSTED, ANSWERED_0, None, AFTER, True, None
    ),
    "a network moved to a tenant with REST off, management disruption allowed, api_host_after on it": Shape(
        MOVED_TO_REST_OFF, SECOND_HOLDS_0, HOSTED, ANSWERED_0, None, {**CONSENT, "api_host_after": PLAY_ADDRESS}, True, None
    ),
    # Step 3 cuts qumulo_api_host's network 0 off, but keeps qumulo_api_host_after's network 1 in a tenant with REST on.
    "the play's network moved to a tenant with REST off": Shape(AFTER_KEPT, TWO_HOST_TENANTS, TWO_HOSTS_AFTER, ANSWERED_0_1, [0], {}, True, [0]),
    "the play's network moved to a tenant with REST off, management disruption allowed": Shape(
        AFTER_KEPT, TWO_HOST_TENANTS, TWO_HOSTS_AFTER, ANSWERED_0_1, [0], CONSENT, True, [0]
    ),
    "the play's network moved to REST off, management disruption allowed, api_host_after kept on REST": Shape(
        AFTER_KEPT, TWO_HOST_TENANTS, TWO_HOSTS_AFTER, ANSWERED_0_1, [0], AFTER, False, [0]
    ),
    # Without the flag the network step connects to qumulo_api_host_after all the same, and the replay's step 2 judges
    # step 3 and the writes after it there (issue #591).
    "the play's network moved to REST off, api_host_after kept on REST": Shape(
        AFTER_KEPT, TWO_HOST_TENANTS, TWO_HOSTS_AFTER, ANSWERED_0_1, [0], ONLY_AFTER, False, [0]
    ),
    "api_host_after's network moved to a tenant with REST off": Shape(
        AFTER_TO_REST_OFF, TWO_HOST_TENANTS, TWO_HOSTS_AFTER, ANSWERED_0_1, [0], ONLY_AFTER, True, [0]
    ),
    "tenant 1 with the web UI off, port 443": Shape(WEB_UI_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {"api_port": 443}, True, None),
    "tenant 1 with the web UI off, port 443, management disruption allowed": Shape(
        WEB_UI_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {"api_port": 443, **CONSENT}, True, None
    ),
    "tenant 1 with the web UI off, port 443, cluster port 8000": Shape(
        WEB_UI_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {"api_port": 443, "cluster_port": 8000}, False, None
    ),
    "tenant 1 with the web UI off, port 8000": Shape(WEB_UI_OFF, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, None, {}, False, None),
    "a management network step 3 adds later": Shape(OWN_HOSTS_ON, TWO_HOST_TENANTS, TWO_HOSTS, ANSWERED_0_1, [1], {}, True, [1]),
    "a management network no tenant lists": Shape(ONE_WRITTEN, HOSTED_TENANTS, HOSTED, ANSWERED_0, [2], {}, True, [2]),
    "a flat network for tenant 1": Shape(
        NO_NETWORK_KEYS, HOSTED_TENANTS, HOSTED, ANSWERED_0, None, {"network": {"frontend_networks": [{**HOST0, "tenant": "it-one"}]}}, False, None
    ),
    "a share claimed by the second tenant": Shape(
        ONE_WRITTEN,
        HOSTED_TENANTS,
        HOSTED,
        ANSWERED_0,
        None,
        {"smb_shares": [{"share_name": "home", "fs_path": "/home", "tenants": ["it-second"]}]},
        False,
        None,
    ),
    "nested exports with NFSv4.1 turned on": Shape(NESTED_EXPORT, HOSTED_TENANTS, HOSTED, ANSWERED_0, None, {"nfs_settings": {"v4_enabled": True}}, True, None),
}


def hosted_after_pass(network_id, name, tenant_name):
    """A HOST network as network_info's document subset gives it, in tenant 1 under tenant_name."""
    return {
        "id": network_id,
        "name": name,
        "type": "HOST",
        "tenant": tenant_name,
        "netmask": None,
        "default_gateway": None,
        "ip_ranges": [],
        "floating_ip_ranges": [],
    }


def plan_tenant(name, networks=()):
    """A tenant as tenant_info gives it on a newly formed edge, every service on: tenant 1."""
    return {"id": 1, "name": name, **dict.fromkeys(SWITCHES, True), "networks": list(networks), "identity_config_id": 1}


def step_2_runs(tenants, management, status, options):
    """tenancy_plan's options as the replay runs it: in the tenant 1 pass, on the edge as it forms, then in the baseline,
    on the edge as the pass leaves it, built here as the cluster answers after the pass's network PUT. The new edge's
    network status is taken to be the old edge's. Both runs take options, as both read the inventory's variables; the
    pass overrides the tenants, the network, the shares, the exports and the factory defaults, and leaves
    qumulo_api_host_after unset, so that its network write does not move the play's connection."""
    passed = tenancy_first_pass(tenants, *FORMED_EDGE, options.get("network"))
    common = {"api_host": PLAY_ADDRESS, **options, **({} if management is None else {"management_network": management})}

    def factory(tenant):
        """The factory share and export, as smb_info and nfs_info name tenant 1."""
        return {"smb_shares": [{"share_name": "Files", "tenant": tenant}], "nfs_exports": [{"export_path": "/", "tenant": tenant}]}

    formed = {"tenants": [plan_tenant("Default")], "network": FORMED_EDGE[1], **factory("Default"), "nfs_overrides": {}, "nfs_settings": {}}
    in_pass = {**common, **passed, "smb_shares": [], "nfs_exports": [], "factory_defaults": {}, "api_host_after": None, "cluster": formed}
    name, written = passed["tenants"][0]["name"], passed["network"]["frontend_networks"]
    document = {"managed_interfaces": None, "frontend_networks": [hosted_after_pass(item["id"], item["name"], name) for item in written]}
    if "status" in status and status["status"] == 500:
        read = {"status_unavailable": "500 net_read_error"}
    else:
        read = {"status": status["response"]}
    after = {**formed, "tenants": [plan_tenant(name, [item["id"] for item in written])], "network": document, **factory(name), **read}
    return in_pass, {**common, "tenants": tenants, "cluster": after}


def step_2_refusals(run_module, tenants, management, status, options):
    """tenancy_plan's refusals as the replay runs it, in the tenant 1 pass and then in the baseline."""
    runs = step_2_runs(tenants, management, status, options)
    return [refusal["message"] for args in runs for refusal in run_module(tenancy_plan_module, args).get("refusals", [])]


def verdict_messages(run_module, args, steps):
    """The messages of the continuity verdicts tenancy_plan gives, with the flag off, for the writes of steps."""
    result = run_module(tenancy_plan_module, {**args, "allow_management_disruption": False, "_ansible_verbosity": 3})
    verdicts = result["verdicts"] if "verdicts" in result else result.get("plan", {}).get("verdicts", [])
    return [verdict["message"] for verdict in verdicts if verdict["message"] and verdict["step"] in steps]


def connection_cuts(run_module, tenants, management, status, options):
    """What would cut the replay's connection where qumulo_allow_management_disruption lets step 2 accept every write:
    the messages of the continuity verdicts of each write, which step 2 judges on the address the replay makes it on:
    qumulo_api_host, or qumulo_api_host_after from the baseline's step 3 on, where its network step connects there. The
    preflight refuses what the flag would let through, so its messages leave out the flag's way through."""
    steps = ("3a", "3", "3b", "20a")
    messages = [message for args in step_2_runs(tenants, management, status, options) for message in verdict_messages(run_module, args, steps)]
    return [message.replace(FLAG_WAY, "") for message in messages]


@pytest.mark.parametrize("shape", list(STEP_2_SHAPES))
def test_the_preflight_refuses_exactly_what_the_replay_s_step_2_would_refuse_after_the_destroy(fake_api, run_module, shape):
    """With qumulo_allow_management_disruption the replay's step 2 judges nothing, so there the preflight refuses what
    step 2 refuses with the flag off, each write judged on the address the replay makes it on."""
    tenants, edge, document, status, management, options, refused, replay_management = STEP_2_SHAPES[shape]
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", status["response"], status=status.get("status", 200), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management, **options},
    )
    step_2 = step_2_refusals(run_module, tenants, replay_management, status, options)

    assert bool(result.get("failed")) == refused, (result.get("msg"), step_2)
    assert result["management_network"] == replay_management
    if not options.get("allow_management_disruption"):
        assert bool(step_2) == refused, (result.get("msg"), step_2)
        if "step 2 says: " in result.get("msg", ""):
            assert result["msg"].endswith("step 2 says: " + " ".join(step_2)), (result["msg"], step_2)
        return
    cuts = connection_cuts(run_module, tenants, replay_management, status, options)
    assert not step_2
    assert bool(cuts) == refused, (result.get("msg"), cuts)
    for message in cuts:
        assert message in result["msg"], (result["msg"], cuts)


REST_OFF_REFUSED = (
    "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge as the tenant 1 "
    "pass leaves it, with network 0 in tenant it-one{shown}, step 2 says: Setting rest_api_enabled: false on tenant it-one "
    "would leave network 0 (Default) in tenant it-one with rest_api_enabled off, and this play would lose its connection. "
    "Set rest_api_enabled: true on it-one, or list 0 (Default) under a tenant that has rest_api_enabled: true."
)


@pytest.mark.parametrize(
    ("management", "shown"),
    [(None, ", and with this edge's network status taken for the new edge's"), ([0], "")],
    ids=["unset", "tenant 1's network"],
)
def test_a_tenant_1_with_rest_off_whose_replay_creates_a_tenant_is_refused_before_the_destroy(fake_api, run_module, management, shown):
    """Issue #366: the pass leaves the play's network in tenant 1, which step 3b would leave with REST off. Only the unset
    variable needs the status in the refusal, to place the play's host address on the network the pass writes."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)
    if management is None:
        fake.expect("GET", "/v3/network/status", response=network_status(0, 1))
    else:  # read where it may tell the declared network from the one this edge's switches put the play on
        fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": REST_OFF, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    assert result["failed"]
    assert result["msg"] == REST_OFF_REFUSED.format(shown=shown)
    assert result["management_network"] == management


CONSENT_CUT = (
    "the replay's baseline {would} lose its connection after the destroy. Judged on the newly formed edge as the tenant 1 "
    "pass leaves it, with network 0 in tenant it-one, and with this edge's network status taken for the new edge's, step 2 "
    "with qumulo_allow_management_disruption off says: {said} qumulo_allow_management_disruption lets step 2 accept "
    "{write}, but the replay {would} then lose its connection at step {step}, {why}. {remedy}"
)
TENANT_WRITE = "since nothing in the replay connects again before it"
ON_DISABLE = (
    "Setting rest_api_enabled: false on tenant it-one would leave network 0 (Default) in tenant it-one with rest_api_enabled "
    "off, and this play would lose its connection. Set rest_api_enabled: true on it-one, or list 0 (Default) under a tenant "
    "that has rest_api_enabled: true."
)
FAIL_CLOSED = (
    "Setting web_ui_enabled: false on tenant it-one would leave tenant it-one, which holds this play's connection, with "
    "web_ui_enabled off. This play connects on port 443 and declares no cluster port, so the collection cannot tell whether "
    "it reaches the REST listener or the web UI listener, and needs both on. If nothing between this play and the cluster "
    "changes the port, set qumulo_cluster_port: 443; if a load balancer maps 443 to another port, set qumulo_cluster_port "
    "to that port."
)
FIX = "Fix the inventory as step 2 says"
AFTER_FIX = "or set qumulo_api_host_after to an address on a network that keeps this play's connection after step 3"


@pytest.mark.parametrize(
    ("tenants", "options", "expected"),
    [
        pytest.param(
            REST_OFF,
            CONSENT,
            CONSENT_CUT.format(
                said=ON_DISABLE, write="setting rest_api_enabled: false on tenant it-one", would="would", step="3b", why=TENANT_WRITE, remedy=FIX
            ),
            id="REST off",
        ),
        pytest.param(
            WEB_UI_OFF,
            {**CONSENT, "api_port": 443},
            CONSENT_CUT.format(
                said=FAIL_CLOSED, write="setting web_ui_enabled: false on tenant it-one", would="could", step="3b", why=TENANT_WRITE, remedy=FIX
            ),
            id="port 443 and no cluster port",
        ),
    ],
)
def test_management_disruption_allowed_is_refused_where_a_tenant_write_would_cut_the_replay_off(fake_api, run_module, tenants, options, expected):
    """Option A of the review of PR 566 (S1): nothing reconnects the replay after a tenant write, so the flag cannot waive
    one there. The cut is certain when step 2 says the play would lose its connection, and only possible on port 443
    with no cluster port, where the collection cannot tell which listener the play reaches."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)
    fake.expect("GET", "/v3/network/status", response=network_status(0, 1))

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, **options})

    assert result["failed"]
    assert result["msg"] == expected


def test_management_disruption_allowed_without_api_host_after_is_refused_where_the_network_write_would_cut_the_replay_off(fake_api, run_module):
    fake = fake_api()
    expect_edge(fake, tenants=SECOND_HOLDS_0, network=HOSTED)
    fake.expect("GET", "/v3/network/status", response=network_status(0))

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": MOVED_TO_REST_OFF, "network_declared": True, "ignore_drift": True, **CONSENT})

    assert result["failed"]
    assert result["msg"].startswith(
        "the replay's baseline would lose its connection after the destroy. Judged on the newly formed edge as the tenant 1 "
        "pass leaves it, with network 0 in tenant it-one, and with this edge's network status taken for the new edge's, "
        "step 2 with qumulo_allow_management_disruption off says: This network change would leave network 0 (Default) in "
        "tenant it-second with rest_api_enabled off"
    ), result["msg"]
    assert result["msg"].endswith(
        "qumulo_allow_management_disruption lets step 2 accept this network change, but the replay would then lose its "
        "connection at step 3, since with qumulo_api_host_after unset the network step does not connect again. "
        f"{FIX}, {AFTER_FIX}, on which the preflight then judges step 3 and every write after it"
    ), result["msg"]


MOVED_JUDGED = (
    "the replay's baseline {would} lose its connection after the destroy. Judged on the newly formed edge as the tenant 1 "
    "pass leaves it, with network 0 in tenant it-one, and with this edge's network status taken for the new edge's, "
)


def test_with_api_host_after_set_step_3_and_the_writes_after_it_are_judged_on_that_address(fake_api, run_module):
    """Review round 2 of PR 566 (R2-1): the network step connects to qumulo_api_host_after, so the flag cannot let through
    a network change that leaves that address in a tenant with REST off."""
    fake = fake_api()
    expect_edge(fake, tenants=SECOND_HOLDS_0, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": MOVED_TO_REST_OFF, "network_declared": True, "ignore_drift": True, **CONSENT, "api_host_after": PLAY_ADDRESS},
    )

    assert result["failed"]
    assert result["msg"] == MOVED_JUDGED.format(would="would") + (
        "step 2 with qumulo_allow_management_disruption off says: This network change would leave network 0 (Default) in "
        "tenant it-second with rest_api_enabled off, and this play would lose its connection. Set rest_api_enabled: true on "
        "it-second, or list 0 (Default) under a tenant that has rest_api_enabled: true. qumulo_allow_management_disruption lets "
        "step 2 accept this network change, but the replay would then lose its connection at step 3, after the network step "
        f"has moved the play to qumulo_api_host_after, {PLAY_ADDRESS}, and with this edge's network status taken for the new "
        f"edge's. {FIX}"
    )


def test_an_api_host_after_the_preflight_cannot_place_is_refused_in_words_that_name_it(fake_api, run_module):
    """Step 2's own text would say to set qumulo_management_network, which names the network of qumulo_api_host."""
    fake = fake_api()
    expect_edge(fake, tenants=SECOND_HOLDS_0, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": MOVED_TO_REST_OFF, "network_declared": True, "ignore_drift": True, **AFTER})

    assert result["failed"]
    assert result["msg"] == MOVED_JUDGED.format(would="could") + (
        "step 2 with qumulo_allow_management_disruption off says: From step 3 on this play connects to "
        "qumulo_api_host_after, 192.0.2.12, but no network of the document step 3 leaves carries 192.0.2.12 (192.0.2.12), "
        "by its ranges or by the network status, so step 2 cannot judge step 3 or the writes after it. Set "
        "qumulo_api_host_after to an address in the ranges of a network that keeps this play's connection after step 3, "
        "or leave it unset where step 3 keeps qumulo_api_host. qumulo_allow_management_disruption lets step 2 accept this "
        "network change, but the replay could then lose its connection at step 3, after the network step has moved the play "
        f"to qumulo_api_host_after, {AFTER_ADDRESS}, and with this edge's network status taken for the new edge's. {FIX}"
    )


def test_without_the_flag_step_3_and_the_writes_after_it_are_judged_on_api_host_after(fake_api, run_module):
    """Issue #591: the network step connects to qumulo_api_host_after whether or not the flag is set, so the preflight
    refuses, as the replay's step 2 does, a step 3 that leaves that address in a tenant with REST off."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS_AFTER)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": AFTER_TO_REST_OFF, "network_declared": True, "ignore_drift": True, "management_network": [0], **ONLY_AFTER},
    )

    assert result["failed"]
    assert result["msg"].startswith("the replay's baseline would refuse at its step 2 after the destroy. "), result["msg"]
    assert "This network change would leave network 1 (second) in tenant it-third with rest_api_enabled off" in result["msg"], result["msg"]
    assert f"From step 3 on this play connects to qumulo_api_host_after, {AFTER_ADDRESS}" in result["msg"], result["msg"]


# Tenant 1 holds both networks, so the pass writes the whole document and step 3 writes no change.
BOTH_IN_TENANT_1_REST_OFF = [{**TWO_WRITTEN[0], "rest_api_enabled": False}, TWO_WRITTEN[1]]


def test_a_step_3_that_writes_no_change_does_not_connect_again_so_later_writes_are_judged_on_api_host(fake_api, run_module):
    """network_config moves the connection only when it writes, so step 3b stays on qumulo_api_host."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": BOTH_IN_TENANT_1_REST_OFF, "network_declared": True, "ignore_drift": True, "management_network": [0], **AFTER},
    )

    assert result["failed"]
    assert result["msg"].endswith(f"at step 3b, {TENANT_WRITE}. {FIX}"), result["msg"]
    assert "qumulo_api_host_after," not in result["msg"]


# Tenant 1 holds no network, so the pass writes networks 0 and 1 into it, and step 3 moves them to tenants with REST on.
TWO_MOVED_REST_ON = [
    {"name": "it-one", "previous_name": "Default", "networks": [], **REST},
    {"name": "it-second", "networks": [HOST0], **REST},
    {"name": "it-third", "networks": [HOST1], **REST},
]


def test_an_api_host_after_that_is_api_host_s_own_address_keeps_the_management_network_after_step_3(fake_api, run_module):
    """Review round 3 of PR 566 (R3-2): reconnecting to qumulo_api_host's own address stays on the network that
    qumulo_management_network names, so the preflight places it there, as the replay does, and passes."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {
            **AT_ADDRESS,
            "tenants": TWO_MOVED_REST_ON,
            "network_declared": True,
            "ignore_drift": True,
            "management_network": [0],
            **CONSENT,
            "api_host_after": PLAY_ADDRESS,
        },
    )

    assert not result.get("failed"), result["msg"]


# Tenant 1 holds no network, so the pass writes networks 0 and 2 into it. Step 3 binds network 0, whose floating range
# holds qumulo_api_host_after and which this edge holds, to it-second, and network 2, which this edge lacks, to it-third.
HOST0_AFTER = {**HOST0, "floating_ip_ranges": [AFTER_ADDRESS]}
HOST2 = {"id": 2, "name": "third", "type": "HOST"}
ADDS_HOST_2 = [
    {"name": "it-one", "previous_name": "Default", "networks": [], **REST},
    {"name": "it-second", "networks": [HOST0_AFTER], **REST},
    {"name": "it-third", "networks": [HOST2], **REST},
]


def test_this_edge_s_status_stands_in_for_an_address_on_a_network_it_holds_beside_one_it_lacks(fake_api, run_module):
    """Issue #591: qumulo_api_host_after is in the floating range of network 0, which this edge holds and its status shows
    served, so network 2, which this edge lacks, does not make the new edge's status unavailable for it."""
    fake = fake_api()
    expect_edge(fake, tenants=SECOND_HOLDS_0, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": ADDS_HOST_2, "network_declared": True, "ignore_drift": True, **AFTER})

    assert not result.get("failed"), result["msg"]


def test_this_edge_s_status_does_not_stand_in_for_an_address_on_a_network_it_lacks(fake_api, run_module):
    """The other way round: qumulo_api_host_after is in the floating range of network 2, which this edge lacks."""
    fake = fake_api()
    expect_edge(fake, tenants=SECOND_HOLDS_0, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)
    tenants = [ADDS_HOST_2[0], {**ADDS_HOST_2[1], "networks": [HOST0]}, {**ADDS_HOST_2[2], "networks": [{**HOST2, "floating_ip_ranges": [AFTER_ADDRESS]}]}]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, **AFTER})

    assert result["failed"]
    assert "this edge does not hold network 2" in result["msg"], result["msg"]
    # Review of #591 (R615-2): the new edge has no status to read before the rebuild, and the flag does not apply.
    assert (
        "Set qumulo_api_host_after to an address on a network this edge holds, where this edge's network status reads, or "
        "in the ranges of a network that is not HOST, or leave it unset where step 3 keeps qumulo_api_host."
    ) in result["msg"], result["msg"]


@pytest.mark.parametrize(
    ("tenants", "edge", "document"),
    [(ONE_WRITTEN, HOSTED_TENANTS, HOSTED), (OWN_HOSTS_ON, TWO_HOST_TENANTS, TWO_HOSTS)],
    ids=["one HOST network", "two HOST networks, one written"],
)
def test_one_written_network_with_this_edge_s_status_unavailable_needs_the_management_network(fake_api, run_module, tenants, edge, document):
    """Issue #355: step 2 places the play's host address on the one HOST network the pass writes only by the status."""
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.expect("GET", "/v3/network/status", **UNAVAILABLE)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"] == (
        "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge as the tenant 1 "
        "pass leaves it, with network 0 in tenant it-one, and with this edge's network status, which is unavailable, taken "
        "for the new edge's, step 2 says: The cluster's network status is unavailable (G-NET-APPLY), so the collection "
        "cannot tell which network carries 192.0.2.11 (192.0.2.11), or whether a HOST network serves it. Set "
        "qumulo_management_network to the id of the network this play reaches the cluster on."
    )
    assert result["management_network"] is None


def test_a_status_read_error_counts_as_unavailable_for_one_written_network_and_names_the_error(fake_api, run_module):
    """The replay reads the new edge's status as admin, so a read the inventory's user is denied says why it failed."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.expect("GET", "/v3/network/status", status=403, response={"error_class": "api_access_denied_error", "description": "denied"})

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": ONE_WRITTEN, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert ", and with this edge's network status, whose read failed (" in result["msg"], result["msg"]
    assert "denied" in result["msg"].split("whose read failed (", 1)[1].split("), taken for the new edge's as unavailable, step 2 says: ", 1)[0], result["msg"]
    assert "Set qumulo_management_network to the id of the network this play reaches the cluster on." in result["msg"]


# An old edge with no frontend network serves no HOST network, so its status, which lists the play's address only as the
# host's, would refuse the network the pass writes as served on no device, which the new edge serves.
NO_FRONTEND = {"managed_interfaces": None, "frontend_networks": []}
DEFAULT_HOLDS_0 = [{"name": "Default", "networks": [HOST0], **REST}, {"name": "it-second", "networks": [], **REST}]


@pytest.mark.parametrize(("management", "refused"), [(None, True), ([0], False)], ids=["unset", "set"])
def test_this_edge_s_status_stands_in_only_for_the_networks_this_edge_holds(fake_api, run_module, management, refused):
    fake = fake_api()
    expect_edge(fake, tenants=(tenant(1, "Default"),), network=NO_FRONTEND)
    fake.serve("/v3/network/status", network_status(), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": DEFAULT_HOLDS_0, "network_declared": True, "ignore_drift": True, "management_network": management},
    )

    assert bool(result.get("failed")) == refused, result.get("msg")
    if refused:
        assert result["msg"] == (
            "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge as the "
            "tenant 1 pass leaves it, with network 0 in tenant Default, and with no network status for the new edge, since "
            "this edge does not hold network 0, step 2 says: The cluster's network status is unavailable (G-NET-APPLY), so "
            "the collection cannot tell which network carries 192.0.2.11 (192.0.2.11), or whether a HOST network serves it. "
            "Set qumulo_management_network to the id of the network this play reaches the cluster on."
        )


def test_a_backend_network_the_pass_writes_is_tenant_1_s_and_refuses_the_second_tenant(fake_api, run_module):
    """G-TENANT-BACKEND: with one tenant the pass's network PUT puts a backend-bond network sent with no tenant in tenant 1,
    which then refuses the second tenant's create."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)
    network = {"managed_interfaces": {"backend_bond_config": {"networks": [5]}}, "frontend_networks": [{"id": 5, "name": "back", "type": "DHCP"}]}

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": ONE_WRITTEN, "network": network, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"].startswith("the replay's baseline would refuse at its step 2 after the destroy."), result["msg"]
    assert "(G-TENANT-BACKEND)" in result["msg"], result["msg"]


# Issue #567: on an edge of two or more tenants REST listens only on the networks of a tenant that turns it on, so where
# the network status cannot place the play's host address among this edge's HOST networks, their tenants' switches may.
IT_ONE_OFF = (tenant(1, "it-one", networks=[0], rest_api_enabled=False), tenant(2, "it-second", networks=[1]))
SECOND_OFF = (tenant(1, "it-one", networks=[0]), tenant(2, "it-second", networks=[1], rest_api_enabled=False))
THREE_HOSTS = {"managed_interfaces": None, "frontend_networks": [*TWO_HOSTS["frontend_networks"], host_network(2, "third", 3)]}
THREE_TENANTS = (*IT_ONE_OFF, tenant(3, "it-third", networks=[2]))
OWN_THREE = [*OWN_HOSTS_ON, {"name": "it-third", "networks": [HOST2], **REST}]
# This edge holds network 0 in no tenant, beside two tenants (the design review's B4).
UNBOUND_0 = {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", None), host_network(1, "second", 2)]}
UNBOUND_TENANTS = (tenant(1, "it-one"), tenant(2, "it-second", networks=[1]))
WARNED_I = (
    "qumulo_management_network is unset, and this edge holds HOST networks 0 and 1, while the play reaches it on the "
    "host's own address, 192.0.2.11, which neither the network status nor this edge's tenants' switches place on one of "
    "them. The replay's tenant 1 pass writes only network 0, so the rebuild finishes if the play reaches this edge on "
    "network 0 and is cut off at step 3a, after the destroy, if it reaches it on network 1. Set qumulo_management_network "
    "to the id of the network qumulo_api_host is on"
)


@pytest.mark.parametrize(
    ("edge", "document", "tenants", "found", "warned"),
    [
        pytest.param(SECOND_OFF, TWO_HOSTS, OWN_HOSTS_ON, None, False, id="the second tenant's REST off"),
        pytest.param(TWO_HOST_TENANTS, TWO_HOSTS, OWN_HOSTS_ON, None, True, id="both on"),
        pytest.param((tenant(1, "it-one", networks=[0, 1]),), TWO_HOSTS, OWN_HOSTS_ON, None, True, id="one tenant"),
        pytest.param(IT_ONE_OFF, TWO_HOSTS, OWN_HOSTS_ON, "network 1, ", False, id="tenant 1's REST off"),
        pytest.param(IT_ONE_OFF, TWO_HOSTS, REST_OFF, "network 1, ", False, id="tenant 1's REST off, in the inventory too"),
        pytest.param(THREE_TENANTS, THREE_HOSTS, OWN_THREE, "one of networks 1 and 2, ", False, id="two candidates, neither written"),
        pytest.param(
            THREE_TENANTS,
            THREE_HOSTS,
            [{**OWN_THREE[0], "rest_api_enabled": False}, *OWN_THREE[1:]],
            "one of networks 1 and 2, ",
            False,
            id="two candidates, tenant 1's REST off in the inventory too",
        ),
        pytest.param(UNBOUND_TENANTS, UNBOUND_0, OWN_HOSTS_ON, "network 1, ", False, id="the written network in no tenant"),
    ],
)
def test_a_one_network_pass_on_two_host_networks_is_judged_by_this_edge_s_switches(fake_api, run_module, edge, document, tenants, found, warned):
    """Refused where the switches put the play on a network the pass does not write, which 3a cuts off after the
    destroy; warned where neither they nor the status tell, since the rebuild finishes on the written network."""
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(0, 1, 2), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert bool(result.get("failed")) == bool(found), result.get("msg")
    if found:
        assert result["msg"].startswith("the play reaches this edge on " + found), result["msg"]
    assert result["management_network"] is None
    assert (WARNED_I in result.get("warnings", [])) == warned, result.get("warnings")
    # Returned on a refusal too, as the other keys are, for the role's record and report.
    assert result["unconfirmed"] == ([WARNED_I] if warned else [])


def test_no_warning_names_a_written_network_this_edge_lacks(fake_api, run_module):
    """The shape (i) warning says the rebuild finishes on the written network, which holds only where this edge has it
    (the review's H5): this one-tenant edge holds HOST networks 0 and 1, and the inventory renumbers network 0 to 5, so
    step 2 refuses with no network status for network 5, and no warning comes beside that refusal."""
    fake = fake_api()
    expect_edge(fake, tenants=(tenant(1, "it-one", networks=[0, 1]),), network=TWO_HOSTS)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)
    tenants = [{**OWN_HOSTS_ON[0], "networks": [{**HOST0, "id": 5}]}, OWN_HOSTS_ON[1]]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert "this edge does not hold network 5" in result["msg"], result["msg"]
    assert result["unconfirmed"] == []
    assert not any(warning.startswith("qumulo_management_network is unset") for warning in result.get("warnings", [])), result["warnings"]


def test_a_two_network_pass_whose_switches_leave_one_candidate_takes_it(fake_api, run_module):
    """Refused today as "cannot tell": the status cannot place the play between networks 0 and 1, and only network 0 is in
    a tenant with REST on."""
    fake = fake_api()
    expect_edge(fake, tenants=SECOND_OFF, network=TWO_HOSTS)
    fake.expect("GET", "/v3/network/status", response=network_status(0, 1))

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": TWO_WRITTEN, "network_declared": True, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == [0]


AFTER_HOST = "192.0.2.13"  # a host address of this edge, which the status cannot place between its HOST networks
WARNED_II = (
    f"qumulo_api_host_after, {AFTER_HOST}, is the host's own address by this edge's network status, which no range of "
    "this edge's network document or of step 3's holds, and this edge holds HOST networks 0 and 1, so the preflight cannot "
    "tell which carries it and judged it on network 0, the network the replay's tenant 1 pass writes; on network 1 the "
    "replay could lose its connection at step 3, after the destroy. Set qumulo_api_host_after to an address in the "
    "floating range of network 0, giving network 0 a floating range that holds it, with a netmask, or leave it unset "
    "where step 3 keeps qumulo_api_host"
)
HOST0_FLOATING = {**HOST0, "netmask": "255.255.255.0", "floating_ip_ranges": ["192.0.2.51-192.0.2.54"]}


@pytest.mark.parametrize("options", [{}, CONSENT], ids=["", "management disruption allowed"])
@pytest.mark.parametrize(
    ("after", "first", "warned", "refused"),
    [
        pytest.param(AFTER_HOST, HOST0, True, None, id="a host address"),
        pytest.param("192.0.2.51", HOST0_FLOATING, False, None, id="in network 0's floating range"),
        pytest.param(PLAY_ADDRESS, HOST0, False, None, id="qumulo_api_host's own"),
        pytest.param(None, HOST0, False, None, id="unset"),
        pytest.param(AFTER_ADDRESS, HOST0, False, "is on HOST network 1 (second), which is not on the cluster yet", id="in network 1's range"),
    ],
)
def test_an_api_host_after_on_a_host_managed_edge_of_two_host_networks(fake_api, run_module, after, first, warned, refused, options):
    """Issue #567's comment: the preflight places a host address no range holds on the network the pass writes, which
    keeps the play only if that is where the address is; one in a floating range of step 3's network 1, which is not on
    the cluster at step 3, step 2 refuses (P18)."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)
    fake.serve("/v3/network/status", network_status(0, 1, host_addresses=(PLAY_ADDRESS, AFTER_HOST)), optional=True)
    tenants = [{**OWN_HOSTS_ON[0], "networks": [first]}, {**OWN_HOSTS_ON[1], "networks": [HOST1_AFTER]}]

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": [0], "api_host_after": after, **options},
    )

    assert bool(result.get("failed")) == bool(refused), result.get("msg")
    if refused:
        assert refused in result["msg"], result["msg"]
    assert (WARNED_II in result.get("warnings", [])) == warned, result.get("warnings")
    assert result.get("unconfirmed", []) == ([WARNED_II] if warned else [])


# Issue #567's rule 4: where the play is on a network the pass does not write, the refusal offers, by what this edge
# serves on each network the pass writes, only the ways that keep the play's connection, each followed below.
REFUSED_OPENING = (
    "the play reaches this edge on network 1, this edge's only HOST network in a tenant with rest_api_enabled on, which the replay's "
    "tenant 1 pass does not write before it creates tenant it-second, so the baseline's step 2 would refuse the create "
    "after the destroy. "
)
DECLARED_OPENING = (
    "qumulo_management_network names network 1, but the replay's tenant 1 pass writes only network 0 before it creates "
    "tenant it-second, and the baseline's step 3 adds network 1 only after that create, so the baseline's step 2 would "
    "refuse the create after the destroy. "
)
SWITCH_ON_WAY = (
    "Nor can this play reach this edge on network 0, which the pass writes, since this edge's tenant {t} holds it with "
    "rest_api_enabled off. Turn rest_api_enabled on for {t} on this edge first, with a baseline run that sets "
    "rest_api_enabled: true on {t}, and sets qumulo_management_network to {n}; keep it on for the rebuild, and set qumulo_api_host "
    "to an address on network 0 and qumulo_management_network to [0]. Where the controller has no route to network 0, or "
    "{t}'s REST is to stay off, "
)
EMPTY_WAY = (
    "the row for this message in docs/reference/troubleshooting.md gives a way that keeps the play on {n}, at the cost of moving network 0 to {t} "
    "until a later run moves it back"
)
OFF_ROW = SWITCH_ON_WAY.format(t="it-one", n="[1]") + EMPTY_WAY.format(n="network 1", t="it-second")
SERVED_ROW = (
    "Name the network of tenant 1 that qumulo_api_host is on, or, if the play reaches the edge on network 1, set "
    "qumulo_api_host to an address on network 0 for the rebuild and qumulo_management_network to [0]"
)
LISTED_UNDER_IT_ONE = "list network 1 under it-one, which holds it on this edge"
# This edge's tenant 1 holds the play's network 1, and it-second network 0.
SWAPPED = {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", 2), host_network(1, "second", 1)]}
SWAPPED_OFF = (tenant(1, "it-one", networks=[1]), tenant(2, "it-second", networks=[0], rest_api_enabled=False))
SWAPPED_ON = (tenant(1, "it-one", networks=[1]), tenant(2, "it-second", networks=[0]))
UNBOUND_ROW = (
    "Nor can this play reach this edge on network 0, which the pass writes, since this edge holds it in no tenant, and with "
    "two or more tenants REST listens only on the networks of a tenant that turns it on. "
)
BIND_FIRST = (
    "Bind it first, with a baseline run on this edge of the inventory as it stands and qumulo_management_network: [1]; then set "
    "qumulo_api_host to an address on network 0 for the rebuild and qumulo_management_network to [0]. Where the controller has no "
    "route to network 0, "
)
# The bind run leaves it-one's switch off, by the inventory or, where the inventory leaves it unset, by this edge.
BIND_FIRST_SWITCH_ON = (
    "Bind it first, with a baseline run on this edge that sets rest_api_enabled: true on it-one, and sets qumulo_management_network to "
    "[1]; keep it on for the rebuild, and set qumulo_api_host to an address on network 0 and qumulo_management_network to [0]. "
    "Where the controller has no route to network 0, or it-one's REST is to stay off, "
)
UNBOUND_OFF_TENANTS = (tenant(1, "it-one", rest_api_enabled=False), UNBOUND_TENANTS[1])
# The inventory renames tenants of this edge, so a remedy names each as the inventory does (the review's H2): this edge's
# tenant 1 is still Default and holds the play's network 1, or its second tenant is old-second and holds network 0.
DEFAULT_NAMED = (tenant(1, "Default", networks=[1]), tenant(2, "it-second", networks=[0], rest_api_enabled=False))
OLD_SECOND = (tenant(1, "it-one", networks=[1]), tenant(2, "old-second", networks=[0], rest_api_enabled=False))
RENAMED_SECOND = [OWN_HOSTS_ON[0], {**OWN_HOSTS_ON[1], "previous_name": "old-second"}]

OFF_HOLDER = (
    tenant(1, "it-one", rest_api_enabled=False),
    tenant(2, "it-second", networks=[0], rest_api_enabled=False),
    tenant(3, "it-third", networks=[1]),
)
INV_HOLDER = [
    {"name": "it-one", "previous_name": "Default", "networks": [HOST0]},
    {"name": "it-second", "networks": []},
    {"name": "it-third", "networks": [HOST1]},
]
SECOND_OFF_INV = [OWN_HOSTS_ON[0], {**OWN_HOSTS_ON[1], "rest_api_enabled": False}]
ABSENT_HOLDER = (tenant(1, "it-one", networks=[1]), tenant(2, "it-second", networks=[0], rest_api_enabled=False))
INV_ABSENT = [OWN_HOSTS_ON[0], {"name": "it-second", "state": "absent"}, {"name": "it-third", "networks": [HOST1], **REST}]


@pytest.mark.parametrize(
    ("edge", "document", "tenants", "management", "remedy"),
    [
        pytest.param(IT_ONE_OFF, TWO_HOSTS, OWN_HOSTS_ON, None, REFUSED_OPENING + OFF_ROW, id="off"),
        pytest.param(IT_ONE_OFF, TWO_HOSTS, OWN_HOSTS_ON, [1], DECLARED_OPENING + OFF_ROW, id="off, declared"),
        pytest.param(
            SWAPPED_OFF,
            SWAPPED,
            OWN_HOSTS_ON,
            None,
            REFUSED_OPENING + SWITCH_ON_WAY.format(t="it-second", n="[1]") + LISTED_UNDER_IT_ONE.replace(", which", " instead, which"),
            id="off, tenant 1 holding the play's network",
        ),
        pytest.param(SWAPPED_ON, SWAPPED, OWN_HOSTS_ON, [1], f"{DECLARED_OPENING}{SERVED_ROW}; or {LISTED_UNDER_IT_ONE}", id="served, tenant 1 holding it"),
        pytest.param(
            UNBOUND_TENANTS,
            UNBOUND_0,
            OWN_HOSTS_ON,
            None,
            REFUSED_OPENING + UNBOUND_ROW + BIND_FIRST + EMPTY_WAY.format(n="network 1", t="it-second"),
            id="in no tenant",
        ),
        pytest.param(
            UNBOUND_OFF_TENANTS,
            UNBOUND_0,
            OWN_HOSTS_ON,
            None,
            REFUSED_OPENING + UNBOUND_ROW + BIND_FIRST + EMPTY_WAY.format(n="network 1", t="it-second"),
            id="in no tenant, the inventory turning this edge's tenant 1 REST on",
        ),
        pytest.param(
            UNBOUND_TENANTS,
            UNBOUND_0,
            REST_OFF,
            None,
            REFUSED_OPENING + UNBOUND_ROW + BIND_FIRST_SWITCH_ON + EMPTY_WAY.format(n="network 1", t="it-second"),
            id="in no tenant, the inventory's tenant 1 REST off",
        ),
        pytest.param(
            UNBOUND_TENANTS,
            UNBOUND_0,
            [{**REST_OFF[0], "rest_api_enabled": "false"}, REST_OFF[1]],
            None,
            REFUSED_OPENING + UNBOUND_ROW + BIND_FIRST_SWITCH_ON + EMPTY_WAY.format(n="network 1", t="it-second"),
            id="in no tenant, the inventory's tenant 1 REST off as a string, which tenancy_plan reads as off",
        ),
        pytest.param(
            UNBOUND_OFF_TENANTS,
            UNBOUND_0,
            OWN_HOSTS,
            None,
            REFUSED_OPENING + UNBOUND_ROW + BIND_FIRST_SWITCH_ON + EMPTY_WAY.format(n="network 1", t="it-second, with rest_api_enabled on,"),
            id="in no tenant, this edge's tenant 1 REST off and the inventory silent",
        ),
        pytest.param(
            (tenant(1, "Default"), UNBOUND_TENANTS[1]),
            UNBOUND_0,
            REST_OFF,
            None,
            REFUSED_OPENING
            + UNBOUND_ROW
            + BIND_FIRST_SWITCH_ON.replace("true on it-one", "true on it-one (Default on this edge)", 1)
            + EMPTY_WAY.format(n="network 1", t="it-second"),
            id="in no tenant, the inventory's tenant 1 REST off and renaming it",
        ),
        pytest.param(
            THREE_TENANTS,
            THREE_HOSTS,
            OWN_THREE,
            None,
            "the play reaches this edge on one of networks 1 and 2, this edge's HOST networks in a tenant with rest_api_enabled on, neither of which the "
            "replay's tenant 1 pass writes before it creates tenants it-second and it-third, so the baseline's step 2 would refuse the "
            "create after the destroy. "
            + SWITCH_ON_WAY.format(t="it-one", n="[1]").replace(
                "qumulo_management_network to [1]", "qumulo_management_network to the one of networks 1 and 2 qumulo_api_host is on"
            )
            + EMPTY_WAY.format(n="the network it is on", t="that network's tenant"),
            id="two candidates",
        ),
        pytest.param(
            DEFAULT_NAMED,
            SWAPPED,
            OWN_HOSTS_ON,
            None,
            REFUSED_OPENING
            + SWITCH_ON_WAY.format(t="it-second", n="[1]")
            + "list network 1 under it-one (Default on this edge) instead, which holds it on this edge",
            id="off, tenant 1 holding the play's network, renamed by the inventory",
        ),
        pytest.param(
            OLD_SECOND,
            SWAPPED,
            RENAMED_SECOND,
            None,
            REFUSED_OPENING
            + SWITCH_ON_WAY.format(t="it-second", n="[1]").replace("it-second holds", "it-second (old-second on this edge) holds")
            + LISTED_UNDER_IT_ONE.replace(", which", " instead, which"),
            id="off, the second tenant renamed by the inventory",
        ),
        # The run binds network 0 to the tenant the inventory lists it under, not to its holder here, and network 1 to its
        # own, each of which needs its switch on (the review's R2-2).
        pytest.param(
            OFF_HOLDER,
            TWO_HOSTS,
            INV_HOLDER,
            None,
            REFUSED_OPENING.replace("tenant it-second", "tenants it-second and it-third")
            + SWITCH_ON_WAY.format(t="it-one", n="[1]")
            .replace("tenant it-one holds", "tenant it-second holds")
            .replace("on for it-one on", "on for it-one, the tenant the inventory lists network 0 under, on")
            + EMPTY_WAY.format(n="network 1", t="it-third, with rest_api_enabled on,"),
            id="off, the inventory listing network 0 under another tenant",
        ),
        pytest.param(
            SWAPPED_OFF,
            SWAPPED,
            SECOND_OFF_INV,
            None,
            REFUSED_OPENING + SWITCH_ON_WAY.format(t="it-second", n="[1]") + LISTED_UNDER_IT_ONE.replace(", which", " instead, which"),
            id="off, the inventory turning off the tenant it lists the play's network under",
        ),
        pytest.param(
            ABSENT_HOLDER,
            SWAPPED,
            INV_ABSENT,
            None,
            REFUSED_OPENING.replace("tenant it-second", "tenant it-third")
            + "Nor can this play reach this edge on network 0, which the pass writes, since this edge's tenant it-second holds it with "
            "rest_api_enabled off. Run the baseline on this edge first, of the inventory as it stands and qumulo_management_network: [1]; "
            "then set qumulo_api_host to an address on network 0 for the rebuild and qumulo_management_network to [0]. Where the controller "
            "has no route to network 0, list network 1 under it-one instead, which holds it on this edge",
            id="off, the holder declared absent",
        ),
        pytest.param(
            UNBOUND_TENANTS,
            UNBOUND_0,
            SECOND_OFF_INV,
            None,
            REFUSED_OPENING
            + UNBOUND_ROW
            + BIND_FIRST_SWITCH_ON.replace("it-one", "it-second")
            + EMPTY_WAY.format(n="network 1", t="it-second, with rest_api_enabled on,"),
            id="in no tenant, the inventory turning off the tenant it lists the play's network under",
        ),
    ],
)
def test_a_play_on_an_unwritten_network_is_offered_only_what_this_edge_serves(fake_api, run_module, edge, document, tenants, management, remedy):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(0, 1, 2), optional=True)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    assert result["failed"]
    assert result["msg"] == remedy


def test_the_refusal_names_the_switch_the_play_s_port_needs(fake_api, run_module):
    """With qumulo_cluster_port 443 the play's REST is served by web_ui_enabled, which the opening names as the remedy
    does (the review's F4)."""
    fake = fake_api()
    expect_edge(fake, tenants=(tenant(1, "it-one", networks=[0], web_ui_enabled=False), tenant(2, "it-second", networks=[1])), network=TWO_HOSTS)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "cluster_port": 443, "tenants": OWN_HOSTS_ON, "network_declared": True, "ignore_drift": True})

    assert result["msg"] == (
        REFUSED_OPENING.replace("rest_api_enabled", "web_ui_enabled") + SWITCH_ON_WAY.format(t="it-one", n="[1]").replace("rest_api_enabled", "web_ui_enabled")
    ) + EMPTY_WAY.format(n="network 1", t="it-second")


# Networks 0 and 2, which the pass writes, are in two tenants with REST off (the review's F8).
TWO_OFF = (
    tenant(1, "it-one", networks=[0], rest_api_enabled=False),
    tenant(2, "it-second", networks=[1]),
    tenant(3, "it-third", networks=[2], rest_api_enabled=False),
)
LISTS_0_AND_2 = [{**OWN_THREE[0], "networks": [HOST0, HOST2]}, OWN_THREE[1], {**OWN_THREE[2], "networks": []}]


@pytest.mark.parametrize(
    ("edge", "tenants", "remedy"),
    [
        pytest.param(
            TWO_OFF,
            LISTS_0_AND_2,
            # The run binds both to it-one, the tenant the inventory lists them under, so only its switch is named (R2-2).
            "Nor can this play reach this edge on networks 0 and 2, which the pass writes, since this edge's tenants it-one and it-third "
            "hold them with rest_api_enabled off. Turn rest_api_enabled on for it-one on this edge first, with a baseline run that sets "
            "rest_api_enabled: true on it-one, and sets qumulo_management_network to [1]; keep it on for the rebuild, and set qumulo_api_host to an "
            "address on one of networks 0 and 2 and qumulo_management_network to that network's id. Where the controller has no route to "
            "networks 0 and 2, or it-one's REST is to stay off, the row for this message in docs/reference/troubleshooting.md gives a way that keeps "
            "the play on network 1, at the cost of moving networks 0 and 2 to it-second until a later run moves them back",
            id="two tenants with the switch off",
        ),
        pytest.param(
            TWO_HOST_TENANTS,
            [{**OWN_HOSTS_ON[0], "networks": [{**HOST0, "id": 5}]}, OWN_HOSTS_ON[1]],
            "This edge does not hold network 5, which the pass writes, so this play cannot reach it there. If the inventory lists the one "
            "of networks 0 and 1 qumulo_api_host is on under another id, set qumulo_management_network to that id; otherwise",
            id="two candidates, the renumber clause",
        ),
    ],
)
def test_the_refusal_s_plural_forms(fake_api, run_module, edge, tenants, remedy):
    fake = fake_api()
    document = THREE_HOSTS if len(edge) == 3 else TWO_HOSTS
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(*(item["id"] for item in document["frontend_networks"])), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert remedy in result["msg"], result["msg"]


# The `networks: []` way names this edge's holder of the play's network, unless the inventory declares it absent: then
# the tenant the inventory lists that network under, or any other tenant it keeps; each with the switch on where the
# inventory does not set it, since the replay creates the tenant (the review's R2-3).
ONE_ON = {"name": "it-one", "previous_name": "Default", **REST}
ABSENT_SECOND = {"name": "it-second", "state": "absent"}
THIRD_LISTS_1 = [{**ONE_ON, "networks": [HOST0]}, ABSENT_SECOND, {"name": "it-third", "networks": [HOST1], **REST}]
THREE_ONE_OFF = (*IT_ONE_OFF, tenant(3, "it-third", networks=[2], rest_api_enabled=False))


@pytest.mark.parametrize(
    ("edge", "tenants", "remedy"),
    [
        pytest.param(
            IT_ONE_OFF,
            THIRD_LISTS_1,
            REFUSED_OPENING.replace("tenant it-second", "tenant it-third")
            + SWITCH_ON_WAY.format(t="it-one", n="[1]")
            + EMPTY_WAY.format(n="network 1", t="it-third"),
            id="the tenant the inventory lists it under",
        ),
        pytest.param(
            IT_ONE_OFF,
            [*THIRD_LISTS_1[:2], {**THIRD_LISTS_1[2], "rest_api_enabled": False}],
            EMPTY_WAY.format(n="network 1", t="it-third, with rest_api_enabled on,"),
            id="the tenant the inventory lists it under, its switch off",
        ),
        pytest.param(
            THREE_ONE_OFF,
            [{**ONE_ON, "networks": [HOST0]}, ABSENT_SECOND, {"name": "it-third", "networks": [HOST2], **REST}],
            EMPTY_WAY.format(n="network 1", t="a tenant other than tenant 1 that the inventory keeps, with rest_api_enabled on,"),
            id="listed under no tenant",
        ),
    ],
)
def test_the_networks_none_way_names_a_tenant_the_inventory_keeps(fake_api, run_module, edge, tenants, remedy):
    fake = fake_api()
    document = THREE_HOSTS if len(edge) == 3 else TWO_HOSTS
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(*(item["id"] for item in document["frontend_networks"])), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"].endswith(remedy), result["msg"]


def networks_none_way(names, rest=True):
    """The `networks: []` way: tenant 1 holds none, and the play's tenant, the first of names, every network of this edge."""
    first = {"name": "it-one", "previous_name": "Default", "networks": [], **REST, "rest_api_enabled": rest}
    return [first, {"name": names[0], "networks": [HOST0, HOST1], **REST}, *({"name": name, "networks": [HOST2], **REST} for name in names[1:])]


MOVED_0 = [{"area": "tenant_networks", "tenant": "it-one", "name": "0 (Default)", "declared_absent": False}]
LISTED_FIVE = [
    {"name": "it-one", "previous_name": "Default", "networks": [{"id": 5, "name": "five", "type": "HOST"}, HOST1]},
    {"name": "it-second", "networks": []},
]


@pytest.mark.parametrize(
    ("edge", "document", "tenants", "management", "found", "drift"),
    [
        pytest.param(IT_ONE_OFF, TWO_HOSTS, networks_none_way(["it-second"]), [1], [1], MOVED_0, id="networks: [], from tenant 1's REST off"),
        pytest.param(IT_ONE_OFF, TWO_HOSTS, networks_none_way(["it-second"], False), [1], [1], MOVED_0, id="networks: [], tenant 1's REST off throughout"),
        pytest.param(TWO_HOST_TENANTS, TWO_HOSTS, networks_none_way(["it-second"]), [1], [1], MOVED_0, id="networks: [], the served row's pointer"),
        pytest.param(TWO_HOST_TENANTS, TWO_HOSTS, networks_none_way(["it-second"], False), [1], [1], MOVED_0, id="networks: [], the pointer, REST off"),
        pytest.param(UNBOUND_TENANTS, UNBOUND_0, networks_none_way(["it-second"]), [1], [1], [], id="networks: [], from a network in no tenant"),
        pytest.param(
            UNBOUND_TENANTS,
            UNBOUND_0,
            networks_none_way(["it-second"], False),
            [1],
            [1],
            [],
            id="networks: [], from a network in no tenant, tenant 1's REST off throughout",
        ),
        pytest.param(THREE_TENANTS, THREE_HOSTS, networks_none_way(["it-second", "it-third"]), [1], [1], MOVED_0, id="networks: [], two candidates"),
        pytest.param(
            THREE_TENANTS,
            THREE_HOSTS,
            networks_none_way(["it-second", "it-third"], False),
            [1],
            [1],
            MOVED_0,
            id="networks: [], two candidates, tenant 1's REST off throughout",
        ),
        pytest.param(SWAPPED_OFF, SWAPPED, TWO_WRITTEN, None, [1], None, id="the play's network listed under tenant 1, off"),
        pytest.param(SWAPPED_ON, SWAPPED, TWO_WRITTEN, [1], [1], None, id="the play's network listed under tenant 1, served"),
        pytest.param(HOSTED_TENANTS, HOSTED, LISTED_FIVE, [5], [5], None, id="absent, renumbered"),
        pytest.param(
            HOSTED_TENANTS, HOSTED, [{**LISTED_FIVE[0], "networks": [HOST0, *LISTED_FIVE[0]["networks"]]}, LISTED_FIVE[1]], None, [0], None, id="absent, listed"
        ),
        pytest.param(DEFAULT_NAMED, SWAPPED, TWO_WRITTEN, None, [1], None, id="the play's network listed under tenant 1, renamed by the inventory"),
        pytest.param(
            IT_ONE_OFF,
            TWO_HOSTS,
            [{**ONE_ON, "networks": []}, ABSENT_SECOND, {"name": "it-third", "networks": [HOST0, HOST1], **REST}],
            [1],
            [1],
            None,
            id="networks: [], under the tenant the inventory lists the play's network under",
        ),
        pytest.param(
            THREE_ONE_OFF,
            THREE_HOSTS,
            [{**ONE_ON, "networks": []}, ABSENT_SECOND, {"name": "it-third", "networks": [HOST0, HOST1, HOST2], **REST}],
            [1],
            [1],
            None,
            id="networks: [], under another tenant the inventory keeps",
        ),
    ],
)
def test_each_way_the_refusal_of_an_unwritten_play_network_offers_passes_when_followed(fake_api, run_module, edge, document, tenants, management, found, drift):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(*{0, 1, *found}), optional=True)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    assert not result.get("failed"), result["msg"]
    assert result["management_network"] == found
    assert not result.get("warnings"), result["warnings"]
    if drift is not None:
        # Exactly the drift the way names, and nothing the replay's own step 2 refuses, with tenant 1's REST on or off.
        assert result["drift"] == drift
        assert step_2_refusals(run_module, tenants, management, ANSWERED_0_1, {}) == []


def edge_option(tenants, held_by, addresses=(PLAY_ADDRESS,)):
    """plan's cluster option for a host-managed edge of HOST networks 0 and 1, or 0, 1 and 2: tenants is each tenant's
    (name, rest_api_enabled) in id order, held_by each network's tenant index, or None for none; the status lists
    addresses."""
    entries = [{**plan_tenant(name), "id": index + 1, "rest_api_enabled": rest} for index, (name, rest) in enumerate(tenants)]
    for network_id, index in held_by.items():
        if index is not None:
            entries[index]["networks"].append(network_id)
    document = {
        "managed_interfaces": None,
        "frontend_networks": [
            hosted_after_pass(network_id, ("Default", "second", "third")[network_id], None if index is None else tenants[index][0])
            for network_id, index in held_by.items()
        ],
    }
    first = entries[0]["name"]
    factory = {"smb_shares": [{"share_name": "Files", "tenant": first}], "nfs_exports": [{"export_path": "/", "tenant": first}]}
    return {
        "tenants": entries,
        "network": document,
        **factory,
        "nfs_overrides": {},
        "nfs_settings": {},
        "status": network_status(*held_by, host_addresses=addresses),
    }


SECOND_ADDRESS = "192.0.2.10"  # this edge's host address on network 0, beside the play's on network 1
BOTH_ADDRESSES = (SECOND_ADDRESS, PLAY_ADDRESS)
NO_NETWORK_CARRIES = "No network on the cluster carries 192.0.2.11"
THREE_OFF_EDGE = edge_option([("it-one", False), ("it-second", True), ("it-third", True)], {0: 0, 1: 1, 2: 2})
ALL_THREE_ON = (tenant(1, "it-one", networks=[0]), tenant(2, "it-second", networks=[1]), tenant(3, "it-third", networks=[2]))


@pytest.mark.parametrize(
    ("cluster", "tenants", "api_host", "management", "refused"),
    [
        # The switch-on way's first run, on this edge, and its last, on the rebuilt edge, which turns the switch off again.
        pytest.param(edge_option([("it-one", False), ("it-second", True)], {0: 0, 1: 1}), OWN_HOSTS_ON, PLAY_ADDRESS, [1], None, id="switch on"),
        pytest.param(
            edge_option([("it-one", False), ("it-second", True)], {0: 0, 1: 1}), OWN_HOSTS_ON, PLAY_ADDRESS, None, NO_NETWORK_CARRIES, id="switch on, unset"
        ),
        pytest.param(edge_option([("it-one", True), ("it-second", True)], {0: 0, 1: 1}, BOTH_ADDRESSES), REST_OFF, PLAY_ADDRESS, [1], None, id="switch off"),
        pytest.param(
            edge_option([("it-one", True), ("it-second", True)], {0: 0, 1: 1}, BOTH_ADDRESSES),
            REST_OFF,
            SECOND_ADDRESS,
            [0],
            "Setting rest_api_enabled: false on tenant it-one would leave network 0 (Default)",
            id="switch off, the play left on network 0",
        ),
        # The switch-on way's first run where two networks the pass does not write are in tenants with REST on: either
        # is the play's, and only naming it lets step 2 place the play.
        pytest.param(THREE_OFF_EDGE, OWN_THREE, PLAY_ADDRESS, [1], None, id="switch on, three networks, [1]"),
        pytest.param(THREE_OFF_EDGE, OWN_THREE, PLAY_ADDRESS, [2], None, id="switch on, three networks, [2]"),
        pytest.param(THREE_OFF_EDGE, OWN_THREE, PLAY_ADDRESS, None, NO_NETWORK_CARRIES, id="switch on, three networks, unset"),
        # After the `networks: []` way, the run that moves network 0 back, with tenant 1's REST on or off.
        pytest.param(edge_option([("it-one", True), ("it-second", True)], {0: 1, 1: 1}), OWN_HOSTS_ON, PLAY_ADDRESS, [1], None, id="moved back"),
        pytest.param(edge_option([("it-one", True), ("it-second", True)], {0: 1, 1: 1}), REST_OFF, PLAY_ADDRESS, [1], None, id="moved back, REST off"),
        pytest.param(
            edge_option([("it-one", True), ("it-second", True)], {0: 1, 1: 1}), REST_OFF, PLAY_ADDRESS, None, NO_NETWORK_CARRIES, id="moved back, unset"
        ),
        # The way for a network this edge holds in no tenant: bind it first, with the switch the play needs on in the run
        # where this edge has it off; the rebuild from network 0 after it is the switch-on way's.
        pytest.param(edge_option([("it-one", True), ("it-second", True)], {0: None, 1: 1}), OWN_HOSTS_ON, PLAY_ADDRESS, [1], None, id="bind first"),
        pytest.param(
            edge_option([("it-one", False), ("it-second", True)], {0: None, 1: 1}), OWN_HOSTS_ON, PLAY_ADDRESS, [1], None, id="bind first, switch on in the run"
        ),
        # The switch-on way's first run where the inventory lists network 0 under a tenant other than its holder here: the
        # switch it turns on is that tenant's; and where it turns off the tenant it lists the play's network under, which
        # the run must turn on too (the review's R2-2).
        pytest.param(
            edge_option([("it-one", False), ("it-second", False), ("it-third", True)], {0: 1, 1: 2}),
            [{**INV_HOLDER[0], "rest_api_enabled": True}, *INV_HOLDER[1:]],
            PLAY_ADDRESS,
            [1],
            None,
            id="switch on, the tenant the inventory lists network 0 under",
        ),
        pytest.param(edge_option([("it-one", True), ("it-second", False)], {0: 1, 1: 0}), OWN_HOSTS_ON, PLAY_ADDRESS, [1], None, id="switch on, both"),
        pytest.param(
            edge_option([("it-one", True), ("it-second", False)], {0: 1, 1: 0}),
            SECOND_OFF_INV,
            PLAY_ADDRESS,
            [1],
            "would leave network 1 (second) in tenant it-second with rest_api_enabled off",
            id="the inventory as it stands, the play's tenant off",
        ),
        pytest.param(
            edge_option([("it-one", True), ("it-second", True)], {0: None, 1: 1}),
            SECOND_OFF_INV,
            PLAY_ADDRESS,
            [1],
            "Setting rest_api_enabled: false on tenant it-second would leave network 1 (second)",
            id="bind first, the inventory as it stands, the play's tenant off",
        ),
        pytest.param(
            edge_option([("it-one", True), ("it-second", False)], {0: 1, 1: 0}), INV_ABSENT, PLAY_ADDRESS, [1], None, id="the plain run, the holder absent"
        ),
        # The switch-on way's first run where the inventory renames the tenant whose switch it turns on.
        pytest.param(
            edge_option([("it-one", True), ("old-second", False)], {0: 1, 1: 0}), RENAMED_SECOND, PLAY_ADDRESS, [1], None, id="switch on, the tenant renamed"
        ),
    ],
)
def test_the_baseline_runs_of_the_ways_through_refuse_only_what_they_say(run_module, cluster, tenants, api_host, management, refused):
    args = {"api_host": api_host, "tenants": tenants, "management_network": management, "cluster": cluster}

    refusals = [refusal["message"] for refusal in run_module(tenancy_plan_module, args).get("refusals", [])]

    if refused is None:
        assert refusals == []
        assert verdict_messages(run_module, args, ("3a", "3", "3b", "20a")) == []
    else:
        assert any(refused in refusal for refusal in refusals), refusals


@pytest.mark.parametrize(
    ("edge", "document", "tenants", "refused"),
    [
        pytest.param(TWO_HOST_TENANTS, TWO_HOSTS, OWN_HOSTS_ON, None, id=""),
        pytest.param(TWO_HOST_TENANTS, TWO_HOSTS, REST_OFF, REST_OFF_REFUSED.format(shown=""), id="the switch off again"),
        pytest.param(ALL_THREE_ON, THREE_HOSTS, OWN_THREE, None, id="three networks"),
        pytest.param(
            (tenant(1, "it-one", networks=[0]), tenant(2, "it-second", rest_api_enabled=False), tenant(3, "it-third", networks=[1])),
            {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", 1), host_network(1, "second", 3)]},
            [{**INV_HOLDER[0], "rest_api_enabled": True}, *INV_HOLDER[1:]],
            None,
            id="after the run that turns on the tenant the inventory lists network 0 under",
        ),
        pytest.param(
            (tenant(1, "it-one", networks=[0]), tenant(2, "it-third", networks=[1])),
            TWO_HOSTS,
            INV_ABSENT,
            None,
            id="after the plain run, the holder deleted",
        ),
    ],
)
def test_the_switch_on_way_s_rebuild_from_the_written_network_passes(fake_api, run_module, edge, document, tenants, refused):
    """After the first run of the switch-on way, or the bind-first run, which binds network 0 to tenant 1 with its switch
    on, this edge serves REST on network 0, which the pass writes."""
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(*(item["id"] for item in document["frontend_networks"]), host_addresses=BOTH_ADDRESSES), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "api_host": SECOND_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": [0]},
    )

    assert result.get("msg") == refused
    assert result["management_network"] == [0]
    assert not result.get("warnings")


# Network 0 listed in qumulo_network.frontend_networks with no tenant, as capture writes a network no tenant holds: the
# pass writes it into tenant 1, and a bind run binds it to this edge's tenant 1 only where its entry names that tenant
# (the review's R2-1).
FLAT_0 = {"frontend_networks": [HOST0]}
FLAT_TENANTS = [{"name": "it-one", "previous_name": "Default", "networks": [], **REST}, OWN_HOSTS_ON[1]]
FLAT_KEYED = "gives network 0 `tenant: it-one` in its qumulo_network.frontend_networks entry"
FLAT_BIND = (
    f"Bind it first, with a baseline run on this edge that {FLAT_KEYED} and qumulo_management_network: [1]; then, with that `tenant` key kept or "
    "dropped, set qumulo_api_host to an address on network 0 for the rebuild and qumulo_management_network to [0]. Where the controller has no route "
    "to network 0, "
)
FLAT_BIND_SWITCH_ON = (
    f"Bind it first, with a baseline run on this edge that {FLAT_KEYED}, sets rest_api_enabled: true on it-one, and sets qumulo_management_network to [1]; "
    "keep it on for the rebuild, with that `tenant` key kept or dropped, and set qumulo_api_host to an address on network 0 and "
    "qumulo_management_network to [0]. Where the controller has no route to network 0, or it-one's REST is to stay off, "
)
FLAT_REST_OFF = [{**FLAT_TENANTS[0], "rest_api_enabled": False}, FLAT_TENANTS[1]]
UNBOUND_0_2 = {"managed_interfaces": None, "frontend_networks": [*UNBOUND_0["frontend_networks"], host_network(2, "third", None)]}


@pytest.mark.parametrize(
    ("edge", "tenants", "remedy"),
    [
        pytest.param(UNBOUND_TENANTS, FLAT_TENANTS, FLAT_BIND, id="switch on"),
        pytest.param(UNBOUND_TENANTS, FLAT_REST_OFF, FLAT_BIND_SWITCH_ON, id="the inventory's switch off"),
        pytest.param(UNBOUND_OFF_TENANTS, [{**FLAT_TENANTS[0], "rest_api_enabled": None}, FLAT_TENANTS[1]], FLAT_BIND_SWITCH_ON, id="this edge's switch off"),
        pytest.param(
            (tenant(1, "Default"), UNBOUND_TENANTS[1]),
            FLAT_REST_OFF,
            FLAT_BIND_SWITCH_ON.replace("`tenant: it-one`", "`tenant: it-one` (Default on this edge)"),
            id="tenant 1 renamed",
        ),
    ],
)
def test_the_bind_first_way_gives_a_flat_network_with_no_tenant_this_edge_s_tenant_1(fake_api, run_module, edge, tenants, remedy):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=UNBOUND_0)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network": FLAT_0, "network_declared": True, "ignore_drift": True})

    assert result["msg"] == REFUSED_OPENING + UNBOUND_ROW + remedy + EMPTY_WAY.format(n="network 1", t="it-second")


def test_the_bind_first_way_names_a_flat_network_beside_a_listed_one(fake_api, run_module):
    """Networks 0, flat, and 2, under tenant 1 with its switch off, both in no tenant here: each is bound to tenant 1."""
    fake = fake_api()
    expect_edge(fake, tenants=UNBOUND_OFF_TENANTS, network=UNBOUND_0_2)
    fake.serve("/v3/network/status", network_status(0, 1, 2), optional=True)
    tenants = [{**FLAT_REST_OFF[0], "networks": [HOST2]}, FLAT_REST_OFF[1]]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network": FLAT_0, "network_declared": True, "ignore_drift": True})

    assert result["msg"].startswith(
        REFUSED_OPENING
        + "Nor can this play reach this edge on networks 0 and 2, which the pass writes, since this edge holds them in no tenant, and with two or more "
        f"tenants REST listens only on the networks of a tenant that turns it on. Bind them first, with a baseline run on this edge that {FLAT_KEYED}, "
        "sets rest_api_enabled: true on it-one, and sets qumulo_management_network to [1]"
    ), result["msg"]


def test_the_bind_first_way_names_no_tenant_where_the_inventory_declares_tenant_1_absent(fake_api, run_module):
    fake = fake_api()
    expect_edge(fake, tenants=UNBOUND_TENANTS, network=UNBOUND_0)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)
    tenants = [{"name": "it-one", "state": "absent"}, {**OWN_HOSTS_ON[1], "networks": []}]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network": FLAT_0, "network_declared": True, "ignore_drift": True})

    assert "gives network 0 a `tenant` that the inventory keeps, with rest_api_enabled on, in its qumulo_network.frontend_networks entry" in result["msg"]


@pytest.mark.parametrize("network", [{"frontend_networks": [{**HOST0, "tenant": "it-one"}]}, FLAT_0], ids=["the key kept", "the key dropped"])
def test_the_bind_first_run_of_a_flat_network_binds_it_and_the_rebuild_from_it_passes(fake_api, run_module, network):
    cluster = edge_option([("it-one", True), ("it-second", True)], {0: None, 1: 1})
    args = {"api_host": PLAY_ADDRESS, "tenants": FLAT_TENANTS, "network": {"frontend_networks": [{**HOST0, "tenant": "it-one"}]}, "cluster": cluster}

    bound = run_module(tenancy_plan_module, {**args, "management_network": [1]})

    assert bound["refusals"] == []
    assert bound["bindings"] == {"0": "it-one", "1": "it-second"}
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=TWO_HOSTS)
    fake.serve("/v3/network/status", network_status(0, 1, host_addresses=BOTH_ADDRESSES), optional=True)
    rebuild = {**CONNECTION, "api_host": SECOND_ADDRESS, "tenants": FLAT_TENANTS, "network": network, "network_declared": True, "management_network": [0]}

    result = run_module(edge_rebuild_preflight, rebuild)

    assert not result.get("failed"), result["msg"]
    assert not result.get("warnings")


def test_the_switch_on_way_gives_a_flat_network_held_by_another_tenant_tenant_1_s_key(fake_api, run_module):
    """The run would leave network 0, flat with no tenant, in it-second, which holds it here; the rebuild's pass writes it
    into tenant 1, so the run moves it there with the key, and turns on tenant 1's switch, off here."""
    fake = fake_api()
    expect_edge(fake, tenants=OFF_HOLDER, network=TWO_HOSTS)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)
    tenants = [FLAT_TENANTS[0], {"name": "it-second", "networks": [], **REST}, {"name": "it-third", "networks": [HOST1], **REST}]

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network": FLAT_0, "network_declared": True, "ignore_drift": True})

    assert result["msg"] == (
        REFUSED_OPENING.replace("tenant it-second", "tenants it-second and it-third")
        + "Nor can this play reach this edge on network 0, which the pass writes, since this edge's tenant it-second holds it with rest_api_enabled "
        f"off. Turn rest_api_enabled on for it-one on this edge first, with a baseline run that {FLAT_KEYED}, sets rest_api_enabled: true on it-one, "
        "and sets qumulo_management_network to [1]; keep it on for the rebuild, with that `tenant` key kept or dropped, and set qumulo_api_host to an "
        "address on network 0 and qumulo_management_network to [0]. Where the controller has no route to network 0, or it-one's REST is to stay "
        "off, " + EMPTY_WAY.format(n="network 1", t="it-third")
    )


# The inventory lists network 1, the play's, nowhere, so a run on this edge that names it would remove it, which step 2
# refuses: the way's run lists it where this edge holds it, for that run alone (the review's R2-7, in both branches).
DROPS_1 = [OWN_HOSTS_ON[0], {**OWN_HOSTS_ON[1], "networks": []}]


@pytest.mark.parametrize(
    ("edge", "document", "clause"),
    [
        pytest.param(IT_ONE_OFF, TWO_HOSTS, "qumulo_management_network to [1], listing network 1 under it-second for that run; keep it on", id="switch on"),
        pytest.param(UNBOUND_TENANTS, UNBOUND_0, "qumulo_management_network: [1], listing network 1 under it-second for that run; then set", id="bind first"),
    ],
)
def test_a_way_s_run_lists_the_play_s_network_the_inventory_drops_for_that_run(fake_api, run_module, edge, document, clause):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": DROPS_1, "network_declared": True, "ignore_drift": True})

    assert clause in result["msg"], result["msg"]


# The inventory lists network 0 under it-third, leaves it-third's switch unset and lists network 1 nowhere. A run on this
# edge leaves the switch as this edge has it, but the rebuild's replay creates it-third with it off, so the way's run
# sets it on and the rebuild keeps it on (the review's R3-2).
THIRD_LISTS_0 = [
    {"name": "it-one", "previous_name": "Default", "networks": [], **REST},
    {"name": "it-second", "networks": [], **REST},
    {"name": "it-third", "networks": [HOST0]},
]
TURNS_ON_THIRD = (
    "sets rest_api_enabled: true on it-third, and sets qumulo_management_network to [1], listing network 1 under {t} for that run; keep it on for the "
    "rebuild, and set qumulo_api_host to an address on network 0 and qumulo_management_network to [0]. Where the controller has no route to "
    "network 0, or it-third's REST is to stay off, "
)
THREE_OPENING = REFUSED_OPENING.replace("tenant it-second", "tenants it-second and it-third")


@pytest.mark.parametrize(
    ("edge", "document", "port", "refused"),
    [
        pytest.param(
            (*UNBOUND_TENANTS, tenant(3, "it-third")),
            UNBOUND_0,
            None,
            THREE_OPENING
            + UNBOUND_ROW
            + "Bind it first, with a baseline run on this edge that "
            + TURNS_ON_THIRD.format(t="it-second")
            + EMPTY_WAY.format(n="network 1", t="it-second"),
            id="bind first",
        ),
        pytest.param(
            (*UNBOUND_TENANTS, tenant(3, "it-third")),
            UNBOUND_0,
            443,
            (
                THREE_OPENING
                + UNBOUND_ROW
                + "Bind it first, with a baseline run on this edge that "
                + TURNS_ON_THIRD.format(t="it-second")
                + EMPTY_WAY.format(n="network 1", t="it-second")
            ).replace("rest_api_enabled", "web_ui_enabled"),
            id="bind first, port 443",
        ),
        pytest.param(
            (*SWAPPED_OFF, tenant(3, "it-third")),
            SWAPPED,
            None,
            THREE_OPENING + "Nor can this play reach this edge on network 0, which the pass writes, since this edge's tenant it-second holds it with "
            "rest_api_enabled off. Turn rest_api_enabled on for it-third, the tenant the inventory lists network 0 under, on this edge first, "
            "with a baseline run that " + TURNS_ON_THIRD.format(t="it-one") + "list network 1 under it-one instead, which holds it on this edge",
            id="switch on",
        ),
    ],
)
def test_a_way_s_run_turns_on_the_switch_of_a_tenant_the_replay_creates_where_the_inventory_leaves_it_unset(
    fake_api, run_module, edge, document, port, refused
):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)
    args = {**AT_ADDRESS, "tenants": THIRD_LISTS_0, "network_declared": True, "ignore_drift": True}

    result = run_module(edge_rebuild_preflight, {**args, "cluster_port": port} if port else args)

    assert result["msg"] == refused


@pytest.mark.parametrize(
    ("tenants", "management", "ending"),
    [
        # Listing the play's network under tenant 1 leaves it there with the switch the inventory turns off.
        pytest.param(REST_OFF, None, "list network 1 under it-one instead, which holds it on this edge, with rest_api_enabled on", id="tenant 1's switch off"),
        # Under a declared network the pass writes, the listing way names the play's too (the review's R2-5).
        pytest.param(
            OWN_HOSTS_ON,
            [0],
            "list network 1 under it-one instead, which holds it on this edge, and set qumulo_management_network to [1]",
            id="declared, contradicted",
        ),
    ],
)
def test_the_listing_way_says_what_else_it_needs(fake_api, run_module, tenants, management, ending):
    fake = fake_api()
    expect_edge(fake, tenants=SWAPPED_OFF, network=SWAPPED)
    fake.serve("/v3/network/status", network_status(0, 1), optional=True)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    assert result["msg"].endswith(ending), result["msg"]


# A declared qumulo_management_network that this edge's switches contradict: they put the play on a network the pass
# does not write, which 3a cuts off after the destroy whatever the variable names (the review's H4). It is refused only
# where the inventory lists that network under its own id, so a renumbered network still passes.
DECLARED_CONTRADICTED = (
    "qumulo_management_network names network 0, but the play reaches this edge on network 1, this edge's only HOST network "
    "in a tenant with rest_api_enabled on, which the replay's tenant 1 pass does not write before it creates tenant it-second, so the "
    "replay would lose its connection at step 3a, after the destroy. "
)
OFF_0_2 = (tenant(1, "it-one", networks=[0, 2], rest_api_enabled=False), tenant(2, "it-second", networks=[1]))
LISTS_0_2 = [{**OWN_HOSTS_ON[0], "networks": [HOST0, HOST2]}, OWN_HOSTS_ON[1]]
RENUMBERED_5 = [{**OWN_HOSTS_ON[0], "networks": [{**HOST0, "id": 5}]}, OWN_HOSTS_ON[1]]


@pytest.mark.parametrize(
    ("edge", "document", "tenants", "management", "refused"),
    [
        pytest.param(IT_ONE_OFF, TWO_HOSTS, OWN_HOSTS_ON, [0], DECLARED_CONTRADICTED + OFF_ROW, id="the switches put the play on network 1"),
        pytest.param(
            OFF_0_2,
            THREE_HOSTS,
            LISTS_0_2,
            [0],
            DECLARED_CONTRADICTED.split(" this edge's only", maxsplit=1)[0],
            id="the switches put the play on network 1, two written",
        ),
        pytest.param(SECOND_OFF, TWO_HOSTS, OWN_HOSTS_ON, [0], None, id="the switches agree"),
        pytest.param(TWO_HOST_TENANTS, TWO_HOSTS, RENUMBERED_5, [5], None, id="network 0 renumbered to 5"),
        pytest.param(HOSTED_TENANTS, HOSTED, LISTED_FIVE, [5], None, id="absent, renumbered"),
    ],
)
def test_a_declared_management_network_this_edge_s_switches_contradict_is_refused_before_the_destroy(
    fake_api, run_module, edge, document, tenants, management, refused
):
    """Refused as the unset variable is, with the same remedies, each followed to a pass above; passed where the
    declaration may be the play's network under the inventory's id."""
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(*sorted(item["id"] for item in document["frontend_networks"])), optional=True)

    result = run_module(
        edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management}
    )

    if refused is None:
        assert not result.get("failed"), result["msg"]
        assert result["management_network"] == management
    else:
        assert result["failed"]
        assert result["msg"].startswith(refused), result["msg"]


def floating_host(network_id, name, tenant_id, floating):
    """A HOST network of this edge with floating addresses, and the netmask the cluster takes them with."""
    network = host_network(network_id, name, tenant_id, floating)
    return {**network, "addresses": {"type": "HOST", "host_addresses": {**network["addresses"]["host_addresses"], "netmask": "255.255.255.0"}}}


def listed_floating(listing, *floating):
    return {**listing, "netmask": "255.255.255.0", "floating_ip_ranges": list(floating)}


# qumulo_api_host is a name that resolves to an address on network 0, which the pass writes, and one on network 1, which
# it does not (the review's R2-4). The replay's connection tries each address, so with network 0 written it can connect,
# and main passes a declared network there; the preflight refuses only where the name is on no written network.
NAMED = "edge.example.com"
ON_0, ON_1 = "192.0.2.51", "192.0.2.61"
FLOATING_0, FLOATING_1, FLOATING_2 = "192.0.2.51-192.0.2.54", "192.0.2.61-192.0.2.64", "192.0.2.71-192.0.2.74"
FLOATING_BOTH = {"managed_interfaces": None, "frontend_networks": [floating_host(0, "Default", 1, [FLOATING_0]), floating_host(1, "second", 2, [FLOATING_1])]}
LISTS_FLOATING = [{**OWN_HOSTS_ON[0], "networks": [listed_floating(HOST0, FLOATING_0)]}, {**OWN_HOSTS_ON[1], "networks": [listed_floating(HOST1, FLOATING_1)]}]
FLOATING_THREE = {"managed_interfaces": None, "frontend_networks": [*FLOATING_BOTH["frontend_networks"], floating_host(2, "third", 1, [FLOATING_2])]}
LISTS_FLOATING_0_2 = [{**LISTS_FLOATING[0], "networks": [listed_floating(HOST0, FLOATING_0), listed_floating(HOST2, FLOATING_2)]}, LISTS_FLOATING[1]]
EDGE_0_2 = (tenant(1, "it-one", networks=[0, 2]), tenant(2, "it-second", networks=[1]))
UNWRITTEN_OPENING = "the play reaches this edge on network 1, which the replay's tenant 1 pass does not write before it creates tenant it-second"


@pytest.mark.parametrize(
    ("edge", "document", "tenants", "management", "addresses", "refused"),
    [
        pytest.param(TWO_HOST_TENANTS, FLOATING_BOTH, LISTS_FLOATING, [0], (ON_0, ON_1), None, id="[0]"),
        pytest.param(SECOND_OFF, FLOATING_BOTH, LISTS_FLOATING, [0], (ON_0, ON_1), None, id="[0], network 1's tenant with REST off"),
        pytest.param(EDGE_0_2, FLOATING_THREE, LISTS_FLOATING_0_2, [0], (ON_0, ON_1), None, id="two written, [0]"),
        pytest.param(EDGE_0_2, FLOATING_THREE, LISTS_FLOATING_0_2, [2], (ON_0, ON_1), None, id="two written, [2]"),
        pytest.param(TWO_HOST_TENANTS, FLOATING_BOTH, LISTS_FLOATING, None, (ON_0, ON_1), UNWRITTEN_OPENING, id="unset"),
        pytest.param(
            TWO_HOST_TENANTS,
            FLOATING_BOTH,
            LISTS_FLOATING,
            [0],
            (ON_1,),
            "qumulo_management_network names network 0, but " + UNWRITTEN_OPENING,
            id="[0], the name on network 1 alone",
        ),
    ],
)
def test_a_declared_network_passes_where_the_play_s_name_is_on_a_written_network_too(
    fake_api, run_module, monkeypatch, edge, document, tenants, management, addresses, refused
):
    monkeypatch.setattr(edge_rebuild_continuity.socket, "getaddrinfo", lambda host, *args, **kwargs: [(2, 1, 6, "", (address, 0)) for address in addresses])
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(*sorted(item["id"] for item in document["frontend_networks"])), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "api_host": NAMED, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": management},
    )

    if refused is None:
        assert not result.get("failed"), result["msg"]
        assert result["management_network"] == management
    else:
        assert result["msg"].startswith(refused), result["msg"]


# Step 3 drops qumulo_api_host_after from a range this edge holds, which the newly formed edge's document, the one step 2
# judges, never held (#630, refinement 3): item 9's edge, network 1 floating .21-.24, narrowed to .31-.34, and the
# design review's second shape, where the pass's network 0 is narrowed instead.
ITEM_9 = {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", 1), floating_host(1, "second", 2, ["192.0.2.21-192.0.2.24"])]}
NARROWED_1 = [OWN_HOSTS_ON[0], {**OWN_HOSTS_ON[1], "networks": [listed_floating(HOST1, "192.0.2.31-192.0.2.34")]}]
GIVEN_0 = [{**OWN_HOSTS_ON[0], "networks": [listed_floating(HOST0, "192.0.2.51-192.0.2.54")]}, NARROWED_1[1]]
BOTH_NARROWED = [{**NARROWED_1[0], "networks": []}, {**NARROWED_1[1], "networks": [HOST0, *NARROWED_1[1]["networks"]]}]
SECOND_SHAPE = {
    "managed_interfaces": None,
    "frontend_networks": [floating_host(0, "Default", 1, ["192.0.2.21-192.0.2.24"]), floating_host(1, "second", 2, ["192.0.2.41-192.0.2.44"])],
}
NARROWED_0 = [
    {**OWN_HOSTS_ON[0], "networks": [listed_floating(HOST0, "192.0.2.31-192.0.2.34")]},
    {**OWN_HOSTS_ON[1], "networks": [listed_floating(HOST1, "192.0.2.41-192.0.2.44")]},
]
DROPPED = (
    "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge as the tenant 1 "
    "pass leaves it, with network 0 in tenant it-one, step 2 says: Step 3's network document would drop 192.0.2.22, the "
    "address this play connects to from step 3 on, which would cut this play off from the cluster at step 3. Set "
    "qumulo_api_host_after to {kept}, or leave it unset where step 3 keeps qumulo_api_host."
)
PASS_KEPT = "an address in the floating range of network 0, the network the replay's tenant 1 pass writes"
NOT_YET = "is on HOST network 1 (second), which is not on the cluster yet"


ANSWERED = {"response": network_status(0, 1)}
ITEM_9_DROPPED = DROPPED.format(kept=PASS_KEPT + ", giving network 0 a floating range that holds it, with a netmask")
BOTH_DROPPED = DROPPED.format(kept="an address that document keeps").replace("network 0 in tenant", "networks 0 and 1 in tenant")


@pytest.mark.parametrize("options", [{}, CONSENT], ids=["", "management disruption allowed"])
@pytest.mark.parametrize(
    ("document", "tenants", "after", "refused", "status"),
    [
        pytest.param(ITEM_9, NARROWED_1, "192.0.2.22", ITEM_9_DROPPED, ANSWERED, id="item 9"),
        pytest.param(ITEM_9, NARROWED_1, "192.0.2.22", ITEM_9_DROPPED, UNAVAILABLE, id="item 9, status unavailable"),
        pytest.param(ITEM_9, GIVEN_0, "192.0.2.51", None, ANSWERED, id="item 9, network 0's floating range"),
        pytest.param(ITEM_9, NARROWED_1, None, None, ANSWERED, id="item 9, unset"),
        pytest.param(ITEM_9, NARROWED_1, "192.0.2.31", NOT_YET, ANSWERED, id="item 9, step 3's range of network 1"),
        pytest.param(ITEM_9, BOTH_NARROWED, "192.0.2.22", BOTH_DROPPED, ANSWERED, id="item 9, both written"),
        pytest.param(ITEM_9, BOTH_NARROWED, "192.0.2.31", None, ANSWERED, id="item 9, both written, the kept range"),
        pytest.param(SECOND_SHAPE, NARROWED_0, "192.0.2.22", DROPPED.format(kept=PASS_KEPT), ANSWERED, id="network 0 narrowed"),
        pytest.param(SECOND_SHAPE, NARROWED_0, "192.0.2.22", DROPPED.format(kept=PASS_KEPT), UNAVAILABLE, id="network 0 narrowed, status unavailable"),
        pytest.param(SECOND_SHAPE, NARROWED_0, "192.0.2.31", None, ANSWERED, id="network 0 narrowed, its kept range"),
        pytest.param(SECOND_SHAPE, NARROWED_0, "192.0.2.41", NOT_YET, ANSWERED, id="network 0 narrowed, network 1's range"),
    ],
)
def test_step_3_s_drop_of_api_host_after_is_judged_against_this_edge_s_ranges(fake_api, run_module, document, tenants, after, refused, status, options):
    """The drop stands alone, flag on or off, with no "cannot judge" beside it (#630's item 9), and its first remedy
    names only the pass's networks, since a network step 3 adds is not on the cluster at step 3. Each remedy followed
    passes; the address in step 3's range of network 1 that the role's words lead to is refused there (P18)."""
    fake = fake_api()
    expect_edge(fake, tenants=TWO_HOST_TENANTS, network=document)
    fake.serve("/v3/network/status", status["response"], status=status.get("status", 200), optional=True)

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True, "management_network": [0], "api_host_after": after, **options},
    )

    assert bool(result.get("failed")) == bool(refused), result.get("msg")
    if refused == NOT_YET:
        assert refused in result["msg"], result["msg"]
    elif refused:
        assert result["msg"] == refused


def test_a_tenant_entry_tenancy_plan_s_argument_spec_refuses_is_refused_before_any_read(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default", "rest_api_enabled": "maybe"}]})

    assert result["failed"]
    assert result["msg"].startswith("the replay's tenancy_plan would refuse qumulo_tenants or qumulo_network after the destroy: "), result["msg"]
    assert "rest_api_enabled" in result["msg"]


# With no tenant 1 pass, the baseline's step 2 still runs, once, on the newly formed edge (the review of PR 566, H566-2).
ONLY_REST_OFF = [{"name": "it-one", "previous_name": "Default", "networks": [HOST0], "rest_api_enabled": False}]


def test_a_rebuild_with_no_tenant_1_pass_is_judged_by_step_2_on_the_newly_formed_edge(fake_api, run_module):
    expect_edge(fake_api(), tenants=(tenant(1, "it-one", networks=[0]),), network=HOSTED)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": ONLY_REST_OFF, "network_declared": True})
    formed = {"tenants": [plan_tenant("Default")], "network": FORMED_EDGE[1], "smb_shares": [{"share_name": "Files", "tenant": "Default"}]}
    formed |= {"nfs_exports": [{"export_path": "/", "tenant": "Default"}], "nfs_overrides": {}, "nfs_settings": {}}
    step_2 = run_module(tenancy_plan_module, {"api_host": PLAY_ADDRESS, "tenants": ONLY_REST_OFF, "cluster": formed})

    assert result["failed"]
    assert result["msg"] == (
        "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge, step 2 says: "
        "Setting rest_api_enabled: false on tenant it-one would leave tenant it-one, the only tenant, with rest_api_enabled "
        "off, and this play would lose its connection. Set rest_api_enabled: true on it-one."
    )
    assert [refusal["message"] for refusal in step_2["refusals"]] == [result["msg"].split("step 2 says: ", 1)[1]]


# Review round 1 of PR 701 (walk F1, hunt F1): a one-tenant host-managed edge whose qumulo_api_host_after is a floating
# address of its own HOST network 0. With no tenant 1 pass, network 0 is new on the newly formed edge, so step 2 refuses
# that address there as one on no device yet (issue #640), and a name that resolves to no address as well; the preflight
# gives those refusals before the destroy. Left unset, the rebuild passes.
FLOATING_HOST0 = {"id": 0, "name": "Default", "type": "HOST", "netmask": "255.255.255.0", "floating_ip_ranges": ["192.0.2.51-192.0.2.54"]}
ONE_FLOATING = [{"name": "it-one", "previous_name": "Default", "networks": [FLOATING_HOST0]}]
REPLAY_STEP_2 = "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge, step 2 says: "


@pytest.mark.parametrize("consent", [{}, CONSENT], ids=["flag off", "flag on"])
@pytest.mark.parametrize(
    ("after", "expected"),
    [
        pytest.param(
            "192.0.2.51",
            "From step 3 on this play connects to qumulo_api_host_after, 192.0.2.51, but 192.0.2.51 is on HOST network 0 (Default), "
            "which is not on the cluster yet and so cannot carry this play's connection. Leave qumulo_api_host_after unset where "
            "step 3 keeps qumulo_api_host.",
            id="a floating address of network 0",
        ),
        pytest.param(
            "nowhere.example.com",
            "From step 3 on this play connects to qumulo_api_host_after, nowhere.example.com, which resolves to no address on the "
            "controller, so the play could not reach the cluster once step 3 has written its document. Set qumulo_api_host_after "
            "to a name that resolves or to an IP address, or leave it unset where step 3 keeps qumulo_api_host.",
            id="a name that resolves to no address",
        ),
        pytest.param(None, None, id="unset"),
    ],
)
def test_with_no_tenant_1_pass_api_host_after_on_the_edge_s_own_host_network_is_refused_before_the_destroy(
    fake_api, run_module, monkeypatch, consent, after, expected
):
    def unresolved(*args, **kwargs):
        raise edge_rebuild_continuity.socket.gaierror(edge_rebuild_continuity.socket.EAI_NONAME, "Name or service not known")

    monkeypatch.setattr(edge_rebuild_continuity.socket, "getaddrinfo", unresolved)
    fake = fake_api()
    floating = {"managed_interfaces": None, "frontend_networks": [host_network(0, "Default", 1, floating=["192.0.2.51-192.0.2.54"])]}
    expect_edge(fake, tenants=(tenant(1, "it-one", networks=[0]),), network=floating)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    args = {**AT_ADDRESS, "tenants": ONE_FLOATING, "network_declared": True, "ignore_drift": True, "api_host_after": after, **consent}
    result = run_module(edge_rebuild_preflight, args)

    if expected is None:
        assert not result.get("failed"), result.get("msg")
    else:
        assert result.get("failed"), result
        assert result["msg"] == REPLAY_STEP_2 + expected


def test_with_one_tenant_a_cut_on_api_host_after_is_judged_there_however_the_address_is_placed(fake_api, run_module):
    """With one tenant step 2 never places the address: no network carries 192.0.2.12, yet the refusal is the only
    tenant's REST, judged on qumulo_api_host_after, not that the preflight cannot place it."""
    fake = fake_api()
    expect_edge(fake, tenants=(tenant(1, "it-one", networks=[0]),), network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": ONLY_REST_OFF, "network_declared": True, **AFTER})

    assert result["failed"]
    assert result["msg"] == (
        "the replay's baseline would lose its connection after the destroy. Judged on the newly formed edge, step 2 with "
        "qumulo_allow_management_disruption off says: Setting rest_api_enabled: false on tenant it-one would leave tenant "
        "it-one, the only tenant, with rest_api_enabled off, and this play would lose its connection. Set rest_api_enabled: "
        "true on it-one. qumulo_allow_management_disruption lets step 2 accept setting rest_api_enabled: false on tenant "
        "it-one, but the replay would then lose its connection at step 3b, after the network step has moved the play to "
        f"qumulo_api_host_after, {AFTER_ADDRESS}. {FIX}"
    )


def test_the_pass_s_own_step_2_refusal_is_given_before_the_destroy(fake_api, run_module):
    """Without networks in owned_parts the pass's step 3 sets only floating addresses, so it cannot add tenant 1's network
    to the newly formed edge, which has none."""
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    tenants = [{"name": "it-one", "previous_name": "Default", **REST}, {"name": "it-second", **REST}]
    network = {"frontend_networks": [{"id": 0, "floating_ip_ranges": ["192.0.2.50"]}]}

    result = run_module(
        edge_rebuild_preflight,
        {**AT_ADDRESS, "tenants": tenants, "network": network, "network_declared": True, "ignore_drift": True, "owned_parts": ["interfaces", "floating_ips"]},
    )

    assert result["failed"]
    assert result["msg"] == (
        "the replay's tenant 1 pass would refuse at its step 2 after the destroy. Judged on the newly formed edge, step 2 "
        "says: qumulo_network.frontend_networks[0]: network 0 is not on the cluster, and this run does not own networks, so "
        "it adds no network."
    )


def test_a_tenant_network_on_a_vlan_passes_the_preflight_on_managed_networking(fake_api, run_module):
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT,), network=DHCP)

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "Default", "networks": [{"id": 1, "name": "Default", "type": "DHCP", "vlan_id": 10}]}], "network_declared": True},
    )

    assert not result.get("failed"), result["msg"]


# Issue #590: on managed networking the preflight runs step 2's interface refusals of step 3's document on the edge as it
# forms: network 1 on DHCP, alone on the frontend bond, with no VLAN.
MANAGED = {
    "managed_interfaces": {
        "frontend_bond_config": {"interface_name": "bond0", "bonding_mode": "IEEE_8023AD", "mtu": 9000, "networks": [1]},
        "backend_bond_config": {**BACKEND_BOND, "networks": []},
        "frontend_vlans": [],
    },
    "frontend_networks": [dhcp(1, "Default")],
}
LISTED_1 = {"id": 1, "name": "Default", "type": "DHCP"}
TAGGED_3 = {"id": 3, "name": "tagged", "type": "DHCP", "vlan_id": 42}
TAGGED_4 = {"id": 4, "name": "tagged6", "type": "STATIC", "netmask": "2001:db8:42::/64", "ip_ranges": ["2001:db8:42::11-14"], "vlan_id": 42}
TAGGED_5 = {"id": 5, "name": "tagged-b", "type": "DHCP", "vlan_id": 42}
STEP_2_ON_THE_FORMED_EDGE = (
    "the replay's baseline would refuse at its step 2 after the destroy. Judged on the newly formed edge, which holds network 1 on DHCP alone, step 2 says: "
)


@pytest.mark.parametrize(
    ("tenants", "network", "refusal"),
    [
        pytest.param(
            [{"name": "Default", "networks": [LISTED_1, TAGGED_3]}],
            {"managed_interfaces": {"frontend_vlans": [{"vlan_id": 42, "network_id": 3}]}},
            "VLAN 42 is in qumulo_network.managed_interfaces.frontend_vlans and is the vlan_id of network 3 of tenant Default; a VLAN "
            "is declared in one place. Remove it from frontend_vlans, or give the network another vlan_id.",
            id="a declared vlan that is a tenant network's vlan_id",
        ),
        pytest.param(
            [{"name": "Default", "networks": [LISTED_1, TAGGED_3]}, {"name": "eng", "networks": [TAGGED_4]}],
            None,
            "VLAN 42 carries 3 (tagged) in tenant 'Default' and 4 (tagged6) in tenant 'eng', but the networks of one interface or "
            "VLAN belong to one tenant. Put each tenant's networks on an interface or VLAN of their own",
            id="a vlan two tenants share",
        ),
        pytest.param(
            [{"name": "Default", "networks": [LISTED_1, TAGGED_3, TAGGED_5]}],
            None,
            "VLAN 42 carries two IPv4 networks, 3 (tagged) and 5 (tagged-b); a VLAN carries one network of each address family.",
            id="two networks of one family",
        ),
        pytest.param(
            [{"name": "Default", "networks": [LISTED_1, {**TAGGED_3, "mtu": 1500}, {**TAGGED_4, "mtu": 9000}]}],
            None,
            "VLAN 42 is given two mtu values, 1500 by network 3 (tagged) and 9000 by network 4 (tagged6); give its networks one mtu.",
            id="two mtu values",
        ),
    ],
)
def test_step_3_s_interface_refusals_are_made_on_the_newly_formed_managed_edge_whatever_ignore_drift_says(fake_api, run_module, tenants, network, refusal):
    expect_edge(fake_api(), network=MANAGED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True, "ignore_drift": True})

    assert result["failed"]
    assert result["msg"] == STEP_2_ON_THE_FORMED_EDGE + refusal


# Issue #584: a write that leaves one tenant is judged on that tenant's switches alone, whatever address the play is on,
# so on managed networking the preflight judges those verdicts on the newly formed edge, with the flag off.
ONLY_DEFAULT_REST_OFF = (
    "Setting rest_api_enabled: false on tenant Default would leave tenant Default, the only tenant, with rest_api_enabled "
    "off, and this play would lose its connection. Set rest_api_enabled: true on Default."
)
ONLY_DEFAULT_WEB_UI_OFF = (
    "Setting web_ui_enabled: false on tenant Default would leave tenant Default, which holds this play's connection, with "
    "web_ui_enabled off. This play connects on port 443 and declares no cluster port, so the collection cannot tell whether "
    "it reaches the REST listener or the web UI listener, and needs both on. If nothing between this play and the cluster "
    "changes the port, set qumulo_cluster_port: 443; if a load balancer maps 443 to another port, set qumulo_cluster_port "
    "to that port."
)
FORMED_MANAGED_CUT = (
    "the replay's baseline {would} lose its connection after the destroy. Judged on the newly formed edge, which holds "
    "network 1 on DHCP alone, step 2 with qumulo_allow_management_disruption off says: {said} qumulo_allow_management_disruption "
    "lets step 2 accept setting {switch}: false on tenant Default, but the replay {would} then lose its connection at step "
    "3b, since nothing in the replay connects again before it. Fix the inventory as step 2 says"
)


@pytest.mark.parametrize(
    ("switch", "options", "expected"),
    [
        pytest.param("rest_api_enabled", {}, STEP_2_ON_THE_FORMED_EDGE + ONLY_DEFAULT_REST_OFF, id="REST off"),
        pytest.param("web_ui_enabled", {"api_port": 443}, STEP_2_ON_THE_FORMED_EDGE + ONLY_DEFAULT_WEB_UI_OFF, id="web UI off on port 443"),
        pytest.param(
            "rest_api_enabled",
            CONSENT,
            FORMED_MANAGED_CUT.format(would="would", said=ONLY_DEFAULT_REST_OFF, switch="rest_api_enabled"),
            id="REST off, the flag given",
        ),
        pytest.param(
            "web_ui_enabled",
            {**CONSENT, "api_port": 443},
            FORMED_MANAGED_CUT.format(would="could", said=ONLY_DEFAULT_WEB_UI_OFF, switch="web_ui_enabled"),
            id="web UI off on port 443, the flag given",
        ),
    ],
)
def test_on_managed_networking_the_only_tenant_turning_the_play_s_switch_off_is_refused_before_the_destroy(fake_api, run_module, switch, options, expected):
    """The flag does not waive it: nothing reconnects the replay after a tenant write, as on host-managed networking."""
    expect_edge(fake_api(), network=MANAGED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default", switch: False}], "network_declared": True, **options})

    assert result["failed"]
    assert result["msg"] == expected


def test_on_managed_networking_a_created_tenant_left_alone_with_rest_off_is_refused_before_the_destroy(fake_api, run_module):
    """tenant creates a tenant with REST off unless its entry turns it on, and deleting Default leaves it the only one."""
    expect_edge(fake_api(), network=MANAGED)
    tenants = [{"name": "Default", "state": "absent"}, {"name": "eng", "networks": [LISTED_1]}]

    factory = {"smb_files_share": "absent", "nfs_root_export": "absent"}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network_declared": True, "ignore_drift": True, "factory_defaults": factory})

    assert result["failed"]
    assert result["msg"] == STEP_2_ON_THE_FORMED_EDGE + (
        "Deleting tenant Default would leave tenant eng, the only tenant, with rest_api_enabled off, and this play would lose "
        "its connection. Set rest_api_enabled: true on eng."
    )


def test_on_managed_networking_a_write_that_leaves_two_tenants_is_not_judged_by_the_preflight(fake_api, run_module):
    """Its verdict needs the network the play reaches the new edge on, which only the replay can place."""
    expect_edge(fake_api(), network=MANAGED)
    tenants = [{"name": "Default", "networks": [LISTED_1]}, {"name": "eng", "networks": [TAGGED_3]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network_declared": True})

    assert not result.get("failed"), result["msg"]


# Issue #630: eng holds network 3 on VLAN 42 of a managed edge whose bond carries Default's network 1.
ENG_ON_VLAN_42 = {
    "managed_interfaces": {**MANAGED["managed_interfaces"], "frontend_vlans": [{"vlan_id": 42, "network_id": 3, "mtu": None}]},
    "frontend_networks": [dhcp(1, "Default"), dhcp(3, "eng-net")],
}
ENG_HOLDS_3 = (DEFAULT_TENANT, tenant(2, "eng", networks=[3]))


def test_an_acknowledged_lost_vlan_that_leaves_a_tenant_network_on_no_interface_is_refused_on_two_tenants(fake_api, run_module):
    """Listed flat with its tenant, network 3 is on no interface of the newly formed edge, which has no VLAN to keep."""
    expect_edge(fake_api(), tenants=ENG_HOLDS_3, network=ENG_ON_VLAN_42)
    tenants = [{"name": "Default", "networks": [LISTED_1]}, {"name": "eng", "rest_api_enabled": True, "networks": []}]
    network = {"frontend_networks": [{"id": 3, "name": "eng-net", "type": "DHCP", "tenant": "eng"}]}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True, "acknowledge": ["network"]})

    assert result["failed"]
    assert result["msg"] == STEP_2_ON_THE_FORMED_EDGE + (
        "Step 3's network document puts network 3 (eng-net), which it binds to tenant eng, on no frontend bond, frontend VLAN "
        "or HOST network, and with two tenants such a network aborts every node (G-TENANT-BACKEND). List it under tenant eng "
        "in qumulo_tenants with the vlan_id of the VLAN that is to carry it, or declare that VLAN carrying it in "
        "qumulo_network.managed_interfaces.frontend_vlans."
    )


def test_a_vlan_step_3_derives_from_one_tenant_s_networks_of_each_family_passes_on_managed_networking(fake_api, run_module):
    expect_edge(fake_api(), network=MANAGED)
    tenants = [{"name": "Default", "networks": [LISTED_1, {**TAGGED_3, "mtu": 1500}, {**TAGGED_4, "mtu": 1500}]}]

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network_declared": True})

    assert not result.get("failed"), result["msg"]


def test_the_inventory_capture_writes_of_two_tenants_each_on_vlans_of_its_own_passes_on_managed_networking(fake_api, run_module):
    """The nested form: tenant 1's network untagged, finance's on VLANs 20 and 30, which step 3 derives on the formed edge."""
    expect_edge(fake_api(), tenants=(CORP, FINANCE), network=TWO)
    static = {"type": "STATIC", "netmask": "255.255.255.0"}
    corp = [{"id": 1, "name": "Corp", **static, "default_gateway": "192.0.2.1", "ip_ranges": ["192.0.2.11-14"], "floating_ip_ranges": ["192.0.2.21-24"]}]
    finance = [
        {"id": 2, "name": "finance", **static, "ip_ranges": ["198.51.100.11-14"], "vlan_id": 20, "mtu": 1500},
        {"id": 3, "name": "finance-b", **static, "ip_ranges": ["203.0.113.11-14"], "vlan_id": 30},
    ]
    tenants = [{"name": "Corp", "previous_name": "Default", "networks": corp}, {"name": "finance", "ssh_enabled": False, "networks": finance}]
    network = {"frontend_networks": [], "managed_interfaces": {"frontend_bond_config": {"interface_name": "bond0", "networks": []}, "frontend_vlans": []}}

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants, "network": network, "network_declared": True})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


def test_step_3_s_document_is_not_judged_apart_on_an_edge_that_forms_host_managed(fake_api, run_module, monkeypatch):
    """There step 2 runs whole on the edge as it forms (_replayed_step_2_reason), so the managed model is never built."""

    def refuse(_params):
        raise AssertionError("step 3's document was judged on the model of a managed edge")

    monkeypatch.setattr(rebuild, "refusals_through_step_3", refuse, raising=False)
    expect_edge(fake_api(), tenants=(tenant(1, "Default", networks=[0]),), network=HOSTED)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default", "networks": [HOST0]}], "network_declared": True})

    assert not result.get("failed"), result["msg"]


# With Terraform owning network, the baseline's ownership check, which predestroy runs before the preflight, refuses a
# network listed in qumulo_tenants or qumulo_network, so the refusal's remedy names the ownership too.
TERRAFORM_NETWORK = NO_NETWORK_OPENING + (
    "Terraform owns network by qumulo_terraform_owned_areas, whose ownership check refuses qumulo_network and a networks "
    "key under a tenant, so take network out of qumulo_terraform_owned_areas for the rebuild and list the edge's HOST "
    "network under a tenant in qumulo_tenants, or in qumulo_network.frontend_networks; when network goes back into "
    "qumulo_terraform_owned_areas, take that listing out in the same change"
)


def test_with_terraform_owning_network_the_refusal_says_to_take_network_from_terraform(fake_api, run_module):
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "it-one", "previous_name": "Default"}, {"name": "it-second"}],
            "terraform_owned_areas": ["network"],
            "ignore_drift": True,
        },
    )

    assert result["failed"]
    assert result["msg"] == TERRAFORM_NETWORK


def test_where_the_first_network_refusal_applies_the_drift_hint_leaves_the_terraform_way_out_to_it(fake_api, run_module):
    """Issue #577 with PR 626's review: ignore_drift does not waive that refusal, so the drift hint offers no ignore_drift."""
    expect_edge(fake_api(), tenants=HOSTED_TENANTS, network=HOSTED)

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "tenants": [{"name": "it-one", "previous_name": "Default"}, {"name": "it-second"}], "terraform_owned_areas": ["network"]},
    )

    assert result["drift"] == [{"area": "tenant_networks", "tenant": "it-one", "name": "0 (Default)", "declared_absent": False}]
    assert result["msg"].count("Terraform owns network by qumulo_terraform_owned_areas") == 1
    assert "if Terraform writes these networks" not in result["msg"]
    assert result["msg"].endswith(TERRAFORM_NETWORK)


def test_with_terraform_owning_network_tenant_1_absent_is_refused_by_the_inventory_rules_first(fake_api, run_module):
    """The inventory lists no network, so the inventory rules refuse Default absent first, before any read."""
    fake_api()

    result = run_module(
        edge_rebuild_preflight,
        {
            **CONNECTION,
            "tenants": [{"name": "Default", "state": "absent"}, {"name": "it-one"}, {"name": "it-second"}],
            "factory_defaults": ABSENT_FACTORY,
            "terraform_owned_areas": ["network"],
        },
    )

    assert result["failed"]
    assert "tenant Default is state: absent but holds the newly formed edge's networks" in result["msg"]


# The replay pairs the portal again and sets the type qumulo_portal.type declares (specs/005-portal-pairing, Paused and
# suspended portals, Decision 6), so a paused or suspended portal, or one on its way to either, is no unreplayable state.
@pytest.mark.parametrize(
    "fields",
    [
        {"type_": "PORTAL_PAUSED"},
        {"type_": "PORTAL_SUSPENDED", "status": "INACTIVE"},
        {"type_": "PORTAL_READ_ONLY", "state": "PAUSING"},
        {"type_": "PORTAL_READ_ONLY", "state": "SUSPENDING"},
    ],
    ids=["paused", "suspended", "pausing", "suspending"],
)
def test_a_paused_or_suspended_spoke_portal_is_replayable(fake_api, run_module, fields):
    expect_edge(fake_api(version="7.11.0"), spoke_roots={"500": "/edge/data/"}, spoke_fields=fields)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/data"]})

    assert not result.get("failed"), result.get("msg")
    assert result["unreplayable"] == []


PORTAL_TYPES = {
    "read_write": {"type_": "PORTAL_READ_WRITE"},
    "read_only": {"type_": "PORTAL_READ_ONLY"},
    "paused": {"type_": "PORTAL_PAUSED"},
    "suspended": {"type_": "PORTAL_SUSPENDED", "status": "INACTIVE"},
}
# A portal pausing or suspending, as it reads on the way, and the type it is moving to, by which it is judged
# (docs/explanation/state-management.md, Maybe applied).
MOVING_PORTALS = {
    f"{read} {state}": ({"type_": f"PORTAL_{read.upper()}", "state": state}, moving_to)
    for state, moving_to in (("PAUSING", "paused"), ("SUSPENDING", "suspended"))
    for read in ("read_only", "read_write")
}
EDGE_PORTALS = {**{name: (fields, name) for name, fields in PORTAL_TYPES.items()}, **MOVING_PORTALS}


# The replay sets the declared type. A type other than read_write on the edge, such as a pause set by hand, that the
# inventory does not declare would end with the rebuild, so it is drift. An edge that is read_write today loses nothing
# when the inventory declares another type: the rebuilt edge comes back in that type (the maintainer's ruling on #553).
@pytest.mark.parametrize("declared", list(PORTAL_TYPES))
@pytest.mark.parametrize("edge", list(EDGE_PORTALS))
def test_a_declared_portal_s_type_is_drift_only_when_the_replay_would_end_a_type_other_than_read_write(fake_api, run_module, edge, declared):
    fields, judged = EDGE_PORTALS[edge]
    expect_edge(fake_api(version="7.11.0"), spoke_roots={"500": "/edge/data/"}, spoke_fields=fields)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/data"], "portal_type": declared})

    if judged not in ("read_write", declared):
        assert result["failed"] is True
        assert result["drift"] == [{"area": "portal_type", "name": judged, "declared_absent": False}]
        assert f"portal_type '{judged}'" in result["msg"]
    else:
        assert not result.get("failed"), result.get("msg")
        assert result["drift"] == []


def test_a_declared_portal_with_no_type_given_is_no_drift(fake_api, run_module):
    expect_edge(fake_api(version="7.11.0"), spoke_roots={"500": "/edge/data/"}, spoke_fields={"type_": "PORTAL_PAUSED"})

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/data"]})

    assert not result.get("failed"), result.get("msg")
    assert result["drift"] == []


# portal_pair's decommission makes the portal read-only before it deletes the spoke's side. A rerun after a drain that
# stopped between the two finds the rebuild's own read-only, which the predestroy record names by its hub (#653).
@pytest.mark.parametrize("fields", [{"type_": "PORTAL_READ_ONLY"}, {"type_": "PORTAL_READ_ONLY", "state": "QUIESCING"}], ids=["read_only", "quiescing"])
@pytest.mark.parametrize("started", [[HUB_UUID], [HUB_UUID.upper()]], ids=["lower", "upper"])
def test_a_read_only_left_by_a_drain_an_earlier_run_started_is_no_drift(fake_api, run_module, fields, started):
    expect_edge(fake_api(version="7.11.0"), spoke_roots={"500": "/edge/data/"}, spoke_fields=fields)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/data"], "portal_type": "read_write", "drains_started": started})

    assert not result.get("failed"), result.get("msg")
    assert result["drift"] == []


@pytest.mark.parametrize(
    ("fields", "judged"),
    [({"type_": "PORTAL_PAUSED"}, "paused"), ({"type_": "PORTAL_READ_ONLY", "state": "PAUSING"}, "paused")],
    ids=["paused", "pausing"],
)
def test_a_drain_an_earlier_run_started_does_not_explain_a_pause(fake_api, run_module, fields, judged):
    """The drain makes the portal read-only and nothing else, so a pause is still drift."""
    expect_edge(fake_api(version="7.11.0"), spoke_roots={"500": "/edge/data/"}, spoke_fields=fields)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/data"], "portal_type": "read_write", "drains_started": [HUB_UUID]})

    assert result["drift"] == [{"area": "portal_type", "name": judged, "declared_absent": False}]


def test_a_drain_an_earlier_run_started_to_another_hub_does_not_explain_this_portal_s_read_only(fake_api, run_module):
    expect_edge(fake_api(version="7.11.0"), spoke_roots={"500": "/edge/data/"}, spoke_fields={"type_": "PORTAL_READ_ONLY"})

    result = run_module(
        edge_rebuild_preflight,
        {**CONNECTION, "portal_roots": ["/edge/data"], "portal_type": "read_write", "drains_started": ["00000000-0000-4000-8000-000000000101"]},
    )

    assert result["failed"] is True
    assert result["drift"] == [{"area": "portal_type", "name": "read_only", "declared_absent": False}]


def test_a_snapshot_being_deleted_is_not_local_data(fake_api, run_module):
    """A replication snapshot lists in_delete for a moment after its relationship's delete (#653)."""
    snapshots = [replication_snapshot("4", "4_replication", in_delete=True), replication_snapshot("5", "hourly_5", path="/projects/")]
    expect_edge(fake_api(), snapshots=snapshots)

    result = run_module(edge_rebuild_preflight, CONNECTION)

    assert details(result, "local_data") == ["snapshots: 1 snapshot, id 5 'hourly_5' of /projects"]


def test_a_spoke_portal_whose_type_reads_null_fails_naming_the_portal(fake_api, run_module):
    fake = fake_api(version="7.11.0")
    expect_edge(fake, spoke_roots={"500": "/edge/data/"}, spoke_fields={"type_": None})

    try:
        result = run_module(edge_rebuild_preflight, {**CONNECTION, "portal_roots": ["/edge/data"], "portal_type": "read_write"})
    finally:
        # The failure ends the reads at the spokes.
        fake.script.clear()

    assert result["failed"] is True
    assert result["msg"] == f"the spoke portal to hub {HUB_UUID} reads its type as null, so the collection cannot judge it"


# A tenant entry's values as the role's argument spec converts them (#585)


@pytest.mark.parametrize(
    "tenants",
    [[{"name": "Default"}, {"name": 5}], [{"name": "Default"}, {"name": "5", "previous_name": 5}]],
    ids=["a name", "a previous_name"],
)
def test_a_tenant_name_given_as_a_number_reads_as_the_argument_spec_converts_it(fake_api, run_module, tenants):
    """The role's argument check converts the number to a string, as the replay's tenancy_plan does."""
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT, tenant(2, "5")))

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": tenants})

    assert not result.get("failed"), result["msg"]
    assert result["drift"] == []


@pytest.mark.parametrize(
    "listing",
    [
        {"tenants": [{"name": "Default", "networks": [{"id": "1", "name": "Default", "type": "DHCP"}]}]},
        {
            "tenants": DEFAULT_LISTS_1,
            "network": {"frontend_networks": [{"id": "2", "name": "spare", "type": "DHCP", "tenant": "Default"}]},
        },
    ],
    ids=["under a tenant", "in qumulo_network"],
)
def test_a_network_id_given_as_a_string_reads_as_the_argument_spec_converts_it(fake_api, run_module, listing):
    """A templated id is a string; the role's argument check converts it, as the replay's tenancy_plan does."""
    expect_edge(fake_api(), tenants=(DEFAULT_TENANT,), network=UNBOUND_SPARE)

    result = run_module(edge_rebuild_preflight, {**CONNECTION, **listing, "network_declared": True})

    unbound = [] if "network" in listing else [{"area": "unbound_networks", "name": "2 (spare)", "declared_absent": False}]
    assert result["drift"] == unbound, result.get("msg")


def test_a_tenant_s_networks_that_are_no_list_of_entries_are_refused_by_tenancy_plan_s_argument_spec(fake_api, run_module):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default", "networks": "0"}]})

    assert result["failed"]
    assert result["msg"].startswith("the replay's tenancy_plan would refuse qumulo_tenants or qumulo_network after the destroy: "), result["msg"]


@pytest.mark.parametrize("networks", ["0", ["x"]], ids=["a string", "a list of strings"])
def test_qumulo_network_frontend_networks_that_are_no_list_of_entries_are_refused_by_tenancy_plan_s_argument_spec(fake_api, run_module, networks):
    fake_api()

    result = run_module(edge_rebuild_preflight, {**CONNECTION, "tenants": [{"name": "Default"}], "network": {"frontend_networks": networks}})

    assert result["failed"]
    assert result["msg"].startswith("the replay's tenancy_plan would refuse qumulo_tenants or qumulo_network after the destroy: "), result["msg"]


# The preflight judges the baseline's step 2 after the tenant 1 pass on its own model of the edge the pass leaves. It
# returns that model, so that a rebuild can compare it with what the baseline's step 2 reads on the real edge (#569).
PASS_INVENTORY = [{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}, {"name": "it-second", "networks": []}]


def test_the_preflight_returns_its_model_of_the_edge_the_tenant_1_pass_leaves(fake_api, run_module):
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": PASS_INVENTORY, "network_declared": True, "ignore_drift": True})

    assert not result.get("failed"), result["msg"]
    assert result["pass_model"]["tenants"] == [
        {"id": 1, "name": "it-one", **dict.fromkeys(SWITCHES, True), "networks": [0], "identity_config_id": 1},
    ]
    [network] = result["pass_model"]["network"]["frontend_networks"]
    assert (network["id"], network["name"], network["tenant"], network["type"]) == (0, "Default", "it-one", "HOST")
    assert "tenant_id" not in network
    assert result["pass_model"]["network"]["managed_interfaces"] is None
    assert set(result["pass_model"]) == {"tenants", "network"}


def test_a_model_that_fails_leaves_the_refusal_s_reasons_in_place(fake_api, run_module, monkeypatch):
    """The model is returned beside the reasons, and computing it does not replace them (#569)."""

    def fail(_preflight):
        raise rebuild.QumuloError("the model failed")

    monkeypatch.setattr(rebuild.Preflight, "_pass_model", fail)
    monkeypatch.setattr(rebuild.Preflight, "_first_network_reason", lambda _preflight: "the replay would refuse the network")
    fake = fake_api()
    expect_edge(fake, tenants=HOSTED_TENANTS, network=HOSTED)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": PASS_INVENTORY, "network_declared": True})

    assert result["failed"]
    assert "the model failed" not in result["msg"], result["msg"]
    assert result["msg"] == "the replay would refuse the network"
    assert result["pass_model"] is None


@pytest.mark.parametrize(
    ("edge", "document", "tenants"),
    [
        pytest.param((DEFAULT_TENANT,), DHCP, [{"name": "Default"}, {"name": "eng"}], id="managed networking"),
        pytest.param(HOSTED_TENANTS, HOSTED, [{"name": "it-one", "previous_name": "Default", "networks": [HOST0]}], id="no tenant create"),
    ],
)
def test_where_no_tenant_1_pass_runs_the_preflight_returns_no_model(fake_api, run_module, edge, document, tenants):
    fake = fake_api()
    expect_edge(fake, tenants=edge, network=document)
    fake.serve("/v3/network/status", network_status(0), optional=True)

    result = run_module(edge_rebuild_preflight, {**AT_ADDRESS, "tenants": tenants, "network_declared": True, "ignore_drift": True})

    assert result["pass_model"] is None, result.get("msg")
