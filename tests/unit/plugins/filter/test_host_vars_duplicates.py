# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.host_vars_duplicates: what adoption and the clone would write that the inventory already declares (issue #303).

A host_vars file leaves out each variable the inventory defines, so a group's flat qumulo_smb_shares, qumulo_nfs_exports
or qumulo_network stays in force beside the qumulo_tenants the file writes. The baseline refuses a share, export or
network that two entries declare. So the file leaves out each share or export entry the inventory already declares,
with a note, as it leaves out a variable the inventory defines, and the playbooks refuse only a network declared in both,
or an entry the inventory declares with other values.
"""

from __future__ import annotations

import pytest
from ansible_collections.qumulo.cluster.plugins.filter.host_vars_duplicates import host_vars_duplicates
from ansible_collections.qumulo.cluster.tests.unit.plugins.modules.test_tenancy_plan import DEFAULT as HELD_DEFAULT
from ansible_collections.qumulo.cluster.tests.unit.plugins.modules.test_tenancy_plan import export as plan_export
from ansible_collections.qumulo.cluster.tests.unit.plugins.modules.test_tenancy_plan import held_export, held_share, net, plan, reads, refusals, tenant

try:
    # From 2.19 a variable that renders to omit reaches a filter as this sentinel, which ansible-core does not export.
    from ansible._internal._templating._utils import Omit
except ImportError:  # before 2.19 omit reaches a filter as its placeholder text
    Omit = None
OMIT_SENTINEL = pytest.param(Omit, id="omit from 2.19", marks=pytest.mark.skipif(Omit is None, reason="ansible-core before 2.19 has no omit sentinel"))

FILES = {"share_name": "Files", "fs_path": "/", "description": ""}
PROJECTS = {"share_name": "Projects", "fs_path": "/projects", "description": "", "access": []}
ROOT_EXPORT = {"export_path": "/", "fs_path": "/", "description": ""}
DEFAULT = {"name": "Default", "networks": [{"id": 1, "name": "Default"}], "smb_shares": [FILES, PROJECTS], "nfs_exports": [ROOT_EXPORT]}


def shares(result, tenant=0):
    return [share["share_name"] for share in result["variables"]["qumulo_tenants"][tenant].get("smb_shares", [])]


def test_a_tenant_share_a_group_s_flat_list_declares_is_left_out_with_a_note():
    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, {"qumulo_smb_shares": [PROJECTS]})

    assert shares(result) == ["Files"]
    assert result["left_out"] == [
        {
            "what": "the SMB share Projects of tenant Default",
            "why": "the inventory declares it in qumulo_smb_shares[0], and the baseline refuses an SMB share declared twice; the inventory's entry applies",
        }
    ]
    assert result["refusals"] == []


def test_an_inventory_entry_that_gives_fewer_keys_with_the_file_s_values_is_the_same_entry():
    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, {"qumulo_smb_shares": [{"share_name": "projects", "fs_path": "/projects"}]})

    assert shares(result) == ["Files"]
    assert result["refusals"] == []


def test_an_inventory_entry_with_other_values_is_refused_naming_the_keys():
    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, {"qumulo_smb_shares": [{**PROJECTS, "fs_path": "/elsewhere", "description": "x"}]})

    assert result["refusals"] == [
        (
            "the SMB share Projects of tenant Default, which the inventory declares in qumulo_smb_shares[0] and the file in "
            "qumulo_tenants[Default].smb_shares[1] with other values of fs_path, description"
        )
    ]


def test_a_network_declared_in_both_is_refused_whichever_tenant_holds_it():
    inventory = {"qumulo_network": {"frontend_networks": [{"id": 1, "tenant": "eng"}]}}

    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, inventory)

    assert result["refusals"] == [
        "network 1, which the inventory declares in qumulo_network.frontend_networks[0] and the file in qumulo_tenants[Default].networks[0]"
    ]
    assert result["variables"]["qumulo_tenants"][0]["networks"] == DEFAULT["networks"]


def test_a_network_under_a_tenant_declared_absent_is_not_counted():
    inventory = {"qumulo_tenants": [{"name": "Old", "state": "absent", "networks": [{"id": 3}]}]}

    result = host_vars_duplicates({"qumulo_network": {"frontend_networks": [{"id": 3, "tenant": "eng"}]}}, inventory)

    assert result["refusals"] == []


def test_the_captured_factory_share_the_group_removes_is_left_out_for_the_removal():
    inventory = {"qumulo_factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"}}

    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, inventory)

    assert shares(result) == ["Projects"]
    assert "nfs_exports" not in result["variables"]["qumulo_tenants"][0]
    assert result["left_out"][0] == {
        "what": "the SMB share Files of tenant Default",
        "why": "the inventory removes it, in qumulo_factory_defaults.smb_files_share, so the next baseline removes it from the cluster",
    }
    assert result["refusals"] == []


def test_an_entry_the_inventory_declares_absent_is_left_out_for_the_removal():
    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, {"qumulo_smb_shares": [{"share_name": "Projects", "state": "absent"}]})

    assert shares(result) == ["Files"]
    assert result["left_out"][0]["why"].startswith("the inventory removes it, in qumulo_smb_shares[0]")


def test_the_file_s_factory_removal_gives_way_to_the_inventory_s_entry():
    inventory = {"qumulo_tenants": [{"name": "Default", "smb_shares": [FILES]}]}
    written = {"qumulo_factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "present"}}

    result = host_vars_duplicates(written, inventory)

    assert result["variables"]["qumulo_factory_defaults"] == {"nfs_root_export": "present"}
    assert result["left_out"] == [
        {
            "what": "the removal of the SMB share Files of tenant Default",
            "why": "the inventory declares the SMB share in qumulo_tenants[Default].smb_shares[0], which the next baseline applies instead",
        }
    ]


def test_without_a_duplicate_the_variables_are_kept_as_they_are():
    written = {"qumulo_tenants": [DEFAULT]}

    result = host_vars_duplicates(
        written, {"qumulo_smb_shares": [{"share_name": "Home", "fs_path": "/home"}], "qumulo_network": {"frontend_networks": [{"id": 2}]}}
    )

    assert result == {"variables": written, "left_out": [], "refusals": []}


def test_share_names_match_without_regard_to_case_and_export_paths_exactly():
    inventory = {"qumulo_smb_shares": [{"share_name": "projects"}], "qumulo_nfs_exports": [{"export_path": "/Projects"}]}
    written = {"qumulo_tenants": [{"name": "Default", "smb_shares": [PROJECTS], "nfs_exports": [{"export_path": "/projects"}]}]}

    result = host_vars_duplicates(written, inventory)

    assert [entry["what"] for entry in result["left_out"]] == ["the SMB share Projects of tenant Default"]
    assert result["variables"]["qumulo_tenants"][0]["nfs_exports"] == [{"export_path": "/projects"}]


def test_a_flat_entry_claims_only_the_tenants_it_names_and_tenants_all_every_one():
    written = {"qumulo_tenants": [DEFAULT, {"name": "eng", "smb_shares": [PROJECTS]}]}

    named = host_vars_duplicates(written, {"qumulo_smb_shares": [{**PROJECTS, "tenants": ["eng"]}]})
    every = host_vars_duplicates(written, {"qumulo_smb_shares": [{**PROJECTS, "tenants": "all"}]})

    assert (shares(named), shares(named, 1)) == (["Files", "Projects"], [])
    assert "smb_shares" not in named["variables"]["qumulo_tenants"][1]
    assert (shares(every), shares(every, 1)) == (["Files"], [])


def test_a_flat_entry_without_tenants_claims_the_only_tenant_and_no_tenant_of_several():
    one = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, {"qumulo_smb_shares": [PROJECTS]})
    # The baseline refuses an entry that names no tenant on a run of several, for a reason of its own.
    several = host_vars_duplicates({"qumulo_tenants": [DEFAULT, {"name": "eng"}]}, {"qumulo_smb_shares": [PROJECTS]})

    assert shares(one) == ["Files"]
    assert several["left_out"] == []


@pytest.mark.parametrize(
    "value",
    [
        pytest.param(None, id="null"),
        pytest.param("", id="empty"),
        pytest.param("__omit_place_holder__5d4a2b1c", id="omit on 2.16"),
        OMIT_SENTINEL,
    ],
)
def test_a_flat_entry_whose_tenant_id_is_null_empty_or_omitted_is_judged_as_one_without_it(value):
    """The baseline reads each as no tenant_id: ansible-core 2.16 renders a template that gives null as "", and gives a
    filter the omit placeholder where step 2's module never gets the key. The entry claims the only tenant, and its
    tenant_id is not compared."""
    result = host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, {"qumulo_smb_shares": [{**PROJECTS, "tenant_id": value}]})

    assert shares(result) == ["Files"]
    assert result["refusals"] == []


def test_the_factory_removal_finds_tenant_1_by_its_previous_name_and_an_entry_with_tenant_id_is_not_judged():
    """The baseline refuses tenant_id, which release 0.3.0 removed, so an entry with it claims nothing here."""
    renamed = {"qumulo_tenants": [{**DEFAULT, "name": "accounts", "previous_name": "Default"}, {"name": "Default", "smb_shares": [FILES]}]}
    inventory = {"qumulo_smb_shares": [{**PROJECTS, "tenant_id": 1}, {**PROJECTS, "tenant_id": 3}], "qumulo_factory_defaults": {"smb_files_share": "absent"}}

    result = host_vars_duplicates(renamed, inventory)

    assert [entry["what"] for entry in result["left_out"]] == ["the SMB share Files of tenant accounts"]
    assert shares(result, 1) == ["Files"]


def test_a_cluster_without_tenant_1_gives_its_factory_removal_no_tenant():
    # PR 300's form: capture declares Default absent and the factory share and export absent.
    written = {
        "qumulo_tenants": [{"name": "Default", "state": "absent"}, {"name": "Prod", "smb_shares": [PROJECTS]}],
        "qumulo_factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"},
    }
    inventory = {"qumulo_smb_shares": [{**FILES, "tenants": "all"}, {**PROJECTS, "tenant_id": 1}]}

    lacking = host_vars_duplicates(written, inventory, lacks_tenant_1=True)
    unsaid = host_vars_duplicates(written, inventory)

    assert lacking == {"variables": written, "left_out": [], "refusals": []}
    # An absent entry is never tenant 1, even when the caller does not say the cluster lacks it.
    assert unsaid == lacking


def test_a_cluster_without_tenant_1_whose_other_tenant_is_named_default_gives_the_removal_no_tenant():
    written = {"qumulo_tenants": [{"name": "Default", "smb_shares": [FILES]}], "qumulo_factory_defaults": {"smb_files_share": "absent"}}

    result = host_vars_duplicates(written, {"qumulo_smb_shares": [{**FILES, "tenants": ["Default"]}]}, lacks_tenant_1=True)

    assert [entry["what"] for entry in result["left_out"]] == ["the SMB share Files of tenant Default"]


def test_the_file_s_shared_entry_loses_only_the_tenants_the_inventory_declares_it_for():
    inventory = {"qumulo_tenants": [{"name": "eng", "smb_shares": [PROJECTS]}, {"name": "ops"}, {"name": "dev"}]}

    listed = host_vars_duplicates({"qumulo_smb_shares": [{**PROJECTS, "tenants": ["eng", "ops"]}]}, inventory)
    every = host_vars_duplicates({"qumulo_smb_shares": [{**PROJECTS, "tenants": "all"}]}, inventory)
    alone = host_vars_duplicates({"qumulo_smb_shares": [{**PROJECTS, "tenants": ["eng"]}]}, inventory)

    assert listed["variables"]["qumulo_smb_shares"] == [{**PROJECTS, "tenants": ["ops"]}]
    assert every["variables"]["qumulo_smb_shares"] == [{**PROJECTS, "tenants": ["ops", "dev"]}]
    assert alone["variables"]["qumulo_smb_shares"] == []


def test_a_variable_the_file_holds_outranks_the_inventory_s_and_an_excluded_one_is_not_the_inventory_s():
    written = {"qumulo_tenants": [DEFAULT], "qumulo_smb_shares": []}
    inventory = {"qumulo_smb_shares": [PROJECTS], "qumulo_network": {"frontend_networks": [{"id": 1}]}}

    result = host_vars_duplicates(written, inventory, exclude=["qumulo_network"])

    assert result == {"variables": written, "left_out": [], "refusals": []}


def test_a_duplicate_within_the_inventory_or_within_the_file_is_not_the_file_s_to_leave_out():
    inventory = {"qumulo_smb_shares": [{**PROJECTS, "tenants": ["eng"]}], "qumulo_tenants": [{"name": "eng", "smb_shares": [PROJECTS]}]}
    written = {"qumulo_nfs_exports": [{**ROOT_EXPORT, "tenants": ["eng"]}, {**ROOT_EXPORT, "tenants": ["eng"]}]}

    assert host_vars_duplicates(written, inventory) == {"variables": written, "left_out": [], "refusals": []}


def test_without_qumulo_tenants_or_with_it_empty_a_flat_entry_claims_the_cluster_s_one_tenant():
    inventory = {"qumulo_factory_defaults": {"smb_files_share": "absent"}}

    unset = host_vars_duplicates({"qumulo_smb_shares": [FILES]}, inventory)
    empty = host_vars_duplicates({"qumulo_smb_shares": [FILES], "qumulo_tenants": []}, inventory)

    assert unset["variables"]["qumulo_smb_shares"] == empty["variables"]["qumulo_smb_shares"] == []
    assert unset["left_out"][0]["what"] == "the SMB share Files of the cluster's one tenant"


@pytest.mark.parametrize("value", [None, [], {}])
def test_an_inventory_variable_that_is_null_or_empty_declares_nothing(value):
    inventory = {"qumulo_smb_shares": value, "qumulo_nfs_exports": value, "qumulo_network": value or None, "qumulo_factory_defaults": value or None}

    assert host_vars_duplicates({"qumulo_tenants": [DEFAULT]}, inventory)["left_out"] == []


def test_an_entry_without_its_name_or_id_is_left_to_the_baseline_to_refuse():
    inventory = {"qumulo_smb_shares": [{"fs_path": "/"}], "qumulo_nfs_exports": [{"export_path": "/a/"}], "qumulo_network": {"frontend_networks": [{}]}}
    written = {"qumulo_tenants": [{"name": "Default", "networks": [{}], "smb_shares": [{"fs_path": "/"}], "nfs_exports": [{"export_path": "/a/"}]}]}

    assert host_vars_duplicates(written, inventory) == {"variables": written, "left_out": [], "refusals": []}


def test_the_given_variables_are_never_changed_in_place():
    written = {"qumulo_tenants": [{**DEFAULT, "smb_shares": [FILES, PROJECTS]}]}

    host_vars_duplicates(written, {"qumulo_smb_shares": [PROJECTS]})

    assert written["qumulo_tenants"][0]["smb_shares"] == [FILES, PROJECTS]


# Round 2 of PR 324's walkthrough: entries compare as the modules compare them, and a key the file's entry gives that
# the inventory's leaves out is lost on a cluster that creates the entry from the inventory's.
CAPTURED_SHARE = {
    "share_name": "Projects",
    "fs_path": "/projects",
    "description": "",
    "permissions": [{"type": "ALLOWED", "trustee": "world:Everyone", "rights": ["CHANGE_PERMISSIONS", "READ", "WRITE"]}],
    "network_permissions": [{"type": "ALLOWED", "address_ranges": [], "rights": ["CHANGE_PERMISSIONS", "READ", "WRITE"]}],
    "access_based_enumeration_enabled": False,
    "require_encryption": False,
    "default_file_create_mode": "0644",
}
CAPTURED_EXPORT = {
    "export_path": "/projects",
    "fs_path": "/projects",
    "description": "",
    "restrictions": [
        {
            "host_restrictions": ["10.0.0.0/24"],
            "read_only": False,
            "require_privileged_port": False,
            "required_authentication_mode": "AUTHENTICATION_MODE_NONE",
            "user_mapping": "NFS_MAP_NONE",
        }
    ],
    "fields_to_present_as_32_bit": ["FILE_IDS", "FILE_SIZES", "FS_SIZE"],
}


@pytest.mark.parametrize(
    "spelled",
    [
        {"permissions": [{"trustee": "Everyone", "rights": ["ALL"]}]},
        {"permissions": [{"type": "ALLOWED", "trustee": "world:Everyone", "rights": ["write", "read", "change_permissions"]}]},
        {"create_fs_path": True},
        {"fs_path": "/projects/"},
        {"default_file_create_mode": "644"},
        {"network_permissions": [{"rights": ["ALL"]}]},
    ],
)
def test_an_smb_entry_spelled_as_the_module_takes_it_is_the_same_entry(spelled):
    written = {"qumulo_tenants": [{"name": "Default", "smb_shares": [CAPTURED_SHARE]}]}

    result = host_vars_duplicates(written, {"qumulo_smb_shares": [{"share_name": "Projects", "fs_path": "/projects", **spelled}]})

    assert result["refusals"] == []
    assert len(result["left_out"]) == 1


@pytest.mark.parametrize(
    "spelled",
    [
        {"restrictions": [{"host_restrictions": ["10.0.0.0/24"]}]},
        {"restrictions": [{"host_restrictions": ["10.0.0.0/24"], "require_tls": False}]},
        {"fields_to_present_as_32_bit": ["ALL"]},
        {"fs_path": "/projects/", "create_fs_path": True},
    ],
)
def test_an_nfs_entry_spelled_as_the_module_takes_it_is_the_same_entry(spelled):
    written = {"qumulo_tenants": [{"name": "Default", "nfs_exports": [CAPTURED_EXPORT]}]}

    result = host_vars_duplicates(written, {"qumulo_nfs_exports": [{"export_path": "/projects", "fs_path": "/projects", **spelled}]})

    assert result["refusals"] == []
    assert len(result["left_out"]) == 1


def test_an_entry_whose_canonical_values_differ_is_still_refused():
    written = {"qumulo_tenants": [{"name": "Default", "smb_shares": [CAPTURED_SHARE]}]}

    result = host_vars_duplicates(written, {"qumulo_smb_shares": [{"share_name": "Projects", "permissions": [{"trustee": "Everyone", "rights": ["READ"]}]}]})

    assert result["refusals"][0].endswith("with other values of permissions")


def test_on_a_cluster_that_creates_the_entry_a_key_only_the_file_gives_differs_unless_a_create_gives_it():
    restricted = {**CAPTURED_SHARE, "network_permissions": [{"type": "ALLOWED", "address_ranges": ["10.0.0.0/24"], "rights": ["READ"]}]}
    group = {"qumulo_smb_shares": [{"share_name": "Projects", "fs_path": "/projects", "permissions": [{"trustee": "Everyone", "rights": ["ALL"]}]}]}

    def judged(share):
        return host_vars_duplicates({"qumulo_tenants": [{"name": "Default", "smb_shares": [share]}]}, group, cluster_holds_entries=False)

    assert judged(restricted)["refusals"] == [
        (
            "the SMB share Projects of tenant Default, which the inventory declares in qumulo_smb_shares[0] and the file in "
            "qumulo_tenants[Default].smb_shares[0] with other values of network_permissions, which the inventory's entry leaves out"
        )
    ]
    # Every key the captured share gives beside the group's is what a create gives it, so nothing is lost.
    assert judged(CAPTURED_SHARE)["refusals"] == []


def test_on_a_cluster_that_creates_the_entry_one_the_inventory_gives_without_permissions_is_refused():
    group = {"qumulo_smb_shares": [{"share_name": "Projects", "fs_path": "/projects"}]}

    result = host_vars_duplicates({"qumulo_tenants": [{"name": "Default", "smb_shares": [CAPTURED_SHARE]}]}, group, cluster_holds_entries=False)

    assert result["refusals"][0].endswith("with other values of permissions, which the inventory's entry leaves out")


def test_on_a_cluster_that_holds_the_entry_the_note_names_the_keys_no_entry_declares_now():
    described = {**CAPTURED_SHARE, "description": "team space", "require_encryption": True}
    group = {"qumulo_smb_shares": [{"share_name": "Projects", "fs_path": "/projects", "permissions": [{"trustee": "Everyone", "rights": ["ALL"]}]}]}

    result = host_vars_duplicates({"qumulo_tenants": [{"name": "Default", "smb_shares": [described]}]}, group)

    assert result["left_out"][0]["why"] == (
        "the inventory declares it in qumulo_smb_shares[0], and the baseline refuses an SMB share declared twice; the inventory's entry applies. "
        "The cluster keeps its description and require_encryption, which no entry declares now, so a rebuild from the inventory would not "
        "restore them"
    )


def test_no_empty_factory_mapping_is_left_behind():
    inventory = {"qumulo_tenants": [{"name": "Default", "smb_shares": [FILES], "nfs_exports": [ROOT_EXPORT]}]}
    written = {"qumulo_factory_defaults": {"smb_files_share": "absent", "nfs_root_export": "absent"}}

    assert "qumulo_factory_defaults" not in host_vars_duplicates(written, inventory)["variables"]


def test_a_shared_entry_for_all_tenants_keeps_only_the_present_ones_left_and_says_all_became_a_list():
    inventory = {"qumulo_tenants": [{"name": "eng", "smb_shares": [PROJECTS]}, {"name": "ops"}, {"name": "old", "state": "absent"}]}

    result = host_vars_duplicates({"qumulo_smb_shares": [{**PROJECTS, "tenants": "all"}]}, inventory)
    alone = host_vars_duplicates(
        {"qumulo_smb_shares": [{**PROJECTS, "tenants": "all"}]}, {"qumulo_tenants": inventory["qumulo_tenants"][:1] + inventory["qumulo_tenants"][2:]}
    )

    assert result["variables"]["qumulo_smb_shares"] == [{**PROJECTS, "tenants": ["ops"]}]
    assert result["left_out"][0]["why"].endswith(
        "; its tenants: all is written as the list of the other tenants, which does not cover a tenant added to the inventory later"
    )
    assert alone["variables"]["qumulo_smb_shares"] == []


def test_pr_331_s_heir_of_tenant_1_is_not_tenant_1_while_the_cluster_lacks_it():
    written = {
        "qumulo_tenants": [{"name": "Prod", "previous_name": "Default", "smb_shares": [FILES]}],
        "qumulo_factory_defaults": {"smb_files_share": "present"},
    }
    inventory = {"qumulo_factory_defaults": {"smb_files_share": "absent"}}

    lacking = host_vars_duplicates({"qumulo_tenants": written["qumulo_tenants"]}, inventory, lacks_tenant_1=True)
    holding = host_vars_duplicates({"qumulo_tenants": written["qumulo_tenants"]}, inventory)

    assert lacking["left_out"] == []
    assert [entry["what"] for entry in holding["left_out"]] == ["the SMB share Files of tenant Prod"]


def test_the_note_on_one_key_no_entry_declares_now_says_it():
    described = {**CAPTURED_SHARE, "description": "team space"}
    group = {"qumulo_smb_shares": [{"share_name": "Projects", "fs_path": "/projects", "permissions": [{"trustee": "Everyone", "rights": ["ALL"]}]}]}

    result = host_vars_duplicates({"qumulo_tenants": [{"name": "Default", "smb_shares": [described]}]}, group)

    assert result["left_out"][0]["why"].endswith(
        "The cluster keeps its description, which no entry declares now, so a rebuild from the inventory would not restore it"
    )


def test_a_null_key_in_the_inventory_s_entry_is_unset_as_the_role_and_module_take_it():
    written = {"qumulo_tenants": [{"name": "Default", "smb_shares": [CAPTURED_SHARE]}]}

    result = host_vars_duplicates(written, {"qumulo_smb_shares": [{"share_name": "Projects", "fs_path": "/projects", "description": None}]})

    assert result["refusals"] == []
    assert len(result["left_out"]) == 1


# Issue #335: when the inventory defines qumulo_tenants, the file cannot hold the captured one, so captured_tenants
# gives it, and what it holds is judged entry by entry against the inventory's.
CAPTURED = [
    {"name": "Default", "nfs_enabled": True, "networks": [], "smb_shares": [FILES, PROJECTS], "nfs_exports": [ROOT_EXPORT]},
    {"name": "eng", "nfs_enabled": False, "networks": [], "smb_shares": [{"share_name": "Code", "fs_path": "/code"}]},
]
FLAT = {"qumulo_smb_shares": [], "qumulo_nfs_exports": []}


def test_with_an_empty_inventory_qumulo_tenants_each_captured_share_is_written_flat_for_its_tenant():
    result = host_vars_duplicates(FLAT, {"qumulo_tenants": []}, captured_tenants=CAPTURED)

    assert result["variables"]["qumulo_smb_shares"] == [
        {**FILES, "tenants": ["Default"]},
        {**PROJECTS, "tenants": ["Default"]},
        {"share_name": "Code", "fs_path": "/code", "tenants": ["eng"]},
    ]
    assert result["variables"]["qumulo_nfs_exports"] == [{**ROOT_EXPORT, "tenants": ["Default"]}]
    assert [entry["what"] for entry in result["left_out"]] == ["tenant Default", "tenant eng"]
    assert "the inventory's qumulo_tenants does not declare it" in result["left_out"][0]["why"]
    assert result["refusals"] == []


def test_a_captured_share_the_inventory_s_tenant_declares_is_left_out_and_one_it_declares_otherwise_refused():
    same = host_vars_duplicates(
        FLAT,
        {"qumulo_tenants": [{"name": "Default", "smb_shares": [{"share_name": "projects", "fs_path": "/projects/", "access": []}]}]},
        captured_tenants=CAPTURED[:1],
    )
    other = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default", "smb_shares": [{**PROJECTS, "fs_path": "/x"}]}]}, captured_tenants=CAPTURED[:1])

    assert [share["share_name"] for share in same["variables"]["qumulo_smb_shares"]] == ["Files"]
    assert same["left_out"] == [
        {
            "what": "the SMB share Projects of tenant Default",
            "why": "the inventory declares it in qumulo_tenants[Default].smb_shares[0], and the baseline refuses an SMB share declared twice; "
            "the inventory's entry applies",
        }
    ]
    assert other["refusals"] == [
        (
            "the SMB share Projects of tenant Default, which the inventory declares in qumulo_tenants[Default].smb_shares[0] and the capture in "
            "qumulo_tenants[Default].smb_shares[1] with other values of fs_path"
        )
    ]


def test_a_tenant_the_inventory_declares_with_other_switches_is_refused_and_the_same_ones_pass():
    other = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default", "nfs_enabled": False}]}, captured_tenants=CAPTURED[:1])
    same = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default", "nfs_enabled": True}]}, captured_tenants=CAPTURED[:1])

    assert other["refusals"] == ["tenant Default, which the inventory declares in qumulo_tenants[Default] and the capture with other values of nfs_enabled"]
    assert same["refusals"] == [] and same["left_out"] == []


def test_a_tenant_the_inventory_removes_has_nothing_of_it_written():
    result = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default"}, {"name": "eng", "state": "absent"}]}, captured_tenants=CAPTURED)

    assert [share["share_name"] for share in result["variables"]["qumulo_smb_shares"]] == ["Files", "Projects"]
    assert result["left_out"] == [
        {
            "what": "tenant eng",
            "why": "the inventory declares it state: absent, so the next baseline deletes it once the inventory declares or claims each share "
            "and export it holds; what the capture holds under it is not written",
        }
    ]


def test_a_captured_share_neither_flat_list_of_the_file_can_hold_is_noted():
    result = host_vars_duplicates(
        {"qumulo_nfs_exports": []}, {"qumulo_tenants": [{"name": "Default"}], "qumulo_smb_shares": [FILES]}, captured_tenants=CAPTURED[:1]
    )

    assert "qumulo_smb_shares" not in result["variables"]
    assert result["left_out"] == [
        {
            "what": "the SMB share Files of tenant Default",
            "why": "the inventory declares it in qumulo_smb_shares[0], and the baseline refuses an SMB share declared twice; the inventory's entry applies",
        },
        {
            "what": "the SMB share Projects of tenant Default",
            "why": "the inventory defines both qumulo_tenants and qumulo_smb_shares, so a host_vars file can hold it in neither; declare it under "
            "tenant Default in the inventory",
        },
    ]


def test_a_captured_tenant_network_is_refused_unless_the_inventory_lists_it_under_that_tenant():
    captured = [{"name": "Default", "networks": [{"id": 1}, {"id": 2}]}]
    inventory = {"qumulo_tenants": [{"name": "Default", "networks": [{"id": 1}]}, {"name": "eng", "networks": [{"id": 2}]}]}

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=captured)

    assert result["refusals"] == ["network 2, which tenant Default holds and the inventory's qumulo_tenants does not list under Default"]
    assert host_vars_duplicates(FLAT, {"qumulo_tenants": []}, captured_tenants=captured)["refusals"] == [
        "network 1, which tenant Default holds and the inventory's qumulo_tenants does not list under Default",
        "network 2, which tenant Default holds and the inventory's qumulo_tenants does not list under Default",
    ]


def test_captured_tenants_count_only_while_the_file_leaves_qumulo_tenants_out():
    written = {**FLAT, "qumulo_tenants": CAPTURED}

    assert host_vars_duplicates(written, {"qumulo_tenants": []}, captured_tenants=CAPTURED) == {"variables": written, "left_out": [], "refusals": []}


def test_a_switch_the_capture_does_not_hold_is_not_compared():
    # On a cloud cluster capture writes no service switches, since no tenant write is possible there.
    captured = [{"name": "Default", "networks": []}]

    result = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default", "smb_enabled": True}]}, captured_tenants=captured)

    assert result["refusals"] == []


# PR 361's walkthrough: beside the inventory's qumulo_tenants, the baseline takes tenant 1, the one tenant and the
# tenants a captured tenants: all names from the cluster, so the filter takes them from the captured tenants.
SHARED = {"share_name": "Shared", "fs_path": "/shared"}
ONLY_DEFAULT = [{"name": "Default", "networks": [], "smb_shares": [FILES, PROJECTS]}]


@pytest.mark.parametrize("declared", [[], [{"name": "eng"}]])
def test_the_inventory_s_factory_removal_claims_the_captured_tenant_1_beside_its_qumulo_tenants(declared):
    inventory = {"qumulo_tenants": declared, "qumulo_factory_defaults": {"smb_files_share": "absent"}}

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=ONLY_DEFAULT)

    assert [share["share_name"] for share in result["variables"]["qumulo_smb_shares"]] == ["Projects"]
    assert {"what": "the SMB share Files of tenant Default", "why": result["left_out"][-1]["why"]} in result["left_out"]
    assert "the inventory removes it, in qumulo_factory_defaults.smb_files_share" in result["left_out"][-1]["why"]


def test_a_flat_inventory_entry_without_tenants_claims_the_cluster_s_one_tenant_beside_an_empty_qumulo_tenants():
    written = {"qumulo_nfs_exports": []}

    other = host_vars_duplicates(written, {"qumulo_tenants": [], "qumulo_smb_shares": [{**PROJECTS, "description": "other"}]}, captured_tenants=ONLY_DEFAULT)
    same = host_vars_duplicates(written, {"qumulo_tenants": [], "qumulo_smb_shares": [PROJECTS]}, captured_tenants=ONLY_DEFAULT)

    assert other["refusals"] == [
        (
            "the SMB share Projects of tenant Default, which the inventory declares in qumulo_smb_shares[0] and the capture in "
            "qumulo_tenants[Default].smb_shares[1] with other values of description"
        )
    ]
    assert [entry["what"] for entry in same["left_out"]][:2] == ["tenant Default", "the SMB share Projects of tenant Default"]
    assert same["left_out"][1]["why"].startswith("the inventory declares it in qumulo_smb_shares[0]")


def test_a_captured_tenants_all_entry_is_written_as_the_captured_tenants():
    captured = [{"name": "A", "networks": [], "smb_shares": [SHARED]}, {"name": "B", "networks": [], "smb_shares": [SHARED]}]
    written = {"qumulo_smb_shares": [{**SHARED, "tenants": "all"}], "qumulo_nfs_exports": []}

    empty = host_vars_duplicates(written, {"qumulo_tenants": []}, captured_tenants=[{**tenant, "smb_shares": []} for tenant in captured])
    partial = host_vars_duplicates(
        written, {"qumulo_tenants": [{"name": "A", "smb_shares": [SHARED]}]}, captured_tenants=[{**t, "smb_shares": []} for t in captured]
    )

    assert empty["variables"]["qumulo_smb_shares"] == [{**SHARED, "tenants": ["A", "B"]}]
    assert {
        "what": "the tenants of the SMB share Shared",
        "why": "beside the inventory's qumulo_tenants, tenants: all would mean the tenants the inventory declares, so it is written as the "
        "cluster's tenants, A and B",
    } in empty["left_out"]
    assert partial["variables"]["qumulo_smb_shares"] == [{**SHARED, "tenants": ["B"]}]
    assert "the SMB share Shared of tenant A" in [entry["what"] for entry in partial["left_out"]]


def test_a_captured_tenant_the_inventory_renames_is_matched_by_its_previous_name():
    captured = [{"name": "Default", "networks": [{"id": 1}], "smb_shares": [PROJECTS]}]
    inventory = {"qumulo_tenants": [{"name": "Corp", "previous_name": "Default", "networks": [{"id": 1}]}]}

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=captured)

    assert result["refusals"] == []
    assert result["left_out"] == []
    assert result["variables"]["qumulo_smb_shares"] == [{**PROJECTS, "tenants": ["Corp"]}]


def test_a_captured_tenant_network_the_inventory_lists_with_other_values_is_refused():
    captured = [{"name": "Default", "networks": [{"id": 1, "type": "DHCP"}]}]
    inventory = {"qumulo_tenants": [{"name": "Default", "networks": [{"id": 1, "type": "STATIC", "ip_ranges": ["10.0.0.10-20"]}]}]}

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=captured)

    assert result["refusals"] == [
        "network 1 of tenant Default, which the inventory lists in qumulo_tenants[Default].networks[0] and the capture with other values of type, ip_ranges"
    ]


def test_a_captured_tenant_network_the_inventory_lists_flat_for_that_tenant_is_listed():
    captured = [{"name": "Default", "networks": [{"id": 1, "type": "DHCP"}]}]
    inventory = {"qumulo_tenants": [{"name": "Default"}], "qumulo_network": {"frontend_networks": [{"id": 1, "tenant": "Default"}]}}

    assert host_vars_duplicates(FLAT, inventory, captured_tenants=captured)["refusals"] == []


def test_the_capture_s_absent_default_is_noted_as_not_written_and_not_as_a_live_tenant():
    captured = [{"name": "Default", "state": "absent"}, {"name": "Prod", "networks": []}]

    result = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Prod"}]}, captured_tenants=captured, lacks_tenant_1=True)
    declared = host_vars_duplicates(
        FLAT, {"qumulo_tenants": [{"name": "Prod"}, {"name": "Default", "state": "absent"}]}, captured_tenants=captured, lacks_tenant_1=True
    )

    assert result["left_out"] == [
        {
            "what": "the capture's Default with state: absent",
            "why": "it has a rebuild delete the Default a newly formed cluster has, and a host_vars file cannot hold qumulo_tenants beside the "
            "inventory's, so it is not written; declare it in the inventory's qumulo_tenants",
        }
    ]
    assert declared["left_out"] == []


def test_the_note_on_an_undeclared_tenant_other_than_tenant_1_says_a_rebuild_refuses_its_entries():
    result = host_vars_duplicates(FLAT, {"qumulo_tenants": []}, captured_tenants=CAPTURED)

    assert not result["left_out"][0]["why"].endswith("until qumulo_tenants declares it")
    assert result["left_out"][1]["why"].endswith("; a rebuild from the inventory refuses the entries that name it until qumulo_tenants declares it")


def test_a_null_switch_in_the_inventory_s_tenant_is_unset():
    assert host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default", "nfs_enabled": None}]}, captured_tenants=CAPTURED[:1])["refusals"] == []


@pytest.mark.parametrize(("given", "refused"), [({"session_encryption": "NONE"}, False), ({"session_encryption": "REQUIRED"}, True), ("inherit", True)])
def test_a_tenant_s_settings_compare_by_the_keys_the_inventory_gives(given, refused):
    captured = [{"name": "Default", "networks": [], "smb_settings": {"session_encryption": "NONE", "signing_required": False}}]

    result = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Default", "smb_settings": given}]}, captured_tenants=captured)

    assert result["refusals"] == (
        ["tenant Default, which the inventory declares in qumulo_tenants[Default] and the capture with other values of smb_settings"] if refused else []
    )


def test_a_captured_export_the_inventory_s_tenant_declares_otherwise_is_refused():
    inventory = {"qumulo_tenants": [{"name": "Default", "nfs_exports": [{"export_path": "/", "fs_path": "/other"}]}]}

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=CAPTURED[:1])

    assert result["refusals"] == [
        (
            "the NFS export / of tenant Default, which the inventory declares in qumulo_tenants[Default].nfs_exports[0] and the capture in "
            "qumulo_tenants[Default].nfs_exports[0] with other values of fs_path"
        )
    ]


def test_the_rebuild_warning_covers_a_renamed_tenant_1_since_a_rebuild_forms_it_as_default():
    captured = [{"name": "Corp", "previous_name": "Default", "networks": []}]

    result = host_vars_duplicates(FLAT, {"qumulo_tenants": []}, captured_tenants=captured)

    # Declaring Corp alone would have a rebuild create it beside the Default it forms, not rename that Default.
    assert result["left_out"][0]["why"].endswith(
        "a rebuild from the inventory refuses the entries that name it until qumulo_tenants declares it with previous_name: Default"
    )


# Round 2 of PR 361's walkthrough.
def test_tenant_1_is_the_cluster_s_even_when_the_inventory_renames_a_default_the_cluster_no_longer_holds():
    captured = [{"name": "Main", "previous_name": "Default", "networks": [], "smb_shares": [FILES]}]
    inventory = {"qumulo_tenants": [{"name": "Corp", "previous_name": "Default"}], "qumulo_factory_defaults": {"smb_files_share": "absent"}}

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=captured)

    assert result["refusals"] == []
    assert result["variables"]["qumulo_smb_shares"] == []
    assert "the SMB share Files of tenant Main" in [entry["what"] for entry in result["left_out"]]


def test_a_rename_already_done_matches_no_other_captured_tenant():
    captured = [
        {"name": "Corp", "previous_name": "Default", "networks": [], "smb_shares": [PROJECTS]},
        {"name": "Default", "networks": [], "smb_shares": [{"share_name": "D1", "fs_path": "/d1"}]},
    ]

    result = host_vars_duplicates(FLAT, {"qumulo_tenants": [{"name": "Corp", "previous_name": "Default"}]}, captured_tenants=captured)

    assert result["variables"]["qumulo_smb_shares"] == [{**PROJECTS, "tenants": ["Corp"]}, {"share_name": "D1", "fs_path": "/d1", "tenants": ["Default"]}]
    assert [entry["what"] for entry in result["left_out"]] == ["tenant Default"]


def test_a_tenant_network_listed_without_vlan_id_is_untagged():
    tagged = [{"name": "Default", "networks": [{"id": 2, "vlan_id": 20, "mtu": 1500}]}]
    untagged = [{"name": "Default", "networks": [{"id": 2}]}]
    listed = {"qumulo_tenants": [{"name": "Default", "networks": [{"id": 2}]}]}
    flat = {"qumulo_tenants": [{"name": "Default"}], "qumulo_network": {"frontend_networks": [{"id": 2, "tenant": "Default"}]}}

    assert host_vars_duplicates(FLAT, listed, captured_tenants=tagged)["refusals"] == [
        (
            "network 2 of tenant Default, which the inventory lists in qumulo_tenants[Default].networks[0] and the capture with other values of vlan_id "
            "(omitted under a tenant's entry, which is untagged)"
        )
    ]
    assert host_vars_duplicates(FLAT, listed, captured_tenants=untagged)["refusals"] == []
    # A flat network takes no vlan_id; the tenant's VLAN comes from elsewhere.
    assert host_vars_duplicates(FLAT, flat, captured_tenants=tagged)["refusals"] == []


def test_a_tenant_the_inventory_removes_still_counts_against_the_one_tenant():
    inventory = {"qumulo_tenants": [{"name": "eng", "state": "absent"}], "qumulo_smb_shares": [PROJECTS]}

    result = host_vars_duplicates({"qumulo_nfs_exports": []}, inventory, captured_tenants=CAPTURED)

    assert not any(entry["why"].startswith("the inventory declares it in qumulo_smb_shares") for entry in result["left_out"])


def test_tenants_all_is_kept_when_the_inventory_declares_the_captured_tenants():
    captured = [{"name": "A", "networks": []}, {"name": "B", "networks": []}]
    written = {"qumulo_smb_shares": [{**SHARED, "tenants": "all"}], "qumulo_nfs_exports": []}

    result = host_vars_duplicates(written, {"qumulo_tenants": [{"name": "A"}, {"name": "B"}]}, captured_tenants=captured)

    assert result == {"variables": written, "left_out": [], "refusals": []}


def test_a_captured_tenants_all_entry_names_the_tenants_the_inventory_removes_even_when_it_removes_every_one():
    # Kept as all, it would mean the tenant the inventory creates, which never held it; left out, nothing would claim
    # the removed tenants' copies (issue #598).
    captured = [{"name": "Default", "networks": []}, {"name": "B", "networks": []}]
    written = {"qumulo_smb_shares": [{**SHARED, "tenants": "all"}], "qumulo_nfs_exports": []}
    inventory = {"qumulo_tenants": [{"name": "Default", "state": "absent"}, {"name": "B", "state": "absent"}, {"name": "C"}]}

    result = host_vars_duplicates(written, inventory, captured_tenants=captured)

    assert result["variables"]["qumulo_smb_shares"] == [{**SHARED, "tenants": ["Default", "B"]}]
    assert {
        "what": "the tenants of the SMB share Shared",
        "why": "beside the inventory's qumulo_tenants, tenants: all would mean the tenants the inventory declares, so it is written as the "
        "cluster's tenants, Default and B; it keeps Default and B, which the inventory removes, since the baseline reads a removed tenant "
        "in the list as the removal of its copy",
    } in result["left_out"]


# Issue #362: the clone beside the target's inventory's qumulo_tenants. The target is fresh, so the cluster's tenants are
# the target's, given in cluster_tenants, not the captured ones: a captured tenant the inventory does not declare and the
# target does not hold is one nothing creates, and a switch or setting the inventory's entry leaves out takes the
# target's value, or the create default for a tenant the run creates. Each shape either writes every captured share and
# export, leaves it out for an inventory entry that applies, or refuses, so nothing of a tenant is dropped unseen.
ON = {"web_ui_enabled": True, "rest_api_enabled": True, "ssh_enabled": True, "replication_enabled": True, "nfs_enabled": True, "smb_enabled": True}
FORMED = [{"name": "Default", **ON, "smb_settings": "inherit", "nfs_settings": "inherit", "smb_shares": [FILES], "nfs_exports": [ROOT_EXPORT]}]
CODE = {"share_name": "Code", "fs_path": "/code"}
CODE_EXPORT = {"export_path": "/code", "fs_path": "/code"}
SOURCE_DEFAULT = {"name": "Default", **ON, "smb_settings": "inherit", "nfs_settings": "inherit", "smb_shares": [FILES, PROJECTS], "nfs_exports": [ROOT_EXPORT]}
ENG_SETTINGS = {**ON, "ssh_enabled": False, "smb_settings": {"signing_required": True}, "nfs_settings": "inherit"}
SOURCE_ENG = {"name": "eng", **ENG_SETTINGS, "smb_shares": [CODE], "nfs_exports": [CODE_EXPORT]}
ENG = {"name": "eng", **ENG_SETTINGS}
CORP = {"name": "Corp", "previous_name": "Default"}
SERVING = {**ON, "smb_settings": "inherit", "nfs_settings": "inherit"}  # the switches and settings a formed tenant 1 has
A, B = {"share_name": "A", "fs_path": "/a"}, {"share_name": "B", "fs_path": "/b"}
DEFAULT_FLAT = (
    [{**FILES, "tenants": ["Default"]}, {**PROJECTS, "tenants": ["Default"]}],
    [{**ROOT_EXPORT, "tenants": ["Default"]}],
)
ENG_FLAT = ([{**CODE, "tenants": ["eng"]}], [{**CODE_EXPORT, "tenants": ["eng"]}])
# Each tenant refusal ends with the entry to declare, as the source holds the tenant.
SWITCHES = "web_ui_enabled: true, rest_api_enabled: true, ssh_enabled: {}, replication_enabled: true, nfs_enabled: true, smb_enabled: true"
ENG_ENTRY = f"(the entry as the source holds it: {{name: eng, {SWITCHES.format('false')}, smb_settings: {{signing_required: true}}, nfs_settings: inherit}})"
CORP_ENTRY = (
    f"(the entry as the source holds it: {{name: Corp, previous_name: Default, {SWITCHES.format('true')}, smb_settings: inherit, nfs_settings: inherit}})"
)
NOT_HELD = (
    "tenant eng, which the inventory's qumulo_tenants does not declare and the target does not hold, so nothing creates it for its shares and "
    f"exports {ENG_ENTRY}"
)


def cloned(inventory, captured, variables=None, cluster=None):
    variables, cluster = FLAT if variables is None else variables, FORMED if cluster is None else cluster
    return host_vars_duplicates(variables, inventory, cluster_holds_entries=False, captured_tenants=captured, cluster_tenants=cluster)


@pytest.mark.parametrize(
    ("inventory", "captured", "smb", "nfs", "refusals"),
    [
        pytest.param([], [SOURCE_DEFAULT], *DEFAULT_FLAT, [], id="empty-list-tenant-1-alone"),
        pytest.param([], [SOURCE_DEFAULT, SOURCE_ENG], None, None, [NOT_HELD], id="empty-list-a-tenant-the-target-lacks"),
        pytest.param(
            [],
            [{**SOURCE_DEFAULT, "ssh_enabled": False}],
            None,
            None,
            [
                (
                    "tenant Default, which the inventory's qumulo_tenants does not declare and the source holds with other values of ssh_enabled "
                    f"than the target (the entry as the source holds it: {{name: Default, {SWITCHES.format('false')}, smb_settings: inherit, "
                    "nfs_settings: inherit})"
                )
            ],
            id="empty-list-tenant-1-with-other-switches",
        ),
        pytest.param(
            [],
            [{**SOURCE_DEFAULT, **CORP}],
            None,
            None,
            [f"tenant Corp, which the target holds as Default and the inventory's qumulo_tenants does not rename to Corp {CORP_ENTRY}"],
            id="empty-list-tenant-1-renamed",
        ),
        pytest.param(
            [{"name": "Corp"}],
            [{**SOURCE_DEFAULT, **CORP}],
            None,
            None,
            [f"tenant Corp, which the target holds as Default and the inventory's qumulo_tenants does not rename to Corp {CORP_ENTRY}"],
            id="declares-the-renamed-tenant-1-without-its-rename",
        ),
        pytest.param([ENG], [SOURCE_DEFAULT, SOURCE_ENG], DEFAULT_FLAT[0] + ENG_FLAT[0], DEFAULT_FLAT[1] + ENG_FLAT[1], [], id="declares-the-other-tenant"),
        pytest.param([ENG], [SOURCE_ENG], *ENG_FLAT, [], id="declares-a-tenant-the-run-creates"),
        pytest.param(
            [{"name": "eng"}],
            [SOURCE_ENG],
            None,
            None,
            [
                (
                    "tenant eng, which the inventory declares in qumulo_tenants[eng] and the source with other values of web_ui_enabled, "
                    f"rest_api_enabled, replication_enabled, nfs_enabled, smb_enabled, smb_settings, which the inventory's entry leaves out {ENG_ENTRY}"
                )
            ],
            id="declares-a-tenant-the-run-creates-without-its-switches",
        ),
        pytest.param(
            [{**ENG, "smb_enabled": False}],
            [SOURCE_ENG],
            None,
            None,
            [f"tenant eng, which the inventory declares in qumulo_tenants[eng] and the source with other values of smb_enabled {ENG_ENTRY}"],
            id="declares-a-tenant-with-other-switches",
        ),
        pytest.param([{"name": "Default"}], [SOURCE_DEFAULT], *DEFAULT_FLAT, [], id="declares-tenant-1-without-its-switches"),
        pytest.param(
            [{"name": "Corp", "previous_name": "Default"}],
            [SOURCE_DEFAULT],
            [{**FILES, "tenants": ["Corp"]}, {**PROJECTS, "tenants": ["Corp"]}],
            [{**ROOT_EXPORT, "tenants": ["Corp"]}],
            [],
            id="renames-tenant-1",
        ),
        pytest.param(
            [CORP],
            [{**SOURCE_DEFAULT, **CORP}],
            [{**FILES, "tenants": ["Corp"]}, {**PROJECTS, "tenants": ["Corp"]}],
            [{**ROOT_EXPORT, "tenants": ["Corp"]}],
            [],
            id="declares-the-renamed-tenant-1",
        ),
        pytest.param(
            [{**ENG, "smb_shares": [{**CODE, "fs_path": "/elsewhere"}]}],
            [SOURCE_ENG],
            None,
            None,
            [
                (
                    "the SMB share Code of tenant eng, which the inventory declares in qumulo_tenants[eng].smb_shares[0] and the source in "
                    "qumulo_tenants[eng].smb_shares[0] with other values of fs_path"
                )
            ],
            id="declares-a-share-with-other-values",
        ),
        pytest.param(
            [{**ENG, "smb_shares": [CODE]}],
            [{**SOURCE_ENG, "smb_shares": [{**CODE, "require_encryption": True}]}],
            None,
            None,
            [
                (
                    "the SMB share Code of tenant eng, which the inventory declares in qumulo_tenants[eng].smb_shares[0] and the source in "
                    "qumulo_tenants[eng].smb_shares[0] with other values of require_encryption, which the inventory's entry leaves out"
                )
            ],
            id="declares-a-share-without-a-key-the-source-sets",
        ),
        # The baseline renames the target's Default to Corp through previous_name and creates a new Default.
        pytest.param(
            [{**CORP, **SERVING}, {"name": "Default", **SERVING}],
            [{**SOURCE_DEFAULT, **CORP, "smb_shares": [FILES, A]}, {"name": "Default", **SERVING, "smb_shares": [B]}],
            [{**FILES, "tenants": ["Corp"]}, {**A, "tenants": ["Corp"]}, {**B, "tenants": ["Default"]}],
            [{**ROOT_EXPORT, "tenants": ["Corp"]}],
            [],
            id="renames-tenant-1-and-declares-a-new-default",
        ),
        # The entry renames the target's Default, the source's Default's holder, to eng, which the source's eng would get too.
        pytest.param(
            [{"name": "eng", "previous_name": "Default", **SERVING}],
            [SOURCE_DEFAULT, {**SOURCE_ENG, **SERVING, "smb_shares": [CODE, FILES]}],
            None,
            None,
            [
                (
                    "tenants Default and eng of the source, which the target would hold as one tenant, eng, since the inventory's "
                    "qumulo_tenants[eng] renames the target's Default to eng through previous_name"
                )
            ],
            id="renames-tenant-1-to-another-source-tenant-s-name",
        ),
        # No entry renames: the source's renamed tenant 1 is the target's Default, as is the source's second Default.
        pytest.param(
            [{"name": "Default"}],
            [{**SOURCE_DEFAULT, **CORP}, {"name": "Default", **SERVING, "smb_shares": [B]}],
            None,
            None,
            ["tenants Corp and Default of the source, which the target would hold as one tenant, Default, since the source's Corp is the target's tenant 1"],
            id="a-renamed-tenant-1-beside-a-second-default",
        ),
        # The tenant module's create gives false to a switch left unset; adoption reads a null as the cluster's value.
        pytest.param(
            [{**ENG, "smb_enabled": None}],
            [SOURCE_ENG],
            None,
            None,
            [
                (
                    "tenant eng, which the inventory declares in qumulo_tenants[eng] and the source with other values of smb_enabled, which the "
                    f"inventory's entry leaves out {ENG_ENTRY}"
                )
            ],
            id="a-null-switch-on-a-tenant-the-run-creates",
        ),
        pytest.param(
            [],
            [{**SOURCE_DEFAULT, "smb_settings": {"signing_required": True}}],
            None,
            None,
            [
                (
                    "tenant Default, which the inventory's qumulo_tenants does not declare and the source holds with other values of smb_settings "
                    f"than the target (the entry as the source holds it: {{name: Default, {SWITCHES.format('true')}, smb_settings: "
                    "{signing_required: true}, nfs_settings: inherit})"
                )
            ],
            id="empty-list-tenant-1-with-an-override-the-target-inherits",
        ),
        pytest.param(
            [],
            [{**SOURCE_DEFAULT, "ssh_enabled": False}, SOURCE_ENG],
            None,
            None,
            [
                (
                    "tenant Default, which the inventory's qumulo_tenants does not declare and the source holds with other values of ssh_enabled "
                    f"than the target (the entry as the source holds it: {{name: Default, {SWITCHES.format('false')}, smb_settings: inherit, "
                    "nfs_settings: inherit})"
                ),
                NOT_HELD,
            ],
            id="two-refusals-in-one-run",
        ),
    ],
)
def test_the_clone_writes_or_refuses_each_captured_tenant_beside_the_inventory_s_qumulo_tenants(inventory, captured, smb, nfs, refusals):
    result = cloned({"qumulo_tenants": inventory}, captured)

    assert result["refusals"] == refusals
    if not refusals:
        assert result["variables"]["qumulo_smb_shares"] == smb
        assert result["variables"]["qumulo_nfs_exports"] == nfs


def test_the_clone_leaves_out_a_captured_share_the_inventory_s_tenant_declares_the_same_way():
    result = cloned({"qumulo_tenants": [{**ENG, "smb_shares": [CODE]}]}, [SOURCE_ENG])

    assert result["refusals"] == []
    assert result["variables"]["qumulo_smb_shares"] == []
    assert result["variables"]["qumulo_nfs_exports"] == ENG_FLAT[1]
    assert [entry["what"] for entry in result["left_out"]] == ["the SMB share Code of tenant eng"]


def test_the_clone_notes_a_tenant_the_inventory_removes_and_writes_nothing_of_it():
    inventory = {"qumulo_tenants": [{"name": "eng", "state": "absent"}]}
    captured = [SOURCE_DEFAULT, {**SOURCE_ENG, "smb_shares": [CODE, A]}]

    result, held = cloned(inventory, captured), cloned(inventory, captured, cluster=[*FORMED, ENG])

    assert result["refusals"] == []
    assert (result["variables"]["qumulo_smb_shares"], result["variables"]["qumulo_nfs_exports"]) == DEFAULT_FLAT
    notes = {entry["what"]: entry["why"] for entry in result["left_out"]}
    assert (
        notes["tenant eng"] == "the inventory declares it state: absent, so the target does not get it, and its 2 SMB shares and 1 NFS export are not written"
    )
    # A target that holds the tenant deletes it, as adoption's cluster does.
    assert {entry["what"]: entry["why"] for entry in held["left_out"]}["tenant eng"].startswith(
        "the inventory declares it state: absent, so the next baseline deletes it"
    )


@pytest.mark.parametrize(
    ("defined", "variables", "what"),
    [
        ({"qumulo_smb_shares": [FILES]}, {"qumulo_nfs_exports": []}, "the SMB share Projects of tenant Default"),
        ({"qumulo_nfs_exports": []}, {"qumulo_smb_shares": []}, "the NFS export / of tenant Default"),
    ],
    ids=["smb", "nfs"],
)
def test_the_clone_notes_a_captured_share_neither_flat_list_of_the_file_can_hold(defined, variables, what):
    """The inventory defines the flat list, so its value applies, as for the source's own flat entries, which the file
    leaves out with the variable."""
    variable = next(iter(defined))

    result = cloned({"qumulo_tenants": [], **defined}, [SOURCE_DEFAULT], variables=variables)

    assert result["refusals"] == []
    assert {
        "what": what,
        "why": f"the inventory defines both qumulo_tenants and {variable}, so a host_vars file can hold it in neither, and the baseline does not "
        "create it; declare it under tenant Default in the inventory's qumulo_tenants",
    } in result["left_out"]


def test_the_clone_writes_a_captured_tenants_all_entry_as_the_captured_tenants():
    written = {"qumulo_smb_shares": [{**SHARED, "tenants": "all"}], "qumulo_nfs_exports": []}
    captured = [{**SOURCE_DEFAULT, "smb_shares": [], "nfs_exports": []}, {**SOURCE_ENG, "smb_shares": [], "nfs_exports": []}]

    result = cloned({"qumulo_tenants": [ENG, {"name": "extra"}]}, captured, variables=written)

    assert result["refusals"] == []
    assert result["variables"]["qumulo_smb_shares"] == [{**SHARED, "tenants": ["Default", "eng"]}]


# A tenant override as capture writes it holds every option. The baseline creates one from the target's global settings
# with the entry's keys over them, and changes only the entry's keys of one the target holds.
SMB_GLOBAL = {"session_encryption": "NONE", "signing_required": False, "hide_shares_from_unauthorized_users": False}
NFS_GLOBAL = {"v4_enabled": False, "auth_sys_enabled": True}
SIGNING = {**SMB_GLOBAL, "signing_required": True}
ENCRYPTED = {**SIGNING, "session_encryption": "REQUIRED"}
LEAVES_OUT = "tenant eng, which the inventory declares in qumulo_tenants[eng] and the source with other values of {}, which the inventory's entry leaves out"


def without_entries(refusals):
    """The refusals without the entry each tenant refusal ends with, which the table pins."""
    return [refusal.split(" (the entry as the source holds it: ", 1)[0] for refusal in refusals]


@pytest.mark.parametrize(
    ("source", "inventory", "file", "held", "refused"),
    [
        pytest.param(ENCRYPTED, {}, SMB_GLOBAL, None, ["smb_settings.session_encryption"], id="created-differs-from-the-file-s-global"),
        pytest.param(SIGNING, {}, SMB_GLOBAL, None, [], id="created-agrees-with-the-file-s-global"),
        pytest.param(ENCRYPTED, {}, SMB_GLOBAL, {"smb_settings": SIGNING}, ["smb_settings.session_encryption"], id="held-override-differs"),
        pytest.param(ENCRYPTED, {}, ENCRYPTED, {"smb_settings": SIGNING}, ["smb_settings.session_encryption"], id="held-override-wins-over-global"),
        pytest.param(ENCRYPTED, {}, SMB_GLOBAL, {"smb_settings": "inherit"}, ["smb_settings.session_encryption"], id="held-inherit-takes-the-global"),
        pytest.param(ENCRYPTED, {"session_encryption": "REQUIRED"}, None, None, [], id="inventory-global-over-the-target-s"),
        pytest.param(ENCRYPTED, {"signing_required": True}, None, None, ["smb_settings.session_encryption"], id="inventory-global-omits-the-key"),
    ],
)
def test_the_clone_compares_the_settings_a_tenant_s_entry_leaves_out_with_those_the_target_will_hold(source, inventory, file, held, refused):
    """Issue #362, ruling 5: a key the entry's smb_settings leaves out takes the held override's value, or the global
    settings' for an override the first pass creates: the file's, or the inventory's over the target's."""
    entry = {**ENG, "smb_settings": {"signing_required": True}}
    variables = {**FLAT, **({"qumulo_smb_settings": file} if file else {})}
    cluster = FORMED + ([{**ENG, **held}] if held else [])
    target = {"qumulo_smb_settings": SMB_GLOBAL, "qumulo_nfs_settings": NFS_GLOBAL}

    result = host_vars_duplicates(
        variables,
        {"qumulo_tenants": [entry], **({"qumulo_smb_settings": inventory} if inventory else {})},
        cluster_holds_entries=False,
        captured_tenants=[{**SOURCE_ENG, "smb_settings": source}],
        cluster_tenants=cluster,
        cluster_settings=target,
    )

    assert without_entries(result["refusals"]) == ([LEAVES_OUT.format(", ".join(refused))] if refused else [])


def test_the_clone_compares_the_nfs_settings_a_tenant_s_entry_leaves_out_too():
    entry = {**ENG, "nfs_settings": {"v4_enabled": True}}
    captured = [{**SOURCE_ENG, "nfs_settings": {**NFS_GLOBAL, "v4_enabled": True, "auth_sys_enabled": False}}]

    result = cloned({"qumulo_tenants": [entry]}, captured, variables={**FLAT, "qumulo_nfs_settings": NFS_GLOBAL})

    assert without_entries(result["refusals"]) == [LEAVES_OUT.format("nfs_settings.auth_sys_enabled")]


def test_the_clone_notes_a_source_tenant_the_inventory_names_otherwise_on_the_target():
    """Ruling 3: [{name: Default}] beside a source whose tenant 1 is Corp names the target's tenant 1, so the source's
    shares go to Default, and a note says the source's name is not kept."""
    result = cloned({"qumulo_tenants": [{"name": "Default"}]}, [{**SOURCE_DEFAULT, **CORP}])

    assert result["refusals"] == []
    assert (result["variables"]["qumulo_smb_shares"], result["variables"]["qumulo_nfs_exports"]) == DEFAULT_FLAT
    assert {"what": "tenant Default", "why": "it is the source's Corp, which the inventory's entry names Default on the target, so Corp is not kept"} in (
        result["left_out"]
    )


