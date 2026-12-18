# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""The action plugin of the qumulo action group: a task that names cluster gets that inventory host's connection, a task
that names none and gives no api_host or credential gets the play host's, and a task that gives api_host, or whose play
host has no connection variables, runs with its options unchanged; an empty api_host, a credential without an address
beside a play host's connection, and a task of one of this collection's roles on a play host without an address are
refused.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import textwrap
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from ansible.inventory.manager import InventoryManager
from ansible.module_utils.common.parameters import PASS_VARS
from ansible.parsing.ajson import AnsibleJSONEncoder
from ansible.parsing.dataloader import DataLoader
from ansible.parsing.vault import VaultLib, VaultSecret
from ansible.plugins.action import ActionBase
from ansible.plugins.action.normal import ActionModule as CoreAction
from ansible.template import Templar
from ansible.utils.display import Display
from ansible.vars.hostvars import HostVars
from ansible.vars.manager import VariableManager
from ansible_collections.qumulo.cluster.plugins.plugin_utils import connection as plugin
from ansible_collections.qumulo.cluster.plugins.plugin_utils.connection import HostVariables, QumuloAction, Refused, connection
from ansible_collections.qumulo.cluster.tests.unit.compat import trust_as_template

try:
    from ansible.parsing.vault import VaultSecretsContext
except ImportError:  # before ansible-core 2.19 the loader's secrets decrypt
    VaultSecretsContext = None


def trusted(variables):
    """variables as YAML would give them: from 2.19 a string written in Python is rendered only once trusted."""
    return {name: trust_as_template(value) if isinstance(value, str) else value for name, value in variables.items()}


ALPHA_PASSWORD = "alpha-password-6f1d0c"
BRAVO_TOKEN = "bravo-token-91c2e7"
HEADER_PASSWORD = "header-password-3b7e55"
FOXTROT_PASSWORD = "foxtrot-password-d42a19"
# Passwords that do not render as templates: a block tag, a comment and a filter that does not exist.
KILO_PASSWORD = "kilo{%pw7c41"
LIMA_PASSWORD = "lima{#pw8d52"
MIKE_PASSWORD = "{{ 'mike-pw9e63' | nosuchfilter }}"
# A password whose braces read as a variable that is not defined, Q7mzpw, which no message may quote.
NOVEMBER_PASSWORD = "Xy{{Q7mzpw}}"
# Passwords whose filter raises a plain Python exception that quotes the value: a ValueError and a JSONDecodeError.
QUEBEC_PASSWORD = "{{ 'quebec-pw5a82' | to_datetime }}"
SIERRA_PASSWORD = "{{ 'sierra-pw6b93' | from_json }}"
# A password that is a block defined twice: a compile-time fault jinja2 reports as an assertion, not a missing filter.
UNIFORM_PASSWORD = "uniform-pw8db5{% block a %}{% endblock %}{% block a %}{% endblock %}"
# A vaulted password whose vault secret is not loaded.
TANGO_PASSWORD = "tango-pw7ca4"
INDIA_PASSWORD = "india-password-0a1b2c"
INDIA_TOKEN = "india-token-3d4e5f"
SECRETS = (
    ALPHA_PASSWORD,
    BRAVO_TOKEN,
    HEADER_PASSWORD,
    FOXTROT_PASSWORD,
    KILO_PASSWORD,
    LIMA_PASSWORD,
    "mike-pw9e63",
    "Q7mzpw",
    "quebec-pw5a82",
    "sierra-pw6b93",
    "uniform-pw8db5",
    TANGO_PASSWORD,
    INDIA_PASSWORD,
    INDIA_TOKEN,
)
ALPHA_UUID = "7d0e3f6a-1b2c-4d5e-8f90-a1b2c3d4e5f6"
BRAVO_UUID = "2c9b8a7f-6e5d-4c3b-a291-0f1e2d3c4b5a"

ALPHA = {
    "qumulo_api_host": "alpha.example.test",
    "qumulo_api_port": 8443,
    "qumulo_api_username": "svc-alpha",
    "qumulo_api_password": ALPHA_PASSWORD,
    "qumulo_validate_certs": False,
    "qumulo_ca_path": "/etc/qumulo/alpha-ca.pem",
    "qumulo_cluster_uuid": ALPHA_UUID,
}
ALPHA_CONNECTION = {
    "api_host": "alpha.example.test",
    "api_port": 8443,
    "api_username": "svc-alpha",
    "api_password": ALPHA_PASSWORD,
    "api_token": "",
    "validate_certs": False,
    "ca_path": "/etc/qumulo/alpha-ca.pem",
    "expected_cluster_uuid": ALPHA_UUID,
}
BRAVO = {"qumulo_api_host": "bravo.example.test", "qumulo_api_token": BRAVO_TOKEN, "qumulo_cluster_uuid": BRAVO_UUID}
# bravo gives a token, so the plugin passes an empty password, which keeps QUMULO_API_PASSWORD out; it leaves out the
# port, user and certificate setting bravo does not give, for the module to read from QUMULO_* or take its default.
BRAVO_CONNECTION = {"api_host": "bravo.example.test", "api_token": BRAVO_TOKEN, "api_password": "", "expected_cluster_uuid": BRAVO_UUID}
PEERS = {
    "bravo": BRAVO,
    "charlie": {"qumulo_api_host": "charlie.{{ charlie_domain_never_defined }}", "qumulo_api_password": ALPHA_PASSWORD},
    "echo": {"qumulo_api_port": 8443, "qumulo_api_password": ALPHA_PASSWORD},
    "foxtrot": {"qumulo_api_host": "foxtrot.example.test", "qumulo_api_password": FOXTROT_PASSWORD + "{{ suffix_never_defined }}"},
    "golf": {
        "bravo_port_base": 9000,
        "qumulo_api_host": "golf.example.test",
        "qumulo_api_port": "{{ bravo_port_base + 1 }}",
        "qumulo_api_username": "svc-{{ inventory_hostname }}",
    },
    "kilo": {"qumulo_api_host": "kilo.example.test", "qumulo_api_password": KILO_PASSWORD},
    "lima": {"qumulo_api_host": "lima.example.test", "qumulo_api_password": LIMA_PASSWORD},
    "mike": {"qumulo_api_host": "mike.example.test", "qumulo_api_password": MIKE_PASSWORD},
    "november": {"qumulo_api_host": "november.example.test", "qumulo_api_password": NOVEMBER_PASSWORD},
    "quebec": {"qumulo_api_host": "quebec.example.test", "qumulo_api_password": QUEBEC_PASSWORD},
    "sierra": {"qumulo_api_host": "sierra.example.test", "qumulo_api_password": SIERRA_PASSWORD},
    "uniform": {"qumulo_api_host": "uniform.example.test", "qumulo_api_password": UNIFORM_PASSWORD},
}
# A play header of eight lines left over a task that names a cluster, as module_defaults merges it into the task.
HEADER = {
    "api_host": "alpha.example.test",
    "api_port": 8443,
    "api_username": "admin",
    "api_password": HEADER_PASSWORD,
    "api_token": "",
    "validate_certs": True,
    "ca_path": "/etc/qumulo/alpha-ca.pem",
    "expected_cluster_uuid": ALPHA_UUID,
}


# A play host that logs in with a token.
TOKEN_HOST = {**ALPHA, "qumulo_api_password": None, "qumulo_api_token": BRAVO_TOKEN}


def inventory_host(name, variables):
    """name's variables, rendered as the plugin renders them: in the host's own variables, failing on an undefined one."""
    variables = trusted({"inventory_hostname": name, **variables})
    templar = Templar(loader=DataLoader(), variables=variables)
    return HostVariables(name, variables, lambda value: templar.template(value, fail_on_undefined=True))


class Inventory:
    """The plugin's count of the inventory's clusters, the hosts with an address, as a fixed number; asked counts the
    questions put to it."""

    def __init__(self, clusters):
        self.clusters = clusters
        self.asked = 0

    def more_than_one(self, filled=None, address=None):
        self.asked += 1
        return self.clusters > 1

    def count(self, filled=None, address=None):
        self.asked += 1
        return self.clusters


def resolve(args, play_host=None, peers=None, role=None, clusters=1, environ=None):
    """connection() for a task on alpha, whose variables are play_host, ALPHA unless given, with peers, PEERS unless given,
    and that belongs to role, the full name of one of this collection's roles, or to none of them, in an inventory of
    clusters clusters, a number or an Inventory, with the QUMULO_* variables environ gives, none unless given."""
    play_host = ALPHA if play_host is None else play_host
    peers = PEERS if peers is None else peers
    belongs = {} if role is None else {"role": role}
    inventory = Inventory(clusters) if isinstance(clusters, int) else clusters
    return connection(
        args,
        inventory_host("alpha", play_host),
        lambda name: inventory_host(name, peers[name]) if name in peers else None,
        clusters=inventory,
        environ=environ or {},
        **belongs,
    )


# The refusals of a variable that does not render, by cause; none quotes anything of the error or the value.
UNRENDERED = "is not a template ansible-core can render; write a literal value that holds {{, {% or {# as !unsafe"
NO_SUCH_FILTER = "uses a filter or test that ansible-core does not have"
UNDECRYPTED = "could not be rendered: a vaulted value in it could not be decrypted"


def refusal(args, **kw):
    with pytest.raises(Refused) as refused:
        resolve(args, **kw)
    message = str(refused.value)
    assert not [secret for secret in SECRETS if secret in message], message
    return message


# A task that names no cluster.


@pytest.mark.parametrize(
    ("args", "play_host"),
    [
        ({"api_host": "other.example.test", "api_password": HEADER_PASSWORD, "api_token": ""}, ALPHA),
        ({"api_host": "other.example.test", "api_port": None, "gather_subset": ["version"]}, ALPHA),
        ({"gather_subset": ["version"]}, {"site_domain": "example.test"}),
        ({"api_password": "", "api_port": None}, {}),
    ],
    ids=["gives api_host", "gives api_host beside a null option", "play host without connection variables", "nothing to fill from"],
)
def test_a_task_that_gives_api_host_or_whose_play_host_has_no_connection_variables_keeps_its_options(args, play_host):
    """None runs the module with the task's options exactly as given: a header's api_token: "" still keeps QUMULO_API_TOKEN out."""
    assert resolve(args, play_host=play_host) is None


@pytest.mark.parametrize(
    ("args", "options"),
    [
        ({}, {}),
        ({"gather_subset": ["version"]}, {"gather_subset": ["version"]}),
        ({"api_password": "", "api_token": None, "api_username": ""}, {}),
    ],
    ids=["no options", "module options", "null and empty credentials"],
)
def test_a_task_that_names_no_cluster_and_gives_no_api_host_gets_the_play_host_s_connection(args, options):
    assert resolve(args) == {**ALPHA_CONNECTION, **options}


