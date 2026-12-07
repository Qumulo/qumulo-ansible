# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.spoke_root: the spoke root a path is, or lies under, which cluster_baseline's spoke-root checks share."""

from __future__ import annotations

import pytest
from ansible.errors import AnsibleFilterError
from ansible_collections.qumulo.cluster.plugins.filter.spoke_root import spoke_root

ROOTS = ["/edge/data/", "/edge/archive"]


@pytest.mark.parametrize(
    ("path", "root"),
    [
        pytest.param("/edge/data", "/edge/data/", id="the root itself"),
        pytest.param("/edge/data/", "/edge/data/", id="the root with a trailing slash"),
        pytest.param("/edge/data/projects/a", "/edge/data/", id="under the root"),
        pytest.param("/edge//archive/x", "/edge/archive", id="a repeated slash"),
        pytest.param("/edge/database", None, id="a sibling sharing the root's name as a prefix"),
        pytest.param("/edge", None, id="the root's parent"),
        pytest.param("/local", None, id="elsewhere"),
    ],
)
def test_the_root_holding_a_path_or_none(path, root):
    assert spoke_root(path, ROOTS) == root


@pytest.mark.parametrize("roots", [[], None, ["/"]], ids=["no roots", "null", "a root that is only slashes"])
def test_no_root_holds_any_path(roots):
    assert spoke_root("/edge/data", roots) is None


@pytest.mark.parametrize(("path", "roots"), [(None, ROOTS), ("/edge/data", [{"spoke_root": "/edge/data"}])], ids=["no path", "a root entry, not its path"])
def test_anything_but_paths_fails_the_filter(path, roots):
    with pytest.raises(AnsibleFilterError):
        spoke_root(path, roots)