def test_the_clone_says_a_source_tenant_named_as_the_target_s_tenant_1_is_not_held_since_tenant_1_is_another_s():
    # The target's Default is its tenant 1, which the source's Corp is.
    result = cloned({"qumulo_tenants": [CORP]}, [{**SOURCE_DEFAULT, **CORP}, {"name": "Default", **SERVING, "smb_shares": [B]}])

    assert without_entries(result["refusals"]) == [
        (
            "tenant Default, which the inventory's qumulo_tenants does not declare and the target holds only as its tenant 1, which is the source's "
            "Corp, so nothing creates it for its shares and exports"
        )
    ]


def test_the_clone_names_the_target_s_tenants_in_a_shared_entry_s_tenants_list():
    """A share several source tenants hold is captured flat with their names, which the baseline reads as the target's."""
    pub = {"share_name": "Pub", "fs_path": "/pub"}
    written = {"qumulo_smb_shares": [{**pub, "tenants": ["Corp", "eng", "ops"]}], "qumulo_nfs_exports": []}
    corp, eng, ops = {**SOURCE_DEFAULT, **CORP, "smb_shares": [], "nfs_exports": []}, {**SOURCE_ENG, "smb_shares": [], "nfs_exports": []}, {"name": "ops"}

    result = cloned({"qumulo_tenants": [{"name": "Default"}, ENG, {"name": "ops", "state": "absent"}]}, [corp, eng, ops], variables=written)
    declared = cloned({"qumulo_tenants": [{"name": "Default", "smb_shares": [pub]}, ENG]}, [corp, eng], variables=written)
    unknown = cloned({"qumulo_tenants": [{"name": "Default"}]}, [corp], variables=written)

    assert result["refusals"] == []
    # The target does not hold ops, which the inventory removes, so it holds no copy for the list to claim for removal.
    assert result["variables"]["qumulo_smb_shares"] == [{**pub, "tenants": ["Default", "eng"]}]
    assert "tenant ops of the SMB share Pub" not in [entry["what"] for entry in result["left_out"]]
    assert declared["variables"]["qumulo_smb_shares"] == [{**pub, "tenants": ["eng"]}]
    assert "the SMB share Pub of tenant Default" in [entry["what"] for entry in declared["left_out"]]
    # A refusal of a tenant begins with it, as the troubleshooting page quotes the tenant refusals (issue #598).
    assert unknown["refusals"] == [
        "tenant eng, which the SMB share Pub names in the source's qumulo_smb_shares[0] and the source's tenants do not include",
        "tenant ops, which the SMB share Pub names in the source's qumulo_smb_shares[0] and the source's tenants do not include",
    ]