def test_how_to_reach_the_play_host_and_its_guard_given_by_the_task_win_over_the_play_host_s_and_null_ones_count_as_not_given():
    """A port, certificate settings and a UUID the task gives change how the play host's own address is reached and
    checked, and carry no credential to it."""
    args = {"api_port": 8444, "validate_certs": True, "ca_path": "/etc/qumulo/other-ca.pem", "expected_cluster_uuid": BRAVO_UUID, "request_timeout": 5}

    assert resolve({**args, "api_token": "", "api_username": None}) == {**ALPHA_CONNECTION, **args}


@pytest.mark.parametrize("play_host", [ALPHA, TOKEN_HOST], ids=["password", "token"])
@pytest.mark.parametrize(
    ("args", "named"),
    [
        ({"api_password": HEADER_PASSWORD}, "api_password"),
        ({"api_token": HEADER_PASSWORD, "api_password": ""}, "api_token"),
        ({"api_username": "svc-other", "gather_subset": ["version"]}, "api_username"),
        ({"api_username": "svc-other", "api_password": HEADER_PASSWORD, "expected_cluster_uuid": ""}, "api_password, api_username"),
    ],
    ids=["a password", "a token", "a user", "a user and a password"],
)
def test_a_credential_without_an_address_is_refused_where_the_play_host_would_give_the_address(play_host, args, named):
    """It could be another cluster's, which the play host's address would receive; a task that logs in to the play host
    otherwise gives its whole connection, api_host among it."""
    assert refusal(args, play_host=play_host) == (f"the task gives {named} without api_host; give api_host with them and the rest of the connection")


# A task of one of this collection's roles.

ROLE = "qumulo.cluster.cluster_baseline"
NO_ADDRESS_FOR_A_ROLE = (
    "alpha has no qumulo_api_host: set it to the address of the cluster's REST API; the qumulo.cluster.cluster_baseline"
    " role never connects to the cluster that the QUMULO_* environment variables name"
)


@pytest.mark.parametrize("play_host", [{}, {"site_domain": "example.test"}], ids=["no variables", "other variables only"])
@pytest.mark.parametrize(
    "args",
    [{}, {"gather_subset": ["version"]}, {"api_port": 8444, "request_timeout": 5}, {"api_password": HEADER_PASSWORD, "api_token": ""}],
    ids=["no options", "module options", "a port and a timeout", "a header's password without an address"],
)
def test_a_task_of_one_of_our_roles_on_a_play_host_without_connection_variables_is_refused(play_host, args):
    """A task elsewhere would run with the cluster the QUMULO_* environment variables name, which a run that skipped a
    playbook's own check of the address, with --start-at-task or --skip-tags always, would reach."""
    assert refusal(args, play_host=play_host, role=ROLE) == NO_ADDRESS_FOR_A_ROLE


@pytest.mark.parametrize(
    ("args", "play_host"),
    [
        ({"api_host": "other.example.test", "api_password": HEADER_PASSWORD, "api_token": ""}, {}),
        ({"api_host": "other.example.test", "api_password": HEADER_PASSWORD, "api_token": ""}, ALPHA),
        ({"cluster": "bravo", "gather_subset": ["version"]}, {}),
        ({"gather_subset": ["version"]}, ALPHA),
        ({"api_host": ""}, {}),
        ({}, {"qumulo_api_host": None}),
        ({}, {**ALPHA, "qumulo_api_host": ""}),
    ],
    ids=[
        "gives api_host on a play host without variables",
        "gives api_host on a play host with them",
        "names another cluster from a play host without variables",
        "names no cluster on a play host with an address",
        "gives an empty api_host",
        "a null qumulo_api_host alone",
        "an empty qumulo_api_host",
    ],
)
def test_a_task_of_one_of_our_roles_that_gives_or_names_an_address_is_treated_as_any_other_task(args, play_host):
    """A play that wraps a role in a module_defaults header of its own still connects where its header says, a role's
    task for another cluster still connects to that cluster, and a play host whose qumulo_api_host is null or "" is
    refused in the same words as for any task."""
    try:
        expected = resolve(args, play_host=play_host)
    except Refused as refused:
        assert refusal(args, play_host=play_host, role=ROLE) == str(refused)
    else:
        assert resolve(args, play_host=play_host, role=ROLE) == expected


# Another cluster's connection, as a header spells it out, whose address is missing.
PEER_CONNECTION = {**HEADER, "api_host": None, "api_password": FOXTROT_PASSWORD, "api_token": "", "expected_cluster_uuid": ""}


@pytest.mark.parametrize("play_host", [ALPHA, TOKEN_HOST, {}], ids=["password", "token", "no variables"])
@pytest.mark.parametrize(
    "args",
    [PEER_CONNECTION, {**PEER_CONNECTION, "api_host": ""}, {"api_host": None}, {"api_host": "", "gather_subset": ["version"]}],
    ids=["another cluster's connection with a null address", "with an empty address", "a null address alone", "an empty address alone"],
)
def test_an_empty_api_host_is_refused_and_never_takes_the_play_host_s_address(play_host, args):
    assert refusal(args, play_host=play_host) == "api_host is empty: give the cluster's address, or leave api_host out to connect to the play host"


@pytest.mark.parametrize("unset", [None, ""], ids=["null", "empty"])
def test_the_play_host_s_null_and_empty_variables_are_left_to_the_module(unset):
    """The module reads each one it is not given from its QUMULO_* variable, or takes its default."""
    play_host = {"qumulo_api_host": "alpha.example.test", **{name: unset for name in ALPHA if name != "qumulo_api_host"}}

    assert resolve({"gather_subset": ["version"]}, play_host=play_host) == {"api_host": "alpha.example.test", "gather_subset": ["version"]}


@pytest.mark.parametrize("variable", sorted(set(plugin.VARIABLES.values()) - {"qumulo_api_host", "qumulo_api_password"}))
@pytest.mark.parametrize("unset", ["missing", None, ""], ids=["missing", "null", "empty"])
def test_each_setting_the_play_host_leaves_unset_is_left_out_of_the_module_s_options(variable, unset):
    play_host = {name: value for name, value in ALPHA.items() if name != variable} | ({} if unset == "missing" else {variable: unset})
    option = next(option for option, name in plugin.VARIABLES.items() if name == variable)
    expected = {name: value for name, value in ALPHA_CONNECTION.items() if name != option}

    assert resolve({}, play_host=play_host) == ({**expected, "api_token": ""} if option == "api_token" else expected)


@pytest.mark.parametrize(
    ("credentials", "given"),
    [
        ({"qumulo_api_password": ALPHA_PASSWORD}, {"api_password": ALPHA_PASSWORD, "api_token": ""}),
        ({"qumulo_api_token": BRAVO_TOKEN}, {"api_password": "", "api_token": BRAVO_TOKEN}),
        ({"qumulo_api_password": None, "qumulo_api_token": ""}, {}),
        ({}, {}),
        ({"qumulo_api_password": ALPHA_PASSWORD, "qumulo_api_token": BRAVO_TOKEN}, {"api_password": ALPHA_PASSWORD, "api_token": BRAVO_TOKEN}),
    ],
    ids=["a password", "a token", "both unset", "neither", "both"],
)
def test_the_play_host_s_password_or_token_keeps_the_environment_s_other_one_out(credentials, given):
    """A host that gives one passes the other as "", which the module counts as unset and which keeps its QUMULO_*
    variable out. A host that gives neither leaves both to the QUMULO_* variables, and one that gives both keeps the
    module's refusal of two."""
    play_host = {"qumulo_api_host": "alpha.example.test", **credentials}

    assert resolve({}, play_host=play_host) == {"api_host": "alpha.example.test", **given}


@pytest.mark.parametrize(
    ("play_host", "message"),
    [
        (
            {**ALPHA, "qumulo_api_host": "alpha.{{ alpha_domain_never_defined }}"},
            "alpha's qumulo_api_host names a variable that is not defined for alpha",
        ),
        ({"qumulo_api_port": 8443, "qumulo_api_password": ALPHA_PASSWORD}, "alpha has no qumulo_api_host, so qumulo.cluster cannot connect to it"),
        ({**ALPHA, "qumulo_api_host": None}, "alpha has no qumulo_api_host, so qumulo.cluster cannot connect to it"),
        ({**ALPHA, "qumulo_api_host": ""}, "alpha has no qumulo_api_host, so qumulo.cluster cannot connect to it"),
        ({"qumulo_cluster_uuid": ALPHA_UUID}, "alpha has no qumulo_api_host, so qumulo.cluster cannot connect to it"),
        ({**ALPHA, "qumulo_api_password": NOVEMBER_PASSWORD}, "alpha's qumulo_api_password names a variable that is not defined for alpha"),
        ({**ALPHA, "qumulo_api_password": KILO_PASSWORD}, f"alpha's qumulo_api_password {UNRENDERED}"),
        ({**ALPHA, "qumulo_api_password": MIKE_PASSWORD}, f"alpha's qumulo_api_password {NO_SUCH_FILTER}"),
        ({**ALPHA, "qumulo_api_password": QUEBEC_PASSWORD}, "alpha's qumulo_api_password could not be rendered (ValueError)"),
    ],
    ids=[
        "names an undefined variable",
        "no qumulo_api_host",
        "a null qumulo_api_host",
        "an empty qumulo_api_host",
        "only a UUID",
        "braces in a password that read as a variable",
        "a block tag in a password",
        "a filter that does not exist",
        "a filter that raises ValueError",
    ],
)
@pytest.mark.parametrize("args", [{}, {"api_port": 8444, "api_password": ""}], ids=["no options", "a port and an empty password"])
def test_a_play_host_whose_connection_cannot_be_read_is_refused_without_naming_a_value(play_host, message, args):
    """A missing connection is refused, never left to the QUMULO_* environment variables, even when the task gives a
    port of its own."""
    assert refusal(args, play_host=play_host) == message


# A task that names a cluster.


def test_cluster_naming_another_host_gives_that_host_s_connection_and_never_reaches_the_module():
    args = {"cluster": "bravo", "gather_subset": ["version"], "request_timeout": 7, "retry_timeout": 30}

    assert resolve(args) == {**BRAVO_CONNECTION, "gather_subset": ["version"], "request_timeout": 7, "retry_timeout": 30}


def test_cluster_naming_the_play_host_gives_its_connection():
    assert resolve({"cluster": "alpha", "retry_timeout": 30}) == {**ALPHA_CONNECTION, "retry_timeout": 30}


