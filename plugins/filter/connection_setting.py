# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.connection_setting, which plugins/filter/connection_setting.yml documents. The rule is the connection
plugin's own, in plugins/plugin_utils/connection.py, so the two cannot drift apart."""

from __future__ import annotations

from ansible.errors import AnsibleFilterError
from ansible_collections.qumulo.cluster.plugins.plugin_utils import connection
from jinja2 import pass_context


@pass_context
def connection_setting(context, value, option, password=None):
    """The setting option of the template's host's connection, from value, the host's variable for it; for uses_token,
    value is the host's qumulo_api_token and password its qumulo_api_password, and the answer is whether the module logs
    in with a token. context gives the host's name, its address, the play's hosts and the inventory's hosts, which the
    plugin counts."""
    if option != "uses_token" and option not in connection.SETTINGS:
        raise AnsibleFilterError(f"connection_setting does not give {option}: it gives {', '.join([*connection.SETTINGS, 'uses_token'])}")
    host = context.get("inventory_hostname")
    clusters = connection.Clusters(
        context.get("hostvars") or {},
        (context.get("groups") or {}).get("all", ()),
        play_hosts=context.get("ansible_play_hosts_all") or (),
        filled=None if connection.unset(context.get("qumulo_api_host")) else host,
        address=None if connection.unset(context.get("qumulo_api_host")) else context.get("qumulo_api_host"),
    )
    try:
        if option == "uses_token":
            return connection.uses_token(value, password, clusters=clusters, host=host)
        return connection.setting(option, value, clusters=clusters, host=host, token=context.get("qumulo_api_token"))
    except ValueError as e:
        raise AnsibleFilterError(f"connection_setting: {e}") from None


class FilterModule:
    def filters(self):
        return {"connection_setting": connection_setting}