def test_a_second_clone_onto_the_target_the_first_built_writes_the_same():
    """The second run reads a target that holds the tenants the first pass created and renamed."""
    inventory = {"qumulo_tenants": [CORP, ENG]}
    captured = [SOURCE_DEFAULT, SOURCE_ENG]
    built = [{**FORMED[0], **CORP}, {**ENG, "smb_shares": [CODE], "nfs_exports": [CODE_EXPORT]}]

    first, second = cloned(inventory, captured), cloned(inventory, captured, cluster=built)

    assert first["refusals"] == []
    assert second == first


def test_adoption_takes_the_captured_tenants_as_the_cluster_s_when_no_cluster_tenants_are_given():
    # A tenant the inventory does not declare stays as the cluster has it, and its shares go flat.
    result = host_vars_duplicates(FLAT, {"qumulo_tenants": []}, captured_tenants=[SOURCE_DEFAULT, SOURCE_ENG])

    assert result["refusals"] == []
    assert result["variables"]["qumulo_smb_shares"] == DEFAULT_FLAT[0] + ENG_FLAT[0]


def test_adoption_takes_an_inventory_rename_of_a_cluster_tenant_before_an_entry_under_its_old_name():
    # As rename_plan does: the cluster's Default becomes Corp, and the entry named Default is a tenant the run creates.
    result = host_vars_duplicates(FLAT, {"qumulo_tenants": [CORP, {"name": "Default"}]}, captured_tenants=[{**SOURCE_DEFAULT, "nfs_exports": []}])

    assert result["variables"]["qumulo_smb_shares"] == [{**FILES, "tenants": ["Corp"]}, {**PROJECTS, "tenants": ["Corp"]}]


