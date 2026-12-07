# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.stored_vars, which plugins/filter/stored_vars.yml documents."""

from __future__ import annotations

import copy
import inspect

from ansible.errors import AnsibleFilterError
from ansible.release import __version__ as ANSIBLE_CORE_VERSION

# ansible-core does not publish these classes either. Where a release moves them, the filter still loads, and fails
# with its own message when a template calls it.
try:
    from ansible.vars.hostvars import HostVars, HostVarsVars
except ImportError as error:
    HOSTVARS_IMPORT_ERROR = error
else:
    HOSTVARS_IMPORT_ERROR = None


class _NoFacts(dict):
    """A fact cache that holds no host, as VariableManager.get_vars reads one: get raises KeyError."""

    def get(self, key, default=None):
        raise KeyError(key)


# What the run gives over the inventory, which the copy of the variable manager is emptied of: -e, include_vars,
# set_fact and register, and the fact cache, which holds what gather_facts and a cacheable set_fact gave.
RUN_SOURCES = {"_extra_vars": dict, "_vars_cache": dict, "_nonpersistent_fact_cache": dict, "_fact_cache": _NoFacts}


def _inventory_vars(hostvars, host):
    """host's variables as the inventory alone gives them: its sources, group_vars and host_vars.

    hostvars[host] and the vars lookup both merge -e over the inventory, and Ansible gives a template or a plugin no
    public view without it. So this reads hostvars' private _inventory, _variable_manager and _loader, and asks a copy
    of that variable manager for the host's variables with the private attributes RUN_SOURCES names emptied."""
    found = hostvars._inventory.get_host(host)
    if found is None:
        raise AnsibleFilterError(f"stored_vars: the inventory has no host {host!r}")
    manager = copy.copy(hostvars._variable_manager)
    # ansible-core before 2.19 copies a variable manager through the state it pickles for a worker, which leaves out its
    # loader.
    if getattr(manager, "_loader", None) is None:
        manager._loader = hostvars._loader
    for name, empty in RUN_SOURCES.items():
        if not hasattr(manager, name):
            raise AttributeError(f"the variable manager has no {name}")
        setattr(manager, name, empty())
    variables = manager.get_vars(host=found, include_hostvars=False)
    # ansible-core before 2.19 gives HostVarsVars no host.
    if "host" not in inspect.signature(HostVarsVars).parameters:
        return HostVarsVars(variables, loader=hostvars._loader)
    return HostVarsVars(variables, loader=hostvars._loader, host=host)


def _unreadable(error):
    """The filter's failure where this ansible-core is not what it reads. A check that took that for no stored value
    would let an inventory consent through, so the filter fails instead. The message names the error, so it is raised
    from None: ansible-core would add a cause's text after the way on."""
    return AnsibleFilterError(
        f"qumulo.cluster.stored_vars cannot read the inventory's variables under ansible-core {ANSIBLE_CORE_VERSION}: "
        f"{type(error).__name__}: {error}. Run the playbook under an ansible-core that this release of qumulo.cluster was "
        f"tested with, or with a release of qumulo.cluster that supports ansible-core {ANSIBLE_CORE_VERSION}."
    )


def stored_vars(hostvars, host):
    """host's variables as the inventory gives them, without what the run gives over them, templated on access."""
    if HOSTVARS_IMPORT_ERROR is not None:
        raise _unreadable(HOSTVARS_IMPORT_ERROR) from None
    if not isinstance(hostvars, HostVars):
        raise AnsibleFilterError(f"stored_vars takes hostvars, not {type(hostvars).__name__}")
    try:
        return _inventory_vars(hostvars, host)
    except AnsibleFilterError:
        raise
    # Whatever the private attributes raise, this ansible-core is not what the filter reads.
    except Exception as error:  # noqa: BLE001
        raise _unreadable(error) from None


class FilterModule:
    def filters(self):
        return {"stored_vars": stored_vars}
