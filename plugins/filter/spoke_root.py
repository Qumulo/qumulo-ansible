# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.spoke_root, which plugins/filter/spoke_root.yml documents."""

from __future__ import annotations

import re

from ansible.errors import AnsibleFilterError


def _plain(path):
    """path with repeated slashes folded and trailing ones dropped, as the cluster names a directory."""
    return re.sub("/+", "/", path).rstrip("/")


def spoke_root(path, roots):
    """The first of roots that path is or lies under, as roots gives it; None when there is none."""
    if not isinstance(path, str):
        raise AnsibleFilterError(f"spoke_root takes a path, not {path!r}")
    plain = _plain(path)
    for root in roots or ():
        if not isinstance(root, str):
            raise AnsibleFilterError(f"spoke_root takes the spoke roots as paths, not {root!r}")
        under = _plain(root)
        if under and (plain == under or plain.startswith(under + "/")):
            return root
    return None


class FilterModule:
    def filters(self):
        return {"spoke_root": spoke_root}