# PR 580's second review: the baseline reads a shared entry's tenants list, the tenants the inventory removes included.
def test_adoption_keeps_a_removed_tenant_in_a_shared_entry_s_tenants_list_so_the_baseline_removes_its_copy(run_module):
    pub, only = {"share_name": "Pub", "fs_path": "/pub"}, {"share_name": "Only", "fs_path": "/only"}
    written = {"qumulo_smb_shares": [{**pub, "tenants": ["Default", "eng"]}, {**only, "tenants": ["eng"]}], "qumulo_nfs_exports": []}
    inventory = [{"name": "Default"}, {"name": "eng", "state": "absent"}]
    captured = [{"name": "Default", "networks": []}, {"name": "eng", "networks": []}]

    result = host_vars_duplicates(written, {"qumulo_tenants": inventory}, captured_tenants=captured)
    cluster = reads(HELD_DEFAULT, tenant(2, "eng"), shares=[held_share("Pub", 1), held_share("Pub", 2), held_share("Only", 2)])

    assert refusals(plan(run_module, tenants=inventory, cluster=cluster, smb_shares=result["variables"]["qumulo_smb_shares"])) == []
    assert result["variables"]["qumulo_smb_shares"] == written["qumulo_smb_shares"]


@pytest.mark.parametrize("cluster", [None, [{"name": "Default"}]], ids=["adoption", "clone"])
def test_an_absent_entry_with_previous_name_renames_nothing(cluster):
    """The baseline's rename_plan reads previous_name of present entries only, so the cluster's Default stays Default."""
    inventory = {"qumulo_tenants": [{"name": "Default"}, {"name": "legacy", "previous_name": "Default", "state": "absent"}]}
    captured = [{"name": "Default", "networks": [], "smb_shares": [FILES]}]

    result = host_vars_duplicates(FLAT, inventory, captured_tenants=captured, cluster_tenants=cluster)

    assert result["variables"]["qumulo_smb_shares"] == [{**FILES, "tenants": ["Default"]}]
    assert "tenant legacy" not in [entry["what"] for entry in result["left_out"]]


