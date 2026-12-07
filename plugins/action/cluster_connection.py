# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
# meta/runtime.yml routes every module of the qumulo action group to this action plugin; no module has its name.
from __future__ import annotations

from ansible_collections.qumulo.cluster.plugins.plugin_utils.connection import QumuloAction

ActionModule = QumuloAction
