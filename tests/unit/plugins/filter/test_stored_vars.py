# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.stored_vars: a host's variables as the inventory gives them, without what the run gives over them.

The filter reaches ansible-core's private variable manager, so these tests build a real one, under whichever
ansible-core runs them, and pin that it fails, never answers empty, when that manager is not what it expects.
"""

from __future__ import annotations

import importlib.util
import sys
from types import SimpleNamespace

import pytest
from ansible.errors import AnsibleFilterError
from ansible.inventory.manager import InventoryManager
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar
from ansible.utils.collection_loader import AnsibleCollectionConfig
from ansible.vars.hostvars import HostVars
from ansible.vars.manager import VariableManager
from ansible_collections.qumulo.cluster.plugins.filter.stored_vars import stored_vars
from ansible_collections.qumulo.cluster.tests.unit.compat import trust_as_template

# What the message asks of an operator whose ansible-core the filter cannot read.
WAY_ON = (
    r"Run the playbook under an ansible-core that this release of qumulo\.cluster was tested with, or with a release of "
    r"qumulo\.cluster that supports ansible-core \S+\.$"
)
# The start of the message, which names the ansible-core version.
CANNOT_READ = r"^qumulo\.cluster\.stored_vars cannot read the inventory's variables under ansible-core \S+: "


@pytest.fixture
def run(tmp_path):
    """The hostvars of a run whose inventory gives edge01 a consent in host_vars and another in group_vars, and whose
    -e, set_fact, include_vars and fact cache each give one more."""
    (tmp_path / "group_vars").mkdir()
    (tmp_path / "host_vars").mkdir()
    (tmp_path / "hosts.yml").write_text("all:\n  hosts:\n    edge01:\n      inline: from the hosts file\n", encoding="utf-8")
    (tmp_path / "group_vars" / "all.yml").write_text("grouped: [kmip]\n", encoding="utf-8")
    (tmp_path / "host_vars" / "edge01.yml").write_text("stored: true\ntemplated: \"{{ 'x' ~ 'y' }}\"\n", encoding="utf-8")
    loader = DataLoader()
    inventory = InventoryManager(loader=loader, sources=[str(tmp_path / "hosts.yml")])
    manager = VariableManager(loader=loader, inventory=inventory)
    manager._extra_vars = {"stored": False, "given": True}
    host = inventory.get_host("edge01")
    manager.set_nonpersistent_facts(host, {"from_set_fact": True})
    manager.set_host_variable(host, "from_include_vars", True)
    manager.set_host_facts(host, {"from_fact_cache": True})
    return HostVars(inventory=inventory, variable_manager=manager, loader=loader)


def test_the_inventory_s_values_are_given_without_what_the_run_gives(run):
    stored = stored_vars(run, "edge01")

    assert {name: stored[name] for name in ("inline", "grouped", "stored", "templated")} == {
        "inline": "from the hosts file",
        "grouped": ["kmip"],
        "stored": True,
        "templated": "xy",
    }
    assert {"given", "from_set_fact", "from_include_vars", "from_fact_cache"} & set(stored) == set()


# The template names the filter by its FQCN, which only a collection finder resolves: ansible-test units installs one,
# and plain pytest does not.
@pytest.mark.skipif(AnsibleCollectionConfig.collection_finder is None, reason="needs ansible-test's collection loader to resolve qumulo.cluster.stored_vars")
def test_a_template_reads_the_inventory_s_value_through_the_filter_beside_the_run_s(run):
    """The start checks call the filter from a template, where hostvars reaches it through ansible-core's templating
    rather than as the HostVars object the tests above hand it, so this renders the start check's two reads under
    whichever ansible-core runs the units (#654)."""
    host = run._inventory.get_host("edge01")
    templar = Templar(loader=run._loader, variables=run._variable_manager.get_vars(host=host))
    expression = "{{ [(hostvars | qumulo.cluster.stored_vars(inventory_hostname)).stored, hostvars[inventory_hostname].stored] }}"

    assert templar.template(trust_as_template(expression)) == [True, False]


def test_hostvars_shows_the_e_value_over_the_inventory_s(run):
    """Why the filter exists: hostvars merges -e over the inventory."""
    assert run["edge01"]["stored"] is False


def test_a_host_the_inventory_lacks_fails_the_filter(run):
    with pytest.raises(AnsibleFilterError, match="the inventory has no host 'edge02'"):
        stored_vars(run, "edge02")


def test_anything_but_hostvars_fails_the_filter():
    with pytest.raises(AnsibleFilterError, match="stored_vars takes hostvars, not dict"):
        stored_vars({"edge01": {}}, "edge01")


@pytest.mark.parametrize("missing", ["_extra_vars", "_vars_cache", "_nonpersistent_fact_cache", "_fact_cache"])
def test_a_variable_manager_of_another_shape_fails_the_filter_naming_the_ansible_core_version(run, missing):
    """Under an ansible-core whose variable manager lacks what the filter empties, the start checks must refuse, not
    read no stored consent."""
    delattr(run._variable_manager, missing)

    with pytest.raises(AnsibleFilterError, match=rf"{CANNOT_READ}.*{missing}.*\. {WAY_ON}"):
        stored_vars(run, "edge01")


def test_hostvars_without_an_inventory_fails_the_filter():
    hostvars = HostVars(inventory=None, variable_manager=SimpleNamespace(), loader=None)

    with pytest.raises(AnsibleFilterError, match=r"^qumulo\.cluster\.stored_vars cannot read the inventory's variables under ansible-core \S+: AttributeError"):
        stored_vars(hostvars, "edge01")


def test_an_ansible_core_without_the_hostvars_classes_fails_the_filter_with_its_message(run, monkeypatch):
    """The filter imports ansible-core's private hostvars classes. Where they have moved, a run must meet the filter's
    own message when a start check calls it, not a plugin that fails to load."""
    monkeypatch.setitem(sys.modules, "ansible.vars.hostvars", None)
    spec = importlib.util.find_spec("ansible_collections.qumulo.cluster.plugins.filter.stored_vars")
    moved = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(moved)

    with pytest.raises(AnsibleFilterError, match=rf"{CANNOT_READ}\w*Error: .*hostvars.*\. {WAY_ON}"):
        moved.stored_vars(run, "edge01")