# Issue #598: a captured tenants: all claims every captured tenant, those the inventory removes included, so the list it
# is rewritten as must name them too, or nothing claims a removed tenant's copy and the baseline refuses to delete it.
PUB = {"share_name": "Pub", "fs_path": "/pub"}
HELD_ENG = [{"name": "Default", "networks": []}, {"name": "eng", "networks": []}]
# A tenant the run creates that takes tenant 1's network, which carries the play's connection, once tenant 1 is gone.
OPS_SERVING = {"name": "ops", "rest_api_enabled": True, "web_ui_enabled": True, "networks": [net(1, "Default", ["192.0.2.11-14"], ["192.0.2.21-24"])]}


@pytest.mark.parametrize(
    ("inventory", "listed"),
    [
        pytest.param([{"name": "Default"}, {"name": "eng", "state": "absent"}, {"name": "ops"}], ["Default", "eng"], id="one-removed-one-created"),
        pytest.param([{"name": "Default", "state": "absent"}, {"name": "eng", "state": "absent"}, {"name": "ops"}], ["Default", "eng"], id="all-removed"),
    ],
)
@pytest.mark.parametrize("cluster", [None, [{"name": "Default"}, {"name": "eng"}]], ids=["adoption", "clone-onto-a-target-holding-eng"])
def test_a_captured_tenants_all_entry_is_written_with_the_tenants_the_inventory_removes(inventory, listed, cluster):
    written = {"qumulo_smb_shares": [{**PUB, "tenants": "all"}], "qumulo_nfs_exports": []}

    result = host_vars_duplicates(written, {"qumulo_tenants": inventory}, captured_tenants=HELD_ENG, cluster_tenants=cluster)

    assert result["refusals"] == []
    assert result["variables"]["qumulo_smb_shares"] == [{**PUB, "tenants": listed}]