@pytest.mark.parametrize("unset", [None, ""], ids=["null", "empty"])
def test_another_host_s_null_and_empty_variables_are_left_to_the_module(unset):
    peer = {"qumulo_api_host": "bravo.example.test", **{name: unset for name in ALPHA if name != "qumulo_api_host"}}

    assert resolve({"cluster": "bravo"}, peers={"bravo": peer}) == {"api_host": "bravo.example.test"}


@pytest.mark.parametrize(
    ("credentials", "given"),
    [
        ({"qumulo_api_password": ALPHA_PASSWORD}, {"api_password": ALPHA_PASSWORD, "api_token": ""}),
        ({"qumulo_api_token": BRAVO_TOKEN}, {"api_password": "", "api_token": BRAVO_TOKEN}),
        ({}, {}),
    ],
    ids=["a password", "a token", "neither"],
)
def test_another_host_s_password_or_token_keeps_the_environment_s_other_one_out(credentials, given):
    peer = {"qumulo_api_host": "bravo.example.test", **credentials}

    assert resolve({"cluster": "bravo"}, peers={"bravo": peer}) == {"api_host": "bravo.example.test", **given}


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        ({"cluster": "bravo", "api_password": "", "api_token": None, "request_timeout": None}, BRAVO_CONNECTION),
        ({"cluster": "alpha", "api_host": None, "api_port": "", "api_password": None}, ALPHA_CONNECTION),
    ],
    ids=["beside another host", "beside the play host"],
)
def test_connection_options_given_as_null_or_empty_beside_cluster_count_as_not_given(args, expected):
    assert resolve(args) == expected


def test_another_host_s_variables_render_in_that_host_s_own_variables():
    filled = resolve({"cluster": "golf"})

    assert (filled["api_username"], str(filled["api_port"])) == ("svc-golf", "9001")


@pytest.mark.parametrize(
    ("args", "message"),
    [
        ({"cluster": ""}, "cluster is empty: name an inventory host, or leave cluster out"),
        ({"cluster": None}, "cluster is empty: name an inventory host, or leave cluster out"),
        ({"cluster": {"api_host": "bravo.example.test", "api_password": HEADER_PASSWORD}}, "cluster must name an inventory host, as a string"),
        ({"cluster": "zulu"}, "cluster zulu is not an inventory host"),
        ({"cluster": "echo"}, "echo has no qumulo_api_host, so qumulo.cluster cannot connect to it"),
        ({"cluster": "charlie"}, "charlie's qumulo_api_host names a variable that is not defined for charlie"),
        ({"cluster": "foxtrot"}, "foxtrot's qumulo_api_password names a variable that is not defined for foxtrot"),
        ({"cluster": "november"}, "november's qumulo_api_password names a variable that is not defined for november"),
        ({"cluster": "kilo"}, f"kilo's qumulo_api_password {UNRENDERED}"),
        ({"cluster": "lima"}, f"lima's qumulo_api_password {UNRENDERED}"),
        ({"cluster": "mike"}, f"mike's qumulo_api_password {NO_SUCH_FILTER}"),
        ({"cluster": "quebec"}, "quebec's qumulo_api_password could not be rendered (ValueError)"),
        ({"cluster": "sierra"}, "sierra's qumulo_api_password could not be rendered (JSONDecodeError)"),
        ({"cluster": "uniform"}, f"uniform's qumulo_api_password {UNRENDERED}"),
    ],
    ids=[
        "empty",
        "null",
        "a dict of connection options",
        "not an inventory host",
        "no qumulo_api_host",
        "an undefined variable",
        "an undefined variable in a password",
        "braces in a password that read as a variable",
        "a block tag in a password",
        "a comment in a password",
        "a filter that does not exist",
        "a filter that raises ValueError",
        "a filter that raises JSONDecodeError",
        "a block defined twice",
    ],
)
def test_a_cluster_that_cannot_be_reached_is_refused_without_naming_a_value(args, message):
    assert refusal(args) == message


@pytest.mark.parametrize("option", sorted(HEADER))
@pytest.mark.parametrize("cluster", ["bravo", "alpha"], ids=["another host", "the play host"])
def test_any_connection_option_but_the_timeouts_beside_cluster_is_refused_without_naming_its_value(cluster, option):
    """Where to reach a host is refused beside cluster as its credentials are, the play's own host included: a
    module_defaults address left over a task would send that host's credentials to it."""
    message = refusal({"cluster": cluster, option: {**HEADER, "api_token": HEADER_PASSWORD}[option]})

    assert message == (
        f"cluster names {cluster}, so the task cannot also give {option}; remove them, or the module_defaults for group/qumulo.cluster.qumulo that set them"
    )


@pytest.mark.parametrize("cluster", ["bravo", "alpha"], ids=["another host", "the play host"])
def test_a_play_header_left_over_a_task_that_names_a_cluster_is_refused(cluster):
    """The header's api_token: "" counts as not given, so the refusal names only what it sets."""
    message = refusal({**HEADER, "request_timeout": 60, "retry_timeout": 300, "cluster": cluster})

    named = "api_host, api_password, api_port, api_username, ca_path, expected_cluster_uuid, validate_certs"
    assert message.startswith(f"cluster names {cluster}, so the task cannot also give {named};")


# The QUMULO_* variables fill a host's unset settings only in an inventory of one cluster.

ROMEO = {"qumulo_api_host": "romeo.example.test"}
ROMEO_PASSWORD = "romeo-environment-password-4c2d"
ROMEO_TOKEN = "romeo-environment-token-8e1f"
# Each setting the rule covers: the host's variable, the QUMULO_* variable the module would read for it, and a value.
COVERED = [
    ("qumulo_api_port", "QUMULO_API_PORT", "9443"),
    ("qumulo_api_username", "QUMULO_API_USERNAME", "svc-environment"),
    ("qumulo_api_password", "QUMULO_API_PASSWORD", ROMEO_PASSWORD),
    ("qumulo_api_token", "QUMULO_API_TOKEN", ROMEO_TOKEN),
    ("qumulo_validate_certs", "QUMULO_VALIDATE_CERTS", "false"),
    ("qumulo_cluster_uuid", "QUMULO_EXPECTED_CLUSTER_UUID", BRAVO_UUID),
]
COVERED_IDS = [case[0] for case in COVERED]
EVERY_COVERED = {case[1]: case[2] for case in COVERED}


def shared(host, variables, exported, clusters, own=None):
    """The refusal of host, which leaves variables unset while the QUMULO_* variables exported are set, in an inventory
    of clusters clusters. It asks for the variables in the order it names them, the user only beside a password since a
    token login sends none, and one of the password and the token when both are exported; its example names the first
    variable it asks for, and own is the environment variable the example gives, the host's name in capitals and that
    variable's suffix unless given."""
    verb = "is" if len(exported) == 1 else "are"
    token, password, user = ("qumulo_api_token" in variables), ("qumulo_api_password" in variables), ("qumulo_api_username" in variables)
    asked = []
    for variable in variables:
        if variable == "qumulo_api_username" and token or variable == "qumulo_api_token" and password:
            continue
        if variable == "qumulo_api_password" and token:
            if user:
                asked.append(("one of qumulo_api_token, or qumulo_api_username with qumulo_api_password", "qumulo_api_token"))
            else:
                asked.append(("one of qumulo_api_password or qumulo_api_token", "qumulo_api_password"))
        else:
            asked.append((variable, variable))
    to_set = ("; " if any(" or " in item[0] for item in asked) else ", ").join(item[0] for item in asked)
    example = asked[0][1]
    own = own or f"{host.upper()}_{example.removeprefix('qumulo_').upper().replace('CLUSTER_UUID', 'EXPECTED_CLUSTER_UUID')}"
    return (
        f"{host} leaves {', '.join(variables)} unset and {', '.join(exported)} {verb} exported, but the run can reach {clusters} clusters,"
        " and the QUMULO_* variables fill a host's connection only when it can reach one: set"
        f" {to_set} for {host}, from a vault or an environment variable of its own, such as"
        f" {example}: \"{{{{ lookup('env', '{own}') }}}}\""
    )


@pytest.mark.parametrize(("variable", "exported", "value"), COVERED, ids=COVERED_IDS)
@pytest.mark.parametrize("named", [False, True], ids=["the play host", "a host that cluster names"])
def test_with_more_than_one_cluster_a_setting_the_host_leaves_to_an_exported_variable_is_refused(named, variable, exported, value):
    """The refusal names the host, the variable and the QUMULO_* variable, and never the value."""
    with pytest.raises(Refused) as refused:
        if named:
            resolve({"cluster": "romeo"}, peers={"romeo": ROMEO}, clusters=3, environ={exported: value})
        else:
            resolve({}, play_host=ROMEO, clusters=3, environ={exported: value})

    host = "romeo" if named else "alpha"
    assert str(refused.value) == shared(host, [variable], [exported], 3)
    assert value not in str(refused.value)


@pytest.mark.parametrize(
    ("host", "own"),
    [
        ("10.0.0.1", "HOST_10_0_0_1_API_PASSWORD"),
        ("edge-01.example.com", "EDGE_01_EXAMPLE_COM_API_PASSWORD"),
        ("qumulo", "HOST_QUMULO_API_PASSWORD"),
        ("_edge__01_", "EDGE_01_API_PASSWORD"),
    ],
    ids=["an address", "a name with dots and dashes", "the shared variable's own stem", "leading, trailing and repeated underscores"],
)
def test_the_example_names_an_environment_variable_a_shell_can_export(host, own):
    """Each run of other characters becomes one _, and a name that would start with a digit or be a QUMULO_* variable
    takes HOST_ before it."""
    with pytest.raises(Refused) as refused:
        resolve({"cluster": host}, peers={host: ROMEO}, clusters=2, environ={"QUMULO_API_PASSWORD": ROMEO_PASSWORD})

    assert str(refused.value) == shared(host, ["qumulo_api_password"], ["QUMULO_API_PASSWORD"], 2, own=own)
    assert re.fullmatch(r"[A-Z_][A-Z0-9_]*", own)


@pytest.mark.parametrize(
    ("environ", "variables"),
    [
        ({"QUMULO_API_PASSWORD": ROMEO_PASSWORD, "QUMULO_API_TOKEN": ROMEO_TOKEN}, ["qumulo_api_password", "qumulo_api_token"]),
        (
            {"QUMULO_API_PORT": "9443", "QUMULO_API_PASSWORD": ROMEO_PASSWORD, "QUMULO_API_TOKEN": ROMEO_TOKEN},
            ["qumulo_api_port", "qumulo_api_password", "qumulo_api_token"],
        ),
    ],
    ids=["both credentials", "a port and both credentials"],
)
def test_with_both_credentials_exported_the_refusal_asks_for_one_of_them(environ, variables):
    """The module refuses a password and a token together, so the host needs one of them."""
    with pytest.raises(Refused) as refused:
        resolve({}, play_host=ROMEO, clusters=2, environ=environ)

    assert str(refused.value) == shared("alpha", variables, [variable.upper() for variable in variables], 2)
    assert "one of qumulo_api_password or qumulo_api_token for alpha" in str(refused.value)


