# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The ansible-core test helpers the unit tests use, defined here for the releases that lack them."""

from __future__ import annotations

try:
    from ansible.module_utils.testing import patch_module_args
except ImportError:  # ansible-core 2.18 and earlier
    import contextlib
    import json
    from unittest import mock

    from ansible.module_utils import basic

    @contextlib.contextmanager
    def patch_module_args(args=None):
        """Expose args to the AnsibleModule a test builds, through the _ANSIBLE_ARGS those releases read them from."""
        payload = json.dumps({"ANSIBLE_MODULE_ARGS": args or {}}).encode()
        with mock.patch.object(basic, "_ANSIBLE_ARGS", payload):
            yield


try:
    from ansible.template import trust_as_template

    # Inventory and vars files are read with their strings trusted as templates, which a test asks for by name.
    TRUSTED_AS_TEMPLATE = {"trusted_as_template": True}
except ImportError:  # ansible-core 2.18 and earlier template every string that is not !unsafe

    def trust_as_template(value):
        return value

    TRUSTED_AS_TEMPLATE = {}


__all__ = ["TRUSTED_AS_TEMPLATE", "patch_module_args", "trust_as_template"]