@pytest.mark.parametrize(
    "inventory",
    [
        pytest.param([{"name": "Default"}, {"name": "eng", "state": "absent"}, {"name": "ops"}], id="one-removed-one-created"),
        pytest.param([{"name": "Default", "state": "absent"}, {"name": "eng", "state": "absent"}, OPS_SERVING], id="all-removed"),
    ],
)
def test_adoption_s_baseline_deletes_a_tenant_whose_copy_a_captured_tenants_all_entry_holds(run_module, inventory):
    written = {"qumulo_smb_shares": [{**PUB, "tenants": "all"}], "qumulo_nfs_exports": []}
    cluster = reads(HELD_DEFAULT, tenant(2, "eng"), shares=[held_share("Pub", 1), held_share("Pub", 2)])

    result = host_vars_duplicates(written, {"qumulo_tenants": inventory}, captured_tenants=HELD_ENG)

    assert refusals(plan(run_module, tenants=inventory, cluster=cluster, smb_shares=result["variables"]["qumulo_smb_shares"])) == []


def test_adoption_refuses_a_shared_entry_s_tenant_the_captured_tenants_do_not_include_naming_the_tenant_first():
    written = {"qumulo_smb_shares": [], "qumulo_nfs_exports": [{**CODE_EXPORT, "tenants": ["Default", "eng"]}]}

    result = host_vars_duplicates(written, {"qumulo_tenants": [{"name": "Default"}]}, captured_tenants=[{"name": "Default", "networks": []}])

    assert result["refusals"] == [
        "tenant eng, which the NFS export /code names in the capture's qumulo_nfs_exports[0] and the capture's tenants do not include"
    ]