@pytest.mark.parametrize(
    ("environ", "to_set", "example"),
    [
        ({"QUMULO_API_USERNAME": "svc-environment", "QUMULO_API_TOKEN": ROMEO_TOKEN}, "qumulo_api_token", "qumulo_api_token"),
        (
            {"QUMULO_API_USERNAME": "svc-environment", "QUMULO_API_TOKEN": ROMEO_TOKEN, "QUMULO_VALIDATE_CERTS": "false"},
            "qumulo_api_token, qumulo_validate_certs",
            "qumulo_api_token",
        ),
        (
            {"QUMULO_API_USERNAME": "svc-environment", "QUMULO_API_PASSWORD": ROMEO_PASSWORD, "QUMULO_API_TOKEN": ROMEO_TOKEN},
            "one of qumulo_api_token, or qumulo_api_username with qumulo_api_password",
            "qumulo_api_token",
        ),
    ],
    ids=["a user and a token", "a user, a token and a certificate setting", "a user, a password and a token"],
)
def test_the_refusal_asks_for_the_user_only_beside_a_password(environ, to_set, example):
    """A host that sets the token is not refused for the user, so the token alone is enough; the message asks for the
    variables in the order it names them, and its example names the first it asks for."""
    with pytest.raises(Refused) as refused:
        resolve({}, play_host=ROMEO, clusters=2, environ=environ)

    variables = [case[0] for case in COVERED if case[1] in environ]
    own = f"ALPHA_{example.removeprefix('qumulo_').upper()}"
    assert str(refused.value) == (
        f"alpha leaves {', '.join(variables)} unset and {', '.join(variable.upper() for variable in variables)} are exported, but the run can"
        " reach 2 clusters, and the QUMULO_* variables fill a host's connection only when it can reach one: set"
        f" {to_set} for alpha, from a vault or an environment variable of its own, such as {example}: \"{{{{ lookup('env', '{own}') }}}}\""
    )
    assert str(refused.value) == shared("alpha", variables, [variable.upper() for variable in variables], 2)


@pytest.mark.parametrize("clusters", [1, 3], ids=["one cluster", "three clusters"])
def test_a_token_login_is_not_refused_for_an_exported_user_it_never_sends(clusters):
    """With more than one cluster the user is given as the module's default, so the module does not read the exported
    one either; with one cluster it is left out, as any setting is."""
    host = {**ROMEO, "qumulo_api_token": ROMEO_TOKEN}
    environ = {"QUMULO_API_USERNAME": "svc-environment", "QUMULO_API_PASSWORD": ROMEO_PASSWORD}

    options = resolve({}, play_host=host, clusters=clusters, environ=environ)

    expected = {"api_host": "romeo.example.test", "api_token": ROMEO_TOKEN, "api_password": ""}
    assert options == (expected if clusters == 1 else {**expected, "api_username": "admin"})


def test_the_refusal_names_every_setting_the_environment_would_fill():
    with pytest.raises(Refused) as refused:
        resolve({}, play_host=ROMEO, clusters=2, environ={**EVERY_COVERED, "QUMULO_CA_PATH": "/etc/qumulo/environment-ca.pem"})

    variables, exported = [case[0] for case in COVERED], [case[1] for case in COVERED]
    assert str(refused.value) == shared("alpha", variables, exported, 2)


@pytest.mark.parametrize(
    ("play_host", "expected"),
    [(ALPHA, ALPHA_CONNECTION), ({**BRAVO, **{key: ALPHA[key] for key in ("qumulo_api_port", "qumulo_api_username", "qumulo_validate_certs")}}, None)],
    ids=["every setting and a password", "every setting and a token"],
)
def test_with_more_than_one_cluster_a_host_that_gives_its_own_settings_is_not_refused_whatever_is_exported(play_host, expected):
    """A host's password keeps QUMULO_API_TOKEN out, and its token QUMULO_API_PASSWORD, as with one cluster."""
    options = resolve({}, play_host=play_host, clusters=3, environ=EVERY_COVERED)

    if expected:
        assert options == expected
    else:
        assert (options["api_token"], options["api_password"], options["api_port"]) == (BRAVO_TOKEN, "", 8443)


def test_with_more_than_one_cluster_a_setting_no_variable_is_exported_for_takes_the_module_s_default_unasked():
    """The setting is left out, for the module's default, and the inventory is not counted."""
    inventory = Inventory(3)

    options = resolve({}, play_host=ROMEO, clusters=inventory, environ={"QUMULO_API_HOST": "environment.example.test"})

    assert options == {"api_host": "romeo.example.test"}
    assert inventory.asked == 0


def test_with_more_than_one_cluster_a_variable_exported_empty_is_kept_from_the_module_by_its_default():
    """The module would read an empty QUMULO_* variable for an option left out, so the plugin gives the default."""
    options = resolve({}, play_host=ROMEO, clusters=2, environ=dict.fromkeys(EVERY_COVERED, ""))

    assert options == {
        "api_host": "romeo.example.test",
        "api_port": 8000,
        "api_username": "admin",
        "api_password": "",
        "api_token": "",
        "validate_certs": True,
        "expected_cluster_uuid": "",
    }


def test_the_ca_path_and_the_timeouts_are_not_covered_and_are_left_to_the_environment():
    inventory = Inventory(3)
    environ = {"QUMULO_CA_PATH": "/etc/qumulo/environment-ca.pem", "QUMULO_REQUEST_TIMEOUT": "5", "QUMULO_RETRY_TIMEOUT": "9"}

    options = resolve({}, play_host={**ROMEO, "qumulo_api_password": "romeo-password"}, clusters=inventory, environ=environ)

    assert options == {"api_host": "romeo.example.test", "api_password": "romeo-password", "api_token": ""}
    assert inventory.asked == 0


@pytest.mark.parametrize("named", [False, True], ids=["the play host", "a host that cluster names"])
def test_with_one_cluster_each_setting_the_host_leaves_unset_is_left_to_the_environment(named):
    if named:
        options = resolve({"cluster": "romeo"}, peers={"romeo": ROMEO}, clusters=1, environ=EVERY_COVERED)
    else:
        options = resolve({}, play_host=ROMEO, clusters=1, environ=EVERY_COVERED)

    assert options == {"api_host": "romeo.example.test"}


def test_a_setting_the_task_gives_over_the_play_host_s_needs_no_environment():
    environ = {"QUMULO_API_PORT": "9443", "QUMULO_VALIDATE_CERTS": "true"}

    options = resolve({"api_port": 9000, "validate_certs": False}, play_host=ROMEO, clusters=3, environ=environ)

    assert options == {"api_host": "romeo.example.test", "api_port": 9000, "validate_certs": False}


@pytest.mark.parametrize(
    ("args", "play_host"),
    [({"api_host": "other.example.test"}, ROMEO), ({"gather_subset": ["version"]}, {"site_note": "no connection variables"})],
    ids=["a task that gives api_host", "a play host with none of the variables"],
)
def test_a_task_the_plugin_does_not_fill_keeps_the_environment_whatever_the_inventory_holds(args, play_host):
    inventory = Inventory(3)

    assert resolve(args, play_host=play_host, clusters=inventory, environ=EVERY_COVERED) is None
    assert inventory.asked == 0


class ReadHosts(dict):
    """hostvars, from {name: variables}, that records each host whose variables are read."""

    def __init__(self, hosts):
        super().__init__(hosts)
        self.read = []

    def __getitem__(self, name):
        self.read.append(name)
        return super().__getitem__(name)


ADDRESSES = {
    "alpha": {"qumulo_api_host": "alpha.example.test"},
    "bravo": {"qumulo_api_host": None},
    "charlie": {"qumulo_api_host": ""},
    "delta": {"site_note": "no connection variables"},
    "echo": {"qumulo_api_host": "__omit_place_holder__0123456789abcdef"},
    "foxtrot": {"qumulo_api_host": "foxtrot.example.test"},
}


def test_the_clusters_are_the_inventory_hosts_whose_address_is_set():
    """A null, empty or omitted address is no cluster; two hosts are two clusters, whatever their addresses."""
    clusters = plugin.Clusters(ReadHosts({**ADDRESSES, "golf": {"qumulo_api_host": "foxtrot.example.test"}}), [*ADDRESSES, "golf"])

    assert clusters.count() == 3
    assert clusters.more_than_one() is True


def test_whether_there_is_more_than_one_reads_hosts_only_until_it_finds_two():
    hostvars = ReadHosts(ADDRESSES)

    assert plugin.Clusters(hostvars, list(ADDRESSES)).more_than_one(filled="foxtrot") is True
    assert hostvars.read == ["foxtrot", "alpha"]
    assert plugin.Clusters(ReadHosts(dict(list(ADDRESSES.items())[:5])), list(ADDRESSES)[:5]).more_than_one() is False


UPGRADE_ONLY = {"a": {"qumulo_upgrade_api_host": "a.example.test"}, "b": {"qumulo_upgrade_api_host": "b.example.test"}}
MIXED = {"edgeA": {"qumulo_api_host": "a.example.test"}, "edgeB": {"qumulo_upgrade_api_host": "b.example.test"}}


@pytest.mark.parametrize(("hostvars", "filled"), [(UPGRADE_ONLY, "a"), (UPGRADE_ONLY, "b"), (MIXED, "edgeA"), (MIXED, "edgeB")])
def test_a_host_that_sets_only_its_upgrade_address_is_a_cluster_whichever_host_is_filled(hostvars, filled):
    """upgrade.yml connects to qumulo_upgrade_api_host where a host sets it, as a play variable hostvars does not show;
    the count is the same whichever host the plugin fills."""
    clusters = plugin.Clusters(hostvars, list(hostvars), play_hosts=list(hostvars))

    assert (clusters.count(filled=filled), clusters.more_than_one(filled=filled)) == (2, True)


@pytest.mark.parametrize(
    ("address", "count"),
    [("c1.lab.example.test", 2), ("c1.example.test", 1)],
    ids=["another address than hostvars shows", "the address hostvars shows"],
)
def test_a_filled_host_whose_address_is_not_the_one_its_hostvars_show_counts_every_host_of_the_play(address, count):
    """A play variable over c1's inventory address gives c2 an address too."""
    clusters = plugin.Clusters({"c1": {"qumulo_api_host": "c1.example.test"}, "c2": {}}, ["c1", "c2"], play_hosts=["c1", "c2"])

    assert clusters.count(filled="c1", address=address) == count
    assert clusters.more_than_one(filled="c1", address=address) is (count > 1)


