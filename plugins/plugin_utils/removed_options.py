# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""The options this collection removed, which the action plugin refuses by name before the module runs.

Ansible refuses an option a module's argument spec lacks with a list of every option the module takes. A task written
for an earlier release gets this message instead, naming the option that replaces the removed one.
"""

from __future__ import annotations

from ansible_collections.qumulo.cluster.plugins.module_utils.continuity import listed

COLLECTION = "qumulo.cluster"
REMOVED = f"removed in release 0.3.0 of {COLLECTION}"


def refusal(module, args):
    """The message that refuses a task of module, a module's full name, for a removed option in args, its options;
    None when args give none. An option the module would refuse for another reason, such as a frontend_networks that is
    not a list, is left to the module."""
    if module in (f"{COLLECTION}.smb_share", f"{COLLECTION}.nfs_export") and "tenant_id" in args:
        return f"tenant_id was {REMOVED}; name the tenant with tenant, or with tenants for several"
    if module == f"{COLLECTION}.network_config" and isinstance(args.get("frontend_networks"), list):
        places = [f"frontend_networks[{index}]" for index, item in enumerate(args["frontend_networks"]) if isinstance(item, dict) and "tenant_id" in item]
        if places:
            verb = "sets" if len(places) == 1 else "set"
            return (
                f"{listed(places)} {verb} tenant_id, which was {REMOVED}; name a network's tenant with tenant, or leave tenant out to keep the "
                "tenant the cluster reports"
            )
    return None
