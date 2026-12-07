# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
"""The checks of test_error_answers.py against a stub cluster: what they fail on, and that a failure never prints the
answer's body. They need no cluster, so CI's tools job runs them."""

from __future__ import annotations

import subprocess
import sys
import textwrap
from pathlib import Path

import conftest  # tests/contract/conftest.py
import pytest
import test_error_answers as answers

HERE = Path(__file__).resolve().parent
CANARY = "canary-only-in-the-answer-body"


class StubCluster:
    def __init__(self, status, content_type, body):
        self.answer = answers.Answer(status, content_type, body)

    def get(self, probe, accept=answers.JSON):
        return self.answer


@pytest.mark.parametrize(
    "body",
    [b"", b'{"state": "ACTIVE"}', b'{"cluster_id": 1, "state": "ACTIVE"}', b"<html>node state</html>"],
    ids=["empty", "no cluster_id", "a cluster_id that is not a string", "not JSON"],
)
def test_the_node_state_check_fails_on_an_answer_node_state_refuses(body):
    # node_state() reads a JSON object with a string cluster_id; anything else fails it (#636 review F5).
    with pytest.raises(AssertionError, match=r"^GET /v1/node/state answered HTTP 200 "):
        answers.test_the_node_state_answers_json(StubCluster(200, "application/json", body))


def test_the_node_state_check_passes_an_unconfigured_node():
    answers.test_the_node_state_answers_json(StubCluster(200, "application/json", b'{"cluster_id": "", "state": "UNCONFIGURED"}'))


@pytest.mark.parametrize(
    ("body", "failure"),
    [(b"", "with no error_class"), (b'{"description": "gone"}', "with no error_class"), (b"<html>gone</html>", "with a body that is not JSON")],
    ids=["empty", "JSON without a class", "not JSON"],
)
def test_a_404_check_fails_on_a_404_without_an_error_class(body, failure):
    with pytest.raises(AssertionError, match=failure):
        answers.test_a_404_is_json_with_an_error_class(StubCluster(404, "text/html", body), answers.NOT_FOUND[0])


# Each case fails one of the checks with an answer whose body holds the canary.
STUB_RUN = textwrap.dedent(
    f"""
    import test_error_answers as answers
    from test_error_answers_checks import StubCluster

    PAGE = b"<html>{CANARY}</html>"


    def test_a_404_answered_502():
        answers.test_a_404_is_json_with_an_error_class(StubCluster(502, "text/html", PAGE), answers.NOT_FOUND[0])


    def test_a_404_answered_with_a_page():
        answers.test_a_404_is_json_with_an_error_class(StubCluster(404, "text/html", PAGE), answers.NOT_FOUND[0])


    def test_the_node_state_answered_502():
        answers.test_the_node_state_answers_json(StubCluster(502, "text/html", PAGE))


    def test_the_node_state_answered_with_a_page():
        answers.test_the_node_state_answers_json(StubCluster(200, "text/html", PAGE))


    def test_the_metrics_answered_502():
        answers.test_the_metrics_route_answers_its_text(StubCluster(502, "text/html", PAGE))
    """
)


def test_a_failing_check_never_prints_the_answer_body(tmp_path):
    # Each check's assertions, explained by pytest's rewriting, and the frames' locals (-l) (#636 review F1).
    stub_run = tmp_path / "test_stub_run.py"
    stub_run.write_text(STUB_RUN, encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-m", "pytest", str(stub_run), "-p", "no:cacheprovider", "-rA", "--tb=long", "-l", "-vv", "--rootdir", str(tmp_path)],
        cwd=tmp_path,
        env={"PYTHONPATH": f"{HERE}:{conftest.COLLECTION.parents[2]}", "PATH": "/usr/bin:/bin"},
        capture_output=True,
        text=True,
        check=False,
    )
    output = result.stdout + result.stderr

    assert "5 failed" in output, output
    assert CANARY not in output