def test_an_address_that_is_the_host_s_upgrade_address_is_one_its_hostvars_show():
    """upgrade.yml's play variable gives qumulo_upgrade_api_host where the host sets it."""
    hostvars = {"a": {"qumulo_api_host": "lb-a.example.test", "qumulo_upgrade_api_host": "node1.example.test"}, "b": {}}

    assert plugin.Clusters(hostvars, ["a", "b"], play_hosts=["a", "b"]).count(filled="a", address="node1.example.test") == 1


@pytest.mark.parametrize(
    ("hostvars", "play_hosts", "count"),
    [
        ({"a": {}, "b": {}}, ["a", "b"], 2),
        ({"a": {}, "b": {}}, ["a"], 1),
        ({"a": {}, "peer": {"qumulo_api_host": "peer.example.test"}}, ["a", "peer"], 2),
        ({"a": {}, "peer": {"qumulo_api_host": "peer.example.test"}, "c": {}}, ["a", "c"], 3),
        ({"a": {"qumulo_api_host": "a.example.test"}, "b": {}}, ["a", "b"], 1),
    ],
    ids=[
        "two play hosts with a play-variable address",
        "one play host with a play-variable address",
        "a play host and an inventory cluster, each counted once",
        "two play hosts beside an inventory cluster",
        "a filled host its hostvars show, beside a play host without an address",
    ],
)
def test_a_filled_host_whose_address_hostvars_do_not_show_counts_every_host_of_the_play(hostvars, play_hosts, count):
    """Its address came from a play or task variable, which gives every host of the play an address too."""
    clusters = plugin.Clusters(hostvars, list(hostvars), play_hosts=play_hosts)

    assert clusters.count(filled="a") == count
    assert clusters.more_than_one(filled="a") is (count > 1)


# The action plugin, over a real inventory: a vaulted password, templated values, an unsafe literal, group variables.

VAULT_PASSWORD = b"unit-test-vault-password"
INVENTORY = """\
all:
  vars:
    site_domain: lab-a.example.test
  hosts:
    alpha:
      qumulo_api_host: "alpha-mgmt.{{ site_domain }}"
      qumulo_api_username: "svc-{{ inventory_hostname }}"
      qumulo_api_password: !vault |
VAULTED
      qumulo_validate_certs: false
      qumulo_cluster_uuid: ALPHA_UUID
    bravo:
      bravo_port_base: 9000
      qumulo_api_host: bravo-mgmt.example.test
      qumulo_api_port: "{{ bravo_port_base + 1 }}"
      qumulo_api_token: BRAVO_TOKEN
      qumulo_cluster_uuid: BRAVO_UUID
    charlie:
      qumulo_api_host: "charlie-mgmt.{{ charlie_domain_never_defined }}"
    delta:
      qumulo_api_host: delta-mgmt.example.test
      qumulo_api_password: !unsafe "{{ delta-literal-password }}"
    foxtrot:
      qumulo_api_host: foxtrot-mgmt.example.test
      qumulo_api_password: "FOXTROT_PASSWORD{{ suffix_never_defined }}"
    hotel:
      site_note: no connection variables
    india:
      qumulo_api_host: india-mgmt.example.test
      qumulo_api_password: INDIA_PASSWORD
      qumulo_api_token: INDIA_TOKEN
    juliet:
      qumulo_api_host: juliet-mgmt.example.test
      qumulo_api_password: juliet-password
      qumulo_api_token: "{{ juliet_token | default(omit) }}"
      qumulo_ca_path: "{{ site_ca_bundle | default(omit) }}"
    kilo:
      qumulo_api_host: kilo-mgmt.example.test
      qumulo_api_password: "KILO_PASSWORD"
    lima:
      qumulo_api_host: lima-mgmt.example.test
      qumulo_api_password: "LIMA_PASSWORD"
    mike:
      qumulo_api_host: mike-mgmt.example.test
      qumulo_api_password: "MIKE_PASSWORD"
    november:
      qumulo_api_host: november-mgmt.example.test
      qumulo_api_password: "NOVEMBER_PASSWORD"
    papa:
      qumulo_api_host: "papa-mgmt.{{ hostvars[inventory_hostname]['site_domain'] }}"
    romeo:
      qumulo_api_host: romeo-mgmt.example.test
    tango:
      qumulo_api_host: tango-mgmt.example.test
      qumulo_api_password: !vault |
OTHER_VAULTED
    victor:
      qumulo_api_host: victor-mgmt.example.test
      qumulo_api_password: !vault |
        $ANSIBLE_VAULT;1.1;AES256
        6e6f74207661756c742063697068657274657874
    whiskey:
      qumulo_api_host: "{{ whiskey_address | default('') }}"
    xray:
      qumulo_api_host: "{{ xray_address | default(omit) }}"
"""
# The hosts of INVENTORY whose address is set: every host but hotel, which has none, whiskey, whose address renders
# empty, and xray, whose address renders to omit, which 2.16 and 2.18 give as text and later cores raise for.
# charlie's names an undefined variable, so it is set though it does not render.
INVENTORY_CLUSTERS = 15


@pytest.fixture
def inventory(tmp_path, monkeypatch):
    loader = DataLoader()
    secrets = [("default", VaultSecret(VAULT_PASSWORD))]
    loader.set_vault_secrets(secrets)
    if VaultSecretsContext is not None:  # ansible-playbook sets it once per process
        monkeypatch.setattr(VaultSecretsContext, "_current", VaultSecretsContext(secrets))
    vaulted = textwrap.indent(VaultLib(secrets).encrypt(ALPHA_PASSWORD).decode(), " " * 8)
    other_vaulted = textwrap.indent(VaultLib([("default", VaultSecret(b"a-secret-not-loaded"))]).encrypt(TANGO_PASSWORD).decode(), " " * 8)
    text = INVENTORY.replace("OTHER_VAULTED", other_vaulted)
    text = text.replace("VAULTED", vaulted).replace("ALPHA_UUID", ALPHA_UUID).replace("BRAVO_UUID", BRAVO_UUID)
    text = text.replace("BRAVO_TOKEN", BRAVO_TOKEN).replace("FOXTROT_PASSWORD", FOXTROT_PASSWORD)
    for name, value in (("INDIA_PASSWORD", INDIA_PASSWORD), ("INDIA_TOKEN", INDIA_TOKEN), ("KILO_PASSWORD", KILO_PASSWORD)):
        text = text.replace(name, value)
    for name, value in (("LIMA_PASSWORD", LIMA_PASSWORD), ("MIKE_PASSWORD", MIKE_PASSWORD), ("NOVEMBER_PASSWORD", NOVEMBER_PASSWORD)):
        text = text.replace(name, value)
    (tmp_path / "inventory.yml").write_text(text, encoding="utf-8")
    hosts = InventoryManager(loader=loader, sources=[str(tmp_path / "inventory.yml")])
    variables = VariableManager(loader=loader, inventory=hosts)
    HostVars(inventory=hosts, variable_manager=variables, loader=loader)  # registers itself as the task's hostvars
    return loader, hosts, variables


class Ran:
    """The plugin's result, and the keyword arguments of each module run it asked for."""

    def __init__(self, result, runs, removed_tmp):
        self.result = result
        self.runs = runs
        self.removed_tmp = removed_tmp

    @property
    def module_args(self):
        [run] = self.runs
        return run["module_args"]


OURS = SimpleNamespace(resolved=True, resolved_fqcn="qumulo.cluster.cluster_info", action_plugin="qumulo.cluster.cluster_connection")


def role_of(collection, name="cluster_baseline"):
    """A role as ansible-core gives it to each of its tasks: from a collection, or from a roles path when collection is
    None."""
    return SimpleNamespace(_role_collection=collection, get_name=lambda include_role_fqcn=True: ".".join(filter(None, (collection, name))))


def run_action(
    inventory, play_host, args, *, task_vars=None, check_mode=False, async_val=0, native_async=False, plugin_class=QumuloAction, module=OURS, role=None
):
    """Run the plugin for a task on play_host; task_vars are set over the host's, as play variables and facts are.
    module is what ansible-core's module loader resolves the task's action to, and role the role the task belongs to,
    from role_of(), or None for a task a play gives itself.

    Only ActionBase._execute_module, which would send the module to the host, is replaced: it records the arguments it
    is called with. module_args None there means ActionBase reads the task's own arguments.
    """
    loader, hosts, variables = inventory
    task_vars = {**variables.get_vars(host=hosts.get_host(play_host)), **trusted(task_vars or {})}
    shell = MagicMock(tmpdir="/remote/tmp")
    transport = MagicMock(spec=["_shell", "has_native_async"], _shell=shell, has_native_async=native_async)
    task = MagicMock(args=args, check_mode=check_mode, async_val=async_val, action="qumulo.cluster.cluster_info", _role=role)
    action = plugin_class(task, transport, MagicMock(), loader=loader, templar=Templar(loader=loader, variables=task_vars), shared_loader_obj=None)
    modules = MagicMock()
    modules.find_plugin_with_context.return_value = module
    runs = []

    def execute_module(self, module_name=None, module_args=None, tmp=None, task_vars=None, persist_files=False, delete_remote_tmp=None, wrap_async=False):
        runs.append({"module_name": module_name, "module_args": module_args, "wrap_async": wrap_async})
        return {"changed": False, "cluster_info": {"version": "7.11.1"}}

    action._remove_tmp_path = MagicMock()
    with patch.object(ActionBase, "_execute_module", execute_module), patch.object(plugin, "module_loader", modules):
        result = action.run(task_vars=task_vars)
    return Ran(result, runs, [call.args for call in action._remove_tmp_path.call_args_list])


def test_cluster_naming_another_host_reads_its_inventory_and_renders_it_as_that_host(inventory):
    ran = run_action(inventory, "bravo", {"cluster": "alpha", "gather_subset": ["version"]})

    args = ran.module_args
    assert "cluster" not in args
    assert {name: str(value) for name, value in args.items() if name != "gather_subset"} == {
        "api_host": "alpha-mgmt.lab-a.example.test",
        "api_username": "svc-alpha",
        "api_password": ALPHA_PASSWORD,
        "api_token": "",
        "validate_certs": "False",
        "expected_cluster_uuid": ALPHA_UUID,
    }
    assert args["gather_subset"] == ["version"]
    assert ran.result == {"changed": False, "cluster_info": {"version": "7.11.1"}}