# PR 612's review, F1: a captured tenants: all kept as all, since the inventory adds no tenant, is written as a list once
# the inventory declares one tenant's copy itself, and that list must keep the tenants the inventory removes too.
PUB_EXPORT = plan_export("/pub")


@pytest.mark.parametrize("cluster", [None, [{"name": "Default"}, {"name": "eng"}]], ids=["adoption", "clone-onto-a-target-holding-eng"])
@pytest.mark.parametrize(
    ("variable", "field", "item", "held"),
    [
        pytest.param("qumulo_smb_shares", "smb_shares", PUB, {"shares": [held_share("Pub", 1), held_share("Pub", 2)]}, id="smb"),
        pytest.param("qumulo_nfs_exports", "nfs_exports", PUB_EXPORT, {"exports": [held_export("/pub", 1), held_export("/pub", 2)]}, id="nfs"),
    ],
)
def test_a_captured_tenants_all_entry_keeps_the_removed_tenant_once_the_inventory_declares_another_s_copy(run_module, cluster, variable, field, item, held):
    inventory = [{"name": "Default", field: [item]}, {"name": "eng", "state": "absent"}]
    written = {**FLAT, variable: [{**item, "tenants": "all"}]}

    result = host_vars_duplicates(
        written, {"qumulo_tenants": inventory}, cluster_holds_entries=cluster is None, captured_tenants=HELD_ENG, cluster_tenants=cluster
    )
    flat = {"smb_shares": result["variables"]["qumulo_smb_shares"], "nfs_exports": result["variables"]["qumulo_nfs_exports"]}

    assert result["refusals"] == []
    assert result["variables"][variable] == [{**item, "tenants": ["eng"]}]
    assert refusals(plan(run_module, tenants=inventory, cluster=reads(HELD_DEFAULT, tenant(2, "eng"), **held), **flat)) == []


