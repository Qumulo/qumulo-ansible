# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""qumulo.cluster.polled_past: the failed reads that the roles' waits poll past, and the ones that end them."""

from __future__ import annotations

import pytest
from ansible.errors import AnsibleFilterError
from ansible_collections.qumulo.cluster.plugins.test import polled_past as plugin
from ansible_collections.qumulo.cluster.plugins.test.polled_past import polled_past


@pytest.mark.parametrize(
    "result",
    [
        pytest.param({"failed": True, "cluster_unanswered": True}, id="no answer"),
        pytest.param({"failed": True, "cluster_not_ready": True}, id="not ready"),
        pytest.param({"failed": True, "cluster_not_ready": True, "status": 503}, id="not ready with a 503"),
        pytest.param({"failed": True, "status": 500}, id="a 500"),
        pytest.param({"failed": True, "status": 504}, id="a 504"),
        pytest.param({"failed": True, "status": "503"}, id="a 503 as a string"),
    ],
)
def test_no_answer_a_cluster_not_ready_and_a_5xx_are_polled_past(result):
    assert polled_past(result) is True


@pytest.mark.parametrize(
    "result",
    [
        pytest.param({"cluster": {}}, id="a read that succeeded"),
        pytest.param({"failed": True, "status": 401, "error_class": "api_unauthorized_error"}, id="a 401"),
        pytest.param({"failed": True, "status": 407, "error_class": "unknown"}, id="an identity read a proxy answered 407"),
        pytest.param({"failed": True, "status": 404, "error_class": "fs_no_such_entry_error"}, id="Core's own 404"),
        pytest.param({"failed": True, "status": 499}, id="a 499"),
        pytest.param({"failed": True, "msg": "TLS certificate verification failed"}, id="no status and no key"),
        pytest.param({"failed": True, "live_cluster_uuid": "a", "expected_cluster_uuid": "b"}, id="the identity guard's mismatch"),
        pytest.param({"failed": True, "status": None}, id="a null status"),
        pytest.param({"failed": True, "status": "Service Unavailable"}, id="a status that is not a number"),
        pytest.param({"failed": True, "cluster_unanswered": False, "cluster_not_ready": False}, id="both keys false"),
        pytest.param({"skipped": True}, id="skipped"),
    ],
)
def test_any_other_result_is_not_polled_past(result):
    assert polled_past(result) is False


@pytest.mark.parametrize("result", [None, "failed", [{"cluster_unanswered": True}]], ids=["null", "a string", "a list of results"])
def test_anything_but_a_result_fails_the_test(result):
    with pytest.raises(AnsibleFilterError):
        polled_past(result)


def test_the_plugin_offers_the_test_by_its_name():
    assert plugin.TestModule().tests() == {"polled_past": polled_past}