def test_cluster_naming_another_host_renders_a_templated_port_in_that_host_s_variables(inventory):
    ran = run_action(inventory, "alpha", {"cluster": "bravo"})

    assert (ran.module_args["api_host"], str(ran.module_args["api_port"]), ran.module_args["api_token"]) == ("bravo-mgmt.example.test", "9001", BRAVO_TOKEN)


def test_an_unsafe_literal_password_is_passed_as_written(inventory):
    ran = run_action(inventory, "alpha", {"cluster": "delta"})

    assert str(ran.module_args["api_password"]) == "{{ delta-literal-password }}"


def test_cluster_naming_the_play_host_reads_the_task_s_variables(inventory):
    """The task's variables hold play and role variables and facts set earlier in the play, as a set_fact switch."""
    ran = run_action(inventory, "alpha", {"cluster": "alpha"}, task_vars={"qumulo_api_host": "switched.{{ site_domain }}"})

    assert ran.module_args["api_host"] == "switched.lab-a.example.test"
    assert str(ran.module_args["api_password"]) == ALPHA_PASSWORD


def test_an_unsafe_literal_password_of_the_play_host_is_passed_as_written(inventory):
    ran = run_action(inventory, "delta", {"cluster": "delta"})

    assert str(ran.module_args["api_password"]) == "{{ delta-literal-password }}"


def test_another_host_s_facts_include_vars_and_extra_variables_are_read(inventory):
    """What set_fact, include_vars and -e gave that host earlier in the run, over its inventory."""
    variables = inventory[2]
    variables.set_nonpersistent_facts("alpha", {"qumulo_api_host": "fact-alpha.example.test"})
    variables.set_host_variable("alpha", "qumulo_ca_path", "/etc/qumulo/included-ca.pem")
    variables._extra_vars = {"qumulo_api_port": 9443}

    ran = run_action(inventory, "bravo", {"cluster": "alpha"})

    assert (ran.module_args["api_host"], ran.module_args["ca_path"], str(ran.module_args["api_port"])) == (
        "fact-alpha.example.test",
        "/etc/qumulo/included-ca.pem",
        "9443",
    )


def test_a_host_added_during_the_run_is_an_inventory_host(inventory):
    hosts = inventory[1]
    hosts.add_host("oscar", group="all")
    hosts.get_host("oscar").set_variable("qumulo_api_host", "oscar-mgmt.example.test")
    hosts.get_host("oscar").set_variable("qumulo_api_password", "oscar-password")

    ran = run_action(inventory, "alpha", {"cluster": "oscar"})

    assert (ran.module_args["api_host"], ran.module_args["api_password"]) == ("oscar-mgmt.example.test", "oscar-password")


@pytest.mark.parametrize("play_host", ["alpha", "juliet"], ids=["from another host", "from the host itself"])
def test_a_variable_that_renders_to_omit_counts_as_not_given(inventory, play_host):
    ran = run_action(inventory, play_host, {"cluster": "juliet"})

    assert "ca_path" not in ran.module_args
    assert ran.module_args["api_token"] == ""
    assert ran.module_args["api_password"] == "juliet-password"


def test_another_host_s_variables_cannot_read_hostvars_but_the_play_host_s_can(inventory):
    ran = run_action(inventory, "papa", {"cluster": "papa"})

    assert ran.module_args["api_host"] == "papa-mgmt.lab-a.example.test"


def module_environment(module):
    """The test's own environment, with the directory above ansible_collections first on the module's path."""
    path = [str(module.parents[5]), *filter(None, os.environ.get("PYTHONPATH", "").split(os.pathsep))]
    return {**os.environ, "PYTHONPATH": os.pathsep.join(path)}


def test_the_password_and_token_the_plugin_gives_the_module_are_masked_in_its_invocation(inventory):
    """The real module, run as a host runs it, with the options the plugin gave it. india has both a password and a
    token, so the module fails before any request, and its result carries its invocation, as -v shows.

    Before 2.22 the module masks them itself. From 2.22 it hands them to the controller in _ansible_new_secrets, and the
    controller masks them in everything it shows.
    """
    ran = run_action(inventory, "alpha", {"cluster": "india"})
    module = Path(__file__).resolve().parents[4] / "plugins" / "modules" / "time_settings.py"
    # From 2.19 a module adds its invocation only when asked, as ansible-core asks by default; earlier cores always add it.
    asked = {"_ansible_inject_invocation": True} if "inject_invocation" in PASS_VARS else {}
    payload = json.dumps({"ANSIBLE_MODULE_ARGS": {**ran.module_args, "_ansible_check_mode": False, **asked}}, cls=AnsibleJSONEncoder)

    done = subprocess.run([sys.executable, str(module)], input=payload, capture_output=True, text=True, check=False, env=module_environment(module))

    result = json.loads(done.stdout)
    assert result["failed"] is True
    assert result["msg"] == "set exactly one of api_password or api_token for india-mgmt.example.test"
    if "_ansible_new_secrets" in result:
        assert {INDIA_PASSWORD, INDIA_TOKEN} <= set(result["_ansible_new_secrets"])
    else:
        assert result["invocation"]["module_args"]["api_password"] == "VALUE_SPECIFIED_IN_NO_LOG_PARAMETER"
        assert result["invocation"]["module_args"]["api_token"] == "VALUE_SPECIFIED_IN_NO_LOG_PARAMETER"
        assert not [secret for secret in SECRETS if secret in done.stdout + done.stderr]


ENVIRONMENT_PASSWORD = "environment-password-5e1f"
ENVIRONMENT_TOKEN = "environment-token-6a2b"
ENVIRONMENT = {
    "QUMULO_API_HOST": "environment-host.example.test",
    "QUMULO_API_PORT": "9443",
    "QUMULO_API_USERNAME": "svc-environment",
    "QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD,
    "QUMULO_API_TOKEN": ENVIRONMENT_TOKEN,
    "QUMULO_VALIDATE_CERTS": "false",
    "QUMULO_EXPECTED_CLUSTER_UUID": BRAVO_UUID,
}


def run_module(module_args, environment):
    """time_settings, run as a host runs it, with module_args and the QUMULO_* variables environment gives; its result."""
    module = Path(__file__).resolve().parents[4] / "plugins" / "modules" / "time_settings.py"
    asked = {"_ansible_inject_invocation": True} if "inject_invocation" in PASS_VARS else {}
    payload = json.dumps({"ANSIBLE_MODULE_ARGS": {**module_args, "_ansible_check_mode": False, **asked}}, cls=AnsibleJSONEncoder)
    clean = {name: value for name, value in module_environment(module).items() if not name.startswith("QUMULO_")}
    done = subprocess.run([sys.executable, str(module)], input=payload, capture_output=True, text=True, check=False, env={**clean, **environment})
    result = json.loads(done.stdout)
    exposed = {secret for secret in (ENVIRONMENT_PASSWORD, ENVIRONMENT_TOKEN) if secret in done.stdout + done.stderr}
    if "_ansible_new_secrets" in result:
        # From 2.22 the module returns each secret it read and lists it here; the controller masks it in what it shows.
        assert exposed <= set(result["_ansible_new_secrets"]), done.stdout
    else:
        # Before 2.22 the module masks them itself.
        assert exposed == set(), done.stdout
    return result


@pytest.fixture
def exported(monkeypatch):
    """Export the QUMULO_* variables given, in the plugin's own environment, and no other."""
    for name in [name for name in os.environ if name.startswith("QUMULO_")]:
        monkeypatch.delenv(name)

    def export(variables):
        for name, value in variables.items():
            monkeypatch.setenv(name, value)

    return export


# The groups of an inventory that holds one cluster, romeo, beside the play host when it has no address.
ROMEO_ALONE = {"groups": {"all": ["romeo", "hotel"]}}


@pytest.mark.parametrize("cluster", [None, "romeo"], ids=["the play host", "a host that cluster names"])
def test_a_setting_the_host_leaves_out_comes_from_the_environment_and_the_address_never_does(inventory, exported, cluster):
    """In an inventory of one cluster, romeo gives only its address. The module reads the port, user, certificate
    setting, UUID, password and token from the QUMULO_* variables, so with both a password and a token there it refuses
    them as two, at romeo's address."""
    exported(ENVIRONMENT)
    ran = run_action(inventory, "hotel" if cluster else "romeo", {"cluster": cluster} if cluster else {}, task_vars=ROMEO_ALONE)

    assert ran.module_args == {"api_host": "romeo-mgmt.example.test"}
    result = run_module(ran.module_args, ENVIRONMENT)

    assert result["msg"] == "set exactly one of api_password or api_token for romeo-mgmt.example.test"
    # The settings the module read from the environment show in its invocation, as given ones do.
    read = result["invocation"]["module_args"]
    assert (read["api_port"], read["api_username"], read["validate_certs"], read["expected_cluster_uuid"]) == (9443, "svc-environment", False, BRAVO_UUID)
    # The password and the token are masked there, as given ones are: by the module before 2.22; from 2.22 the module
    # lists them for the controller, which masks them in what it shows.
    if "_ansible_new_secrets" in result:
        assert {ENVIRONMENT_PASSWORD, ENVIRONMENT_TOKEN} <= set(result["_ansible_new_secrets"])
    else:
        assert (read["api_password"], read["api_token"]) == ("VALUE_SPECIFIED_IN_NO_LOG_PARAMETER",) * 2