# PR 612's review, F4 (main's ruling): a new edge never holds a tenant the inventory removes, so the clone lists one only
# when the target holds it; otherwise the file is as before #598, and holds nothing that needs the inventory's absent entry.
def test_a_clone_onto_a_target_without_the_removed_tenant_writes_the_kept_tenants_alone(run_module):
    inventory = [{"name": "Default"}, {"name": "eng", "state": "absent"}, {"name": "ops"}]
    written = {"qumulo_smb_shares": [{**PUB, "tenants": "all"}], "qumulo_nfs_exports": []}

    result = cloned({"qumulo_tenants": inventory}, HELD_ENG, variables=written, cluster=[{"name": "Default"}])
    smb = result["variables"]["qumulo_smb_shares"]

    assert result["refusals"] == []
    assert smb == [{**PUB, "tenants": ["Default"]}]
    assert {
        "what": "the tenants of the SMB share Pub",
        "why": "beside the inventory's qumulo_tenants, tenants: all would mean the tenants the inventory declares, so it is written as the "
        "cluster's tenants, Default",
    } in result["left_out"]
    for declared in (inventory, [entry for entry in inventory if entry["name"] != "eng"]):
        assert refusals(plan(run_module, tenants=declared, cluster=reads(), smb_shares=smb)) == []


def test_a_clone_onto_a_target_without_any_tenant_holding_it_leaves_the_entry_out_with_its_note():
    # Neither captured tenant is tenant 1, and the target holds neither, so the list would name no tenant the target has.
    written = {"qumulo_smb_shares": [{**PUB, "tenants": "all"}], "qumulo_nfs_exports": []}
    captured = [{"name": "A", "networks": []}, {"name": "eng", "networks": []}]
    inventory = [{"name": "A", "state": "absent"}, {"name": "eng", "state": "absent"}, {"name": "ops"}]

    result = cloned({"qumulo_tenants": inventory}, captured, variables=written, cluster=[{"name": "Default"}])

    assert result["variables"]["qumulo_smb_shares"] == []
    assert {
        "what": "the SMB share Pub",
        "why": "its tenants: all would mean the tenants the inventory declares, and every tenant that holds it is one the inventory removes",
    } in result["left_out"]


# Issue #625: a shared entry's explicit tenants list follows the rule a tenants: all follows, so the clone lists a tenant
# the inventory removes only when the target holds it.
SHARED_FLAT = {"qumulo_smb_shares": [{**PUB, "tenants": ["Default", "eng"]}], "qumulo_nfs_exports": [{**PUB_EXPORT, "tenants": ["Default", "eng"]}]}
REMOVES_ENG = [{"name": "Default"}, {"name": "eng", "state": "absent"}]


def test_a_clone_onto_a_target_without_the_removed_tenant_leaves_it_out_of_a_shared_entry_s_tenants_list(run_module):
    result = cloned({"qumulo_tenants": REMOVES_ENG}, HELD_ENG, variables=SHARED_FLAT, cluster=[{"name": "Default"}])
    flat = {"smb_shares": result["variables"]["qumulo_smb_shares"], "nfs_exports": result["variables"]["qumulo_nfs_exports"]}

    assert result["refusals"] == []
    assert flat == {"smb_shares": [{**PUB, "tenants": ["Default"]}], "nfs_exports": [{**PUB_EXPORT, "tenants": ["Default"]}]}
    # The file does not need the inventory's absent entry for eng.
    for declared in (REMOVES_ENG, REMOVES_ENG[:1]):
        assert refusals(plan(run_module, tenants=declared, cluster=reads(), **flat)) == []


def test_a_clone_onto_a_target_that_holds_the_removed_tenant_keeps_it_in_a_shared_entry_s_tenants_list():
    result = cloned({"qumulo_tenants": REMOVES_ENG}, HELD_ENG, variables=SHARED_FLAT, cluster=[{"name": "Default"}, {"name": "eng"}])

    assert result["refusals"] == []
    assert result["variables"] == SHARED_FLAT


def test_a_clone_leaves_out_an_entry_whose_tenants_list_names_only_removed_tenants_the_target_does_not_hold():
    written = {"qumulo_smb_shares": [{**PUB, "tenants": ["eng"]}], "qumulo_nfs_exports": []}

    result = cloned({"qumulo_tenants": REMOVES_ENG}, HELD_ENG, variables=written, cluster=[{"name": "Default"}])

    assert result["refusals"] == []
    assert result["variables"]["qumulo_smb_shares"] == []
    assert {
        "what": "the SMB share Pub",
        "why": "every tenant its tenants list names is one the inventory removes, which the target does not hold",
    } in result["left_out"]


def test_a_clone_refuses_an_unknown_tenant_beside_a_removed_one_the_target_does_not_hold_without_the_removed_tenants_note():
    written = {"qumulo_smb_shares": [{**PUB, "tenants": ["eng", "ghost"]}], "qumulo_nfs_exports": []}

    result = cloned({"qumulo_tenants": REMOVES_ENG}, HELD_ENG, variables=written, cluster=[{"name": "Default"}])

    assert result["refusals"] == ["tenant ghost, which the SMB share Pub names in the source's qumulo_smb_shares[0] and the source's tenants do not include"]
    assert "the SMB share Pub" not in [entry["what"] for entry in result["left_out"]]


@pytest.mark.parametrize(
    ("variables", "copies"),
    [
        pytest.param({**FLAT, "qumulo_smb_shares": [{**PUB, "tenants": ["Default", "eng"]}]}, "its copy of 1 SMB share", id="a-list"),
        pytest.param(
            {"qumulo_smb_shares": [{**PUB, "tenants": ["eng"]}, {**A, "tenants": "all"}], "qumulo_nfs_exports": [{**PUB_EXPORT, "tenants": "all"}]},
            "its copies of 2 SMB shares and 1 NFS export",
            id="a-list-and-tenants-all",
        ),
    ],
)
def test_the_clone_s_note_on_a_removed_tenant_the_target_lacks_counts_its_copies_of_the_flat_entries(variables, copies):
    captured = [SOURCE_DEFAULT, {**SOURCE_ENG, "smb_shares": [CODE, B]}]

    result = cloned({"qumulo_tenants": [{"name": "eng", "state": "absent"}]}, captured, variables=variables)

    assert result["refusals"] == []
    assert {entry["what"]: entry["why"] for entry in result["left_out"]}["tenant eng"] == (
        f"the inventory declares it state: absent, so the target does not get it, and its 2 SMB shares and 1 NFS export, and {copies} in the "
        "flat lists, are not written"
    )


def test_the_clone_s_note_on_a_removed_tenant_the_target_lacks_counts_only_the_flat_lists_the_file_holds():
    """The clone leaves a flat list the inventory defines out of the file before the filter reads it, and its own note
    names that list's entries. The inventory's own entries that name the tenant are not its copies on the source."""
    variables = {"qumulo_nfs_exports": [{**PUB_EXPORT, "tenants": ["Default", "eng"]}]}
    captured = [SOURCE_DEFAULT, {**SOURCE_ENG, "smb_shares": [CODE, B]}]
    inventory = {"qumulo_tenants": [{"name": "eng", "state": "absent"}], "qumulo_smb_shares": [{**A, "tenants": ["eng"]}, {**PUB, "tenants": "all"}]}

    result = cloned(inventory, captured, variables=variables)

    assert {entry["what"]: entry["why"] for entry in result["left_out"]}["tenant eng"] == (
        "the inventory declares it state: absent, so the target does not get it, and its 2 SMB shares and 1 NFS export, and its copy of 1 NFS "
        "export in the flat lists, are not written"
    )