@pytest.mark.parametrize(
    ("play_host", "environment", "message"),
    [
        ("delta", {"QUMULO_API_TOKEN": ENVIRONMENT_TOKEN, "QUMULO_RETRY_TIMEOUT": "0"}, None),
        ("bravo", {"QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD, "QUMULO_RETRY_TIMEOUT": "0"}, None),
        ("india", {}, "set exactly one of api_password or api_token for india-mgmt.example.test"),
    ],
    ids=["a host's password beside the environment's token", "a host's token beside the environment's password", "a host's own two"],
)
@pytest.mark.parametrize("alone", [True, False], ids=["one cluster", "several clusters"])
def test_a_host_s_password_or_token_is_its_one_credential_whatever_the_environment_gives(inventory, exported, play_host, environment, message, alone):
    """The module does not refuse a host's one credential as two because of the environment's other, in an inventory of
    one cluster or of several; it goes on to the cluster, which these tests do not have."""
    exported(environment)
    ran = run_action(inventory, play_host, {}, task_vars={"groups": {"all": [play_host, "hotel"]}} if alone else None)

    result = run_module(ran.module_args, environment)

    if message:
        assert result["msg"] == message
    else:
        assert "set exactly one of api_password or api_token" not in result["msg"], result


def test_with_neither_the_host_nor_the_environment_the_module_takes_its_own_defaults(inventory, exported):
    """Port 8000, user admin and certificates verified, as the plugin's own defaults gave before."""
    exported({"QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD, "QUMULO_API_TOKEN": ENVIRONMENT_TOKEN})
    ran = run_action(inventory, "romeo", {}, task_vars=ROMEO_ALONE)

    result = run_module(ran.module_args, {"QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD, "QUMULO_API_TOKEN": ENVIRONMENT_TOKEN})

    assert result["msg"] == "set exactly one of api_password or api_token for romeo-mgmt.example.test"
    read = result["invocation"]["module_args"]
    assert (read["api_port"], read["api_username"], read["validate_certs"]) == (8000, "admin", True)


@pytest.mark.parametrize(("play_host", "args"), [("romeo", {}), ("alpha", {"cluster": "romeo"})], ids=["the play host", "a host that cluster names"])
def test_over_a_real_inventory_of_several_clusters_an_exported_password_is_refused_and_no_module_runs(inventory, exported, play_host, args):
    """The plugin counts the hosts whose address renders set, a templated one included."""
    exported({"QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD})

    ran = run_action(inventory, play_host, args)

    assert ran.result == {
        "failed": True,
        "msg": shared("romeo", ["qumulo_api_password"], ["QUMULO_API_PASSWORD"], INVENTORY_CLUSTERS),
        "qumulo_connection_refused": True,
    }
    assert ran.runs == []
    assert ENVIRONMENT_PASSWORD not in repr(ran.result)


@pytest.mark.parametrize(
    ("address", "refused"), [("other.example.test", True), ("romeo-mgmt.example.test", False)], ids=["another address", "the inventory's address"]
)
def test_a_play_variable_over_the_play_host_s_inventory_address_counts_every_host_of_the_play(inventory, exported, address, refused):
    exported({"QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD})
    task_vars = {"qumulo_api_host": address, "groups": {"all": ["romeo", "hotel"]}, "ansible_play_hosts_all": ["romeo", "hotel"]}

    ran = run_action(inventory, "romeo", {}, task_vars=task_vars)

    if refused:
        assert ran.result["msg"] == shared("romeo", ["qumulo_api_password"], ["QUMULO_API_PASSWORD"], 2)
    else:
        assert ran.module_args == {"api_host": "romeo-mgmt.example.test"}


# hotel and whiskey have no address in the inventory; a play variable gives the play host one.
PLAY_ADDRESS = {"qumulo_api_host": "play.example.test", "groups": {"all": ["hotel", "whiskey"]}}


@pytest.mark.parametrize(("play_hosts", "refused"), [(["hotel", "whiskey"], True), (["hotel"], False)], ids=["two play hosts", "one play host"])
def test_a_play_host_whose_address_is_a_play_variable_counts_every_host_of_the_play(inventory, exported, play_hosts, refused):
    exported({"QUMULO_API_PASSWORD": ENVIRONMENT_PASSWORD})

    ran = run_action(inventory, "hotel", {}, task_vars={**PLAY_ADDRESS, "ansible_play_hosts_all": play_hosts})

    if refused:
        assert ran.result["msg"] == shared("hotel", ["qumulo_api_password"], ["QUMULO_API_PASSWORD"], 2)
        assert ran.runs == []
    else:
        assert ran.module_args == {"api_host": "play.example.test"}


def test_a_host_added_during_the_run_with_an_address_is_counted_and_one_without_is_not(inventory):
    """--limit does not change the count either: it is of the inventory, not of the play's hosts."""
    hosts, variables = inventory[1:]
    hosts.add_host("oscar", group="all")
    hosts.get_host("oscar").set_variable("qumulo_api_host", "oscar-mgmt.example.test")
    hosts.add_host("papa2", group="all")
    hosts.get_host("papa2").set_variable("qumulo_api_host", None)
    hosts.subset("romeo")

    task_vars = variables.get_vars(host=hosts.get_host("romeo"))

    assert plugin.Clusters(task_vars["hostvars"], task_vars["groups"]["all"]).count() == INVENTORY_CLUSTERS + 1


def test_cluster_naming_another_host_reads_none_of_the_task_s_variables(inventory):
    ran = run_action(inventory, "bravo", {"cluster": "alpha"}, task_vars={"qumulo_api_host": "play-variable.example.test", "site_domain": "other.example.test"})

    assert ran.module_args["api_host"] == "alpha-mgmt.lab-a.example.test"


@pytest.mark.parametrize("args", [{"gather_subset": ["version"]}, {"gather_subset": ["version"], "api_token": ""}], ids=["no options", "an empty token"])
def test_a_task_that_names_no_cluster_gets_the_play_host_s_connection_from_the_task_s_variables(inventory, args):
    """The task's variables hold play and role variables and facts set earlier in the play, as a set_fact switch."""
    ran = run_action(inventory, "alpha", args, task_vars={"qumulo_api_port": 7001})

    assert "cluster" not in ran.module_args
    assert (ran.module_args["api_host"], str(ran.module_args["api_port"])) == ("alpha-mgmt.lab-a.example.test", "7001")
    assert (ran.module_args["api_username"], str(ran.module_args["api_password"])) == ("svc-alpha", ALPHA_PASSWORD)
    assert ran.module_args["gather_subset"] == ["version"]
    assert ran.removed_tmp == [("/remote/tmp",)]


def test_a_task_that_names_no_cluster_on_a_play_host_with_a_variable_that_renders_to_omit_leaves_it_out(inventory):
    ran = run_action(inventory, "juliet", {})

    assert "ca_path" not in ran.module_args
    assert (ran.module_args["api_host"], ran.module_args["api_token"]) == ("juliet-mgmt.example.test", "")


@pytest.mark.parametrize(
    ("play_host", "args", "message"),
    [
        ("alpha", {"cluster": "charlie"}, "charlie's qumulo_api_host names a variable that is not defined for charlie"),
        ("alpha", {"cluster": "foxtrot"}, "foxtrot's qumulo_api_password names a variable that is not defined for foxtrot"),
        ("charlie", {"cluster": "charlie"}, "charlie's qumulo_api_host names a variable that is not defined for charlie"),
        ("alpha", {"cluster": "november"}, "november's qumulo_api_password names a variable that is not defined for november"),
        ("alpha", {"cluster": "kilo"}, f"kilo's qumulo_api_password {UNRENDERED}"),
        ("alpha", {"cluster": "lima"}, f"lima's qumulo_api_password {UNRENDERED}"),
        ("alpha", {"cluster": "mike"}, f"mike's qumulo_api_password {NO_SUCH_FILTER}"),
        ("alpha", {"cluster": "tango"}, f"tango's qumulo_api_password {UNDECRYPTED}"),
        ("alpha", {"cluster": "victor"}, f"victor's qumulo_api_password {UNDECRYPTED}"),
        ("kilo", {"cluster": "kilo"}, f"kilo's qumulo_api_password {UNRENDERED}"),
        ("alpha", {"cluster": "papa"}, "papa's qumulo_api_host names a variable that is not defined for papa"),
        ("alpha", {"cluster": "hotel"}, "hotel has no qumulo_api_host, so qumulo.cluster cannot connect to it"),
        ("alpha", {"cluster": "zulu"}, "cluster zulu is not an inventory host"),
        ("alpha", {"cluster": "localhost"}, "cluster localhost is not an inventory host"),
        ("alpha", {"cluster": "127.0.0.1"}, "cluster 127.0.0.1 is not an inventory host"),
        ("alpha", {"cluster": "bravo", **HEADER}, "cluster names bravo, so the task cannot also give api_host, api_password,"),
        ("alpha", {"cluster": "alpha", "api_host": "other.example.test"}, "cluster names alpha, so the task cannot also give api_host;"),
        ("charlie", {}, "charlie's qumulo_api_host names a variable that is not defined for charlie"),
        ("foxtrot", {"gather_subset": ["version"]}, "foxtrot's qumulo_api_password names a variable that is not defined for foxtrot"),
        ("kilo", {}, f"kilo's qumulo_api_password {UNRENDERED}"),
        ("mike", {}, f"mike's qumulo_api_password {NO_SUCH_FILTER}"),
        ("tango", {}, f"tango's qumulo_api_password {UNDECRYPTED}"),
        ("victor", {"request_timeout": 5}, f"victor's qumulo_api_password {UNDECRYPTED}"),
        ("alpha", {"api_host": None, "api_password": FOXTROT_PASSWORD}, "api_host is empty: give the cluster's address"),
        ("hotel", {"api_host": ""}, "api_host is empty: give the cluster's address"),
        ("alpha", {"api_password": FOXTROT_PASSWORD}, "the task gives api_password without api_host;"),
    ],
    ids=[
        "undefined in another host",
        "undefined in a password",
        "undefined in the play host",
        "braces in a password",
        "a block tag in a password",
        "a comment in a password",
        "a filter that does not exist",
        "a vaulted password whose secret is not loaded",
        "a corrupted vault payload",
        "a block tag in the play host's password",
        "another host's hostvars",
        "no qumulo_api_host",
        "unknown host",
        "localhost outside the inventory",
        "a loopback address outside the inventory",
        "a leftover header",
        "an address beside the play host",
        "no cluster, undefined in the play host",
        "no cluster, undefined in the play host's password",
        "no cluster, a block tag in the play host's password",
        "no cluster, a filter that does not exist in the play host's password",
        "no cluster, the play host's vaulted password whose secret is not loaded",
        "no cluster, the play host's corrupted vault payload beside a timeout",
        "another cluster's password beside a null address",
        "an empty address on a play host without variables",
        "a password without an address",
    ],
)
def test_a_refusal_is_returned_as_a_failed_result_and_runs_no_module(inventory, play_host, args, message):
    ran = run_action(inventory, play_host, args)

    assert ran.result["failed"] is True
    assert ran.result["msg"].startswith(message)
    # A role that reads a cluster under ignore_errors tells this refusal from a cluster that did not answer by it.
    assert ran.result["qumulo_connection_refused"] is True
    assert ran.runs == []
    assert not [secret for secret in SECRETS if secret in repr(ran.result)]


@pytest.mark.parametrize(
    ("play_host", "args"),
    [
        ("alpha", {"api_host": "other.example.test", "api_password": HEADER_PASSWORD, "api_token": ""}),
        ("hotel", {"gather_subset": ["version"]}),
        ("hotel", {"api_password": HEADER_PASSWORD}),
    ],
    ids=["a header's options", "a play host without connection variables", "a password on that host"],
)
def test_a_task_that_gives_api_host_or_whose_play_host_has_no_connection_variables_runs_its_module_as_ansible_core_does(inventory, play_host, args):
    """No module_args: ActionBase._execute_module reads the task's own arguments, as ansible-core's generic action does."""
    ran = run_action(inventory, play_host, args)

    assert ran.runs == [{"module_name": None, "module_args": None, "wrap_async": False}]
    assert ran.removed_tmp == [("/remote/tmp",)]
    assert "qumulo_connection_refused" not in ran.result


@pytest.mark.parametrize(
    "args",
    [{"gather_subset": ["version"]}, {"api_password": HEADER_PASSWORD}, {"api_port": 8444}],
    ids=["module options", "a header's password without an address", "a port"],
)
def test_a_task_of_one_of_our_roles_on_a_play_host_without_connection_variables_is_refused_and_runs_no_module(inventory, args):
    ran = run_action(inventory, "hotel", args, role=role_of("qumulo.cluster"))

    assert ran.result == {
        "failed": True,
        "msg": "hotel has no qumulo_api_host: set it to the address of the cluster's REST API; the qumulo.cluster.cluster_baseline role"
        " never connects to the cluster that the QUMULO_* environment variables name",
        "qumulo_connection_refused": True,
    }
    assert ran.runs == []
    assert HEADER_PASSWORD not in repr(ran.result)


def routed(module):
    """What the module loader resolves the task's action to: one of the collection's modules routed to the plugin."""
    return SimpleNamespace(resolved=True, resolved_fqcn=f"qumulo.cluster.{module}", action_plugin="qumulo.cluster.cluster_connection")


@pytest.mark.parametrize(
    ("module", "args", "message"),
    [
        pytest.param(
            "smb_share",
            {"share_name": "projects", "tenant_id": 2},
            "tenant_id was removed in release 0.3.0 of qumulo.cluster; name the tenant with tenant, or with tenants for several",
            id="smb_share",
        ),
        pytest.param(
            "nfs_export",
            {"cluster": "bravo", "export_path": "/projects", "tenant_id": 2},
            "tenant_id was removed in release 0.3.0 of qumulo.cluster; name the tenant with tenant, or with tenants for several",
            id="nfs_export naming a cluster",
        ),
        pytest.param(
            "network_config",
            {"frontend_networks": [{"id": 1, "name": "Default", "type": "HOST", "tenant_id": 1}]},
            "frontend_networks[0] sets tenant_id, which was removed in release 0.3.0 of qumulo.cluster; name a network's tenant with tenant, "
            "or leave tenant out to keep the tenant the cluster reports",
            id="network_config",
        ),
    ],
)
def test_a_removed_option_is_refused_before_any_connection_is_filled_and_runs_no_module(inventory, module, args, message):
    ran = run_action(inventory, "alpha", args, module=routed(module))

    assert ran.result == {"failed": True, "msg": message}
    assert ran.runs == []


def test_the_removed_option_s_refusal_comes_before_the_connection_s(inventory):
    """hotel has no connection variables, so a task of our role there would get the connection refusal, were it first."""
    ran = run_action(inventory, "hotel", {"share_name": "projects", "tenant_id": 2}, module=routed("smb_share"), role=role_of("qumulo.cluster"))

    assert ran.result == {
        "failed": True,
        "msg": "tenant_id was removed in release 0.3.0 of qumulo.cluster; name the tenant with tenant, or with tenants for several",
    }
    assert ran.runs == []


def test_a_task_that_gives_no_removed_option_runs_its_module(inventory):
    ran = run_action(inventory, "alpha", {"share_name": "projects", "tenant": "eng"}, module=routed("smb_share"))

    assert [run["module_args"]["tenant"] for run in ran.runs] == ["eng"]


@pytest.mark.parametrize(
    "role",
    [None, role_of("myorg.storage"), role_of(None)],
    ids=["a task the play gives itself", "another collection's role of the same name", "a role of the same name from a roles path"],
)
def test_a_task_outside_our_roles_on_a_play_host_without_connection_variables_runs_its_module_as_ansible_core_does(inventory, role):
    ran = run_action(inventory, "hotel", {"gather_subset": ["version"]}, role=role)

    assert ran.runs == [{"module_name": None, "module_args": None, "wrap_async": False}]
    assert "qumulo_connection_refused" not in ran.result


@pytest.mark.parametrize(
    ("play_host", "args"),
    [
        ("hotel", {"api_host": "other.example.test", "api_password": HEADER_PASSWORD, "api_token": ""}),
        ("hotel", {"cluster": "bravo"}),
        ("alpha", {"gather_subset": ["version"]}),
        ("hotel", {"cluster": "hotel"}),
    ],
    ids=["a header's options", "another cluster", "a play host with an address", "the play host without an address, by name"],
)
def test_a_task_of_one_of_our_roles_that_gives_or_names_an_address_runs_as_any_other_task(inventory, play_host, args):
    ours, anywhere = run_action(inventory, play_host, args, role=role_of("qumulo.cluster")), run_action(inventory, play_host, args)

    assert (ours.result, ours.runs) == (anywhere.result, anywhere.runs)


@pytest.mark.parametrize(
    ("async_val", "native_async", "check_mode"),
    [(0, False, False), (0, False, True), (30, False, False), (30, True, False)],
    ids=["plain", "check mode", "async", "async over a connection with native async"],
)
def test_a_task_that_names_no_cluster_runs_exactly_as_under_this_core_s_own_action_plugin(inventory, native_async, async_val, check_mode):
    """Compared with ansible-core's own generic action plugin on the core under test, whose async test changed in 2.21."""
    args = {"api_host": "other.example.test", "api_password": HEADER_PASSWORD, "gather_subset": ["version"]}
    options = {"async_val": async_val, "native_async": native_async, "check_mode": check_mode}

    ours, core = run_action(inventory, "alpha", args, **options), run_action(inventory, "alpha", args, plugin_class=CoreAction, **options)

    assert (ours.result, ours.runs, ours.removed_tmp) == (core.result, core.runs, core.removed_tmp)


@pytest.mark.parametrize("native_async", [False, True], ids=["a connection without native async", "a connection with native async"])
@pytest.mark.parametrize("async_val", [0, 30], ids=["not async", "async"])
@pytest.mark.parametrize(("play_host", "args"), [("alpha", {"cluster": "bravo"}), ("bravo", {})], ids=["names a cluster", "names none"])
def test_a_task_whose_connection_is_filled_is_run_as_this_core_s_own_action_plugin_runs_a_module(inventory, native_async, async_val, play_host, args):
    options = {"async_val": async_val, "native_async": native_async}

    ours = run_action(inventory, play_host, args, **options)
    core = run_action(inventory, play_host, {"api_host": "bravo-mgmt.example.test"}, plugin_class=CoreAction, **options)

    assert [(run["module_name"], run["wrap_async"]) for run in ours.runs] == [(run["module_name"], run["wrap_async"]) for run in core.runs]
    assert ours.removed_tmp == core.removed_tmp
    assert ours.module_args["api_host"] == "bravo-mgmt.example.test"


@pytest.mark.parametrize(
    "module",
    [
        SimpleNamespace(resolved=True, resolved_fqcn="myorg.storage.cluster_connection", action_plugin=None),
        SimpleNamespace(resolved=True, resolved_fqcn="ansible.legacy.cluster_connection", action_plugin=None),
        SimpleNamespace(resolved=True, resolved_fqcn="qumulo.cluster.replication_restore_lock", action_plugin=None),
        SimpleNamespace(resolved=True, resolved_fqcn="myorg.storage.snapshot_lock", action_plugin="qumulo.cluster.cluster_connection"),
        SimpleNamespace(resolved=False, resolved_fqcn=None, action_plugin=None),
    ],
    ids=["another collection's module", "a playbook library module", "a module of ours not routed here", "another collection's routed here", "no module"],
)
def test_a_module_that_is_not_one_of_ours_routed_here_runs_untouched_and_no_host_is_read(inventory, monkeypatch, module):
    """The plugin's own short name finds it for another source's module of that name: that module runs with its own
    options, cluster included, and no host's connection variables are read for it."""
    monkeypatch.setattr(plugin, "connection", MagicMock(side_effect=AssertionError("a host's variables were read")))

    ran = run_action(inventory, "alpha", {"cluster": "bravo", "volume": "v1"}, module=module)

    assert ran.runs == [{"module_name": None, "module_args": None, "wrap_async": False}]


def test_check_mode_runs_the_module(inventory):
    ran = run_action(inventory, "alpha", {"cluster": "bravo"}, check_mode=True)

    assert ran.module_args["api_host"] == "bravo-mgmt.example.test"


@pytest.mark.parametrize(
    ("play_host", "args"),
    [
        ("bravo", {"cluster": "alpha"}),
        ("alpha", {"cluster": "bravo", **HEADER}),
        ("alpha", {"cluster": {"api_host": "bravo-mgmt.example.test", "api_password": HEADER_PASSWORD}}),
        ("alpha", {"cluster": "foxtrot"}),
        ("alpha", {"cluster": "november"}),
        ("alpha", {"cluster": "kilo"}),
        ("alpha", {"cluster": "lima"}),
        ("alpha", {"cluster": "mike"}),
        ("alpha", {"cluster": "tango"}),
        ("alpha", {"api_host": "other.example.test", "api_password": HEADER_PASSWORD}),
        ("alpha", {}),
        ("india", {"gather_subset": ["version"]}),
        ("foxtrot", {}),
        ("november", {}),
        ("kilo", {}),
        ("lima", {}),
        ("mike", {}),
        ("tango", {}),
        ("india", {"api_host": None, "api_password": FOXTROT_PASSWORD, "expected_cluster_uuid": ""}),
        ("india", {"api_token": HEADER_PASSWORD}),
    ],
    ids=[
        "another host's vaulted password",
        "a header's password beside cluster",
        "a dict for cluster",
        "an undefined name beside a password",
        "braces in a password",
        "a block tag in a password",
        "a comment in a password",
        "a filter that does not exist",
        "a vaulted password whose secret is not loaded",
        "a task that gives api_host",
        "the play host's vaulted password",
        "the play host's password and token",
        "an undefined name beside the play host's password",
        "braces in the play host's password",
        "a block tag in the play host's password",
        "a comment in the play host's password",
        "a filter that does not exist in the play host's password",
        "the play host's vaulted password whose secret is not loaded",
        "another cluster's password beside a null address",
        "a token without an address",
    ],
)
def test_no_password_reaches_the_result_or_the_display_at_any_verbosity(inventory, capfd, monkeypatch, play_host, args):
    monkeypatch.setattr(Display(), "verbosity", 6)

    ran = run_action(inventory, play_host, args)

    out, err = capfd.readouterr()
    shown = f"{out}\n{err}\n{ran.result!r}"
    assert not [secret for secret in SECRETS if secret in shown]
