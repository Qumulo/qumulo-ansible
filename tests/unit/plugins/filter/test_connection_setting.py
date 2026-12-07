# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""qumulo.cluster.connection_setting: the user, port, certificate setting, CA path and expected UUID a host's connection
uses, and whether it logs in with a token, worked out as the connection plugin and the module do: the host's variable
when it is set, else the QUMULO_* environment variable in an inventory of one cluster, else the module's default."""

from __future__ import annotations

import pytest
from ansible.errors import AnsibleFilterError
from ansible.module_utils.common.arg_spec import ArgumentSpecValidator
from ansible.parsing.vault import VaultLib, VaultSecret
from ansible_collections.qumulo.cluster.plugins.filter.connection_setting import connection_setting
from ansible_collections.qumulo.cluster.plugins.module_utils.client import connection_argument_spec
from ansible_collections.qumulo.cluster.plugins.plugin_utils.connection import VARIABLES, Clusters, Refused, connection
from ansible_collections.qumulo.cluster.tests.unit.plugins.plugin_utils.test_connection import COVERED, inventory_host, shared

ENVIRONMENT = {
    "QUMULO_API_USERNAME": "svc-environment",
    "QUMULO_API_PORT": "9443",
    "QUMULO_VALIDATE_CERTS": "false",
    "QUMULO_CA_PATH": "/etc/qumulo/environment-ca.pem",
    "QUMULO_EXPECTED_CLUSTER_UUID": "2c9b8a7f-6e5d-4c3b-a291-0f1e2d3c4b5a",
}
# 2.16 and 2.18 render a variable whose template gives omit as this placeholder; later cores hand a filter the Omit
# sentinel, which tools/tests/test_connection_routing.py renders through real templating on each core.
OMITTED = "__omit_place_holder__0123456789abcdef"
try:
    from ansible._internal._templating._utils import Omit
except ImportError:  # before ansible-core 2.19
    Omit = None
# The vaulted object 2.16 to 2.18 hand a filter for a value encrypted in place; later cores hand a str.
try:
    from ansible.parsing.yaml.objects import AnsibleVaultEncryptedUnicode
except ImportError:
    AnsibleVaultEncryptedUnicode = None
UNSET = [None, "", OMITTED, *([Omit] if Omit is not None else [])]
UNSET_IDS = ["null", "empty", "omit placeholder", *(["omit sentinel"] if Omit is not None else [])]


def context(clusters=1, host="alpha", **variables):
    """What a template on host sees of the inventory: hostvars and groups for an inventory of clusters hosts with an
    address, host first, and a host without one."""
    hosts = {host: {"qumulo_api_host": f"{host}.example.test"}, **{f"other{n}": {"qumulo_api_host": f"other{n}.example.test"} for n in range(1, clusters)}}
    hosts["plain"] = {"site_note": "no connection variables"}
    return {
        "inventory_hostname": host,
        "hostvars": hosts,
        "groups": {"all": list(hosts)},
        "ansible_play_hosts_all": [host],
        "qumulo_api_host": f"{host}.example.test",
        **variables,
    }


class _VaultedStandIn:
    """A value encrypted in place, as ansible-core 2.16 to 2.18 hand one to a filter: an object that is not a str, marked
    __ENCRYPTED__, whose text is the decrypted value."""

    __ENCRYPTED__ = True

    def __init__(self, text):
        self.text = text

    def __str__(self):
        return self.text

    def __eq__(self, other):
        return str(self) == other

    __hash__ = None


def vaulted(text):
    """text encrypted in place: the core's own vaulted object where it has one, or a stand-in of its shape."""
    if not hasattr(AnsibleVaultEncryptedUnicode, "from_plaintext"):
        return _VaultedStandIn(text)
    secret = VaultSecret(b"a vault password")
    return AnsibleVaultEncryptedUnicode.from_plaintext(text, VaultLib([("default", secret)]), secret)


EXPORTED = {case[0]: case[1] for case in COVERED}
ONE = context()
SEVERAL = context(3)


@pytest.fixture
def environment(monkeypatch):
    """Set the QUMULO_* variables given, and no other."""
    for name in [*ENVIRONMENT, "QUMULO_API_PASSWORD", "QUMULO_API_TOKEN"]:
        monkeypatch.delenv(name, raising=False)

    def export(variables):
        for name, value in variables.items():
            monkeypatch.setenv(name, value)

    return export


@pytest.mark.parametrize(
    ("option", "value", "expected"),
    [
        ("api_username", "svc-host", "svc-host"),
        ("api_port", 8443, 8443),
        ("api_port", "8443", 8443),
        ("validate_certs", False, False),
        ("validate_certs", "no", False),
        ("ca_path", "/etc/qumulo/host-ca.pem", "/etc/qumulo/host-ca.pem"),
        ("expected_cluster_uuid", "7d0e3f6a-1b2c-4d5e-8f90-a1b2c3d4e5f6", "7d0e3f6a-1b2c-4d5e-8f90-a1b2c3d4e5f6"),
    ],
)
def test_a_setting_the_host_gives_wins_over_the_environment(environment, option, value, expected):
    environment(ENVIRONMENT)

    assert connection_setting(ONE, value, option) == expected


@pytest.mark.parametrize("unset", UNSET, ids=UNSET_IDS)
@pytest.mark.parametrize(
    ("option", "expected"),
    [
        ("api_username", "svc-environment"),
        ("api_port", 9443),
        ("validate_certs", False),
        ("ca_path", "/etc/qumulo/environment-ca.pem"),
        ("expected_cluster_uuid", "2c9b8a7f-6e5d-4c3b-a291-0f1e2d3c4b5a"),
    ],
)
def test_a_setting_the_host_leaves_unset_comes_from_the_environment(environment, unset, option, expected):
    environment(ENVIRONMENT)

    assert connection_setting(ONE, unset, option) == expected


@pytest.mark.parametrize(
    ("option", "expected"),
    [("api_username", "admin"), ("api_port", 8000), ("validate_certs", True), ("ca_path", None), ("expected_cluster_uuid", None)],
)
def test_without_the_environment_the_module_s_default_applies(environment, option, expected):
    environment({})

    assert connection_setting(ONE, None, option) == expected


@pytest.mark.parametrize(
    ("token", "password", "environment_variables", "expected"),
    [
        ("host-token", None, {"QUMULO_API_PASSWORD": "environment-password"}, True),
        (None, "host-password", {"QUMULO_API_TOKEN": "environment-token"}, False),
        ("", "host-password", {"QUMULO_API_TOKEN": "environment-token"}, False),
        (None, None, {"QUMULO_API_TOKEN": "environment-token"}, True),
        (None, "", {"QUMULO_API_TOKEN": "environment-token"}, True),
        (None, None, {"QUMULO_API_PASSWORD": "environment-password"}, False),
        (None, None, {"QUMULO_API_TOKEN": ""}, False),
        (None, None, {}, False),
    ],
    ids=[
        "the host's token",
        "the host's password beside the environment's token",
        "an empty token beside the host's password",
        "the environment's token",
        "an empty password beside the environment's token",
        "the environment's password",
        "an empty token in the environment",
        "nothing",
    ],
)
def test_whether_the_connection_logs_in_with_a_token(environment, token, password, environment_variables, expected):
    """The host's one credential keeps the environment's other out, as the plugin's empty value for it does."""
    environment(environment_variables)

    assert connection_setting(ONE, token, "uses_token", password=password) is expected


@pytest.mark.parametrize("unset", UNSET, ids=UNSET_IDS)
def test_an_unset_token_beside_the_host_s_password_is_a_password_login(environment, unset):
    environment({"QUMULO_API_TOKEN": "environment-token"})

    assert connection_setting(ONE, unset, "uses_token", password="host-password") is False
    assert connection_setting(ONE, "host-token", "uses_token", password=unset) is True


def test_a_path_and_a_uuid_are_read_as_the_module_reads_them(environment, monkeypatch):
    """The module expands a path's ~ and variables, and reads a blank UUID as no check."""
    monkeypatch.setenv("HOME", "/home/operator")
    environment({"QUMULO_CA_PATH": "~/ca.pem", "QUMULO_EXPECTED_CLUSTER_UUID": "  "})

    assert connection_setting(ONE, None, "ca_path") == "/home/operator/ca.pem"
    assert connection_setting(ONE, None, "expected_cluster_uuid") is None
    assert connection_setting(ONE, " 7d0e3f6a-1b2c-4d5e-8f90-a1b2c3d4e5f6 ", "expected_cluster_uuid") == "7d0e3f6a-1b2c-4d5e-8f90-a1b2c3d4e5f6"


@pytest.mark.parametrize("option", ["api_password", "api_token", "api_host", "cluster"])
def test_no_password_token_or_address_is_given(option):
    with pytest.raises(AnsibleFilterError) as refused:
        connection_setting(ONE, "secret-value-1f2e", option)

    assert "secret-value-1f2e" not in str(refused.value)
    assert str(refused.value).startswith(f"connection_setting does not give {option}")


@pytest.mark.parametrize(
    ("option", "value", "environment_variables", "named"),
    [
        ("api_port", None, {"QUMULO_API_PORT": ""}, "QUMULO_API_PORT, read because the host leaves qumulo_api_port unset, is not"),
        ("api_port", None, {"QUMULO_API_PORT": "https"}, "QUMULO_API_PORT, read because the host leaves qumulo_api_port unset, is not"),
        ("validate_certs", None, {"QUMULO_VALIDATE_CERTS": "maybe"}, "QUMULO_VALIDATE_CERTS, read because the host leaves"),
        ("api_port", "eighty", {"QUMULO_API_PORT": "9443"}, "connection_setting: qumulo_api_port is not a value the module takes as int"),
        ("validate_certs", "ture", {}, "connection_setting: qumulo_validate_certs is not a value the module takes as bool"),
    ],
    ids=["an empty port in the environment", "a port that is no number there", "a misspelt boolean there", "a host's port", "a host's boolean"],
)
def test_a_value_the_module_would_refuse_is_refused_naming_where_it_came_from(environment, option, value, environment_variables, named):
    environment(environment_variables)

    with pytest.raises(AnsibleFilterError) as refused:
        connection_setting(ONE, value, option)

    assert named in str(refused.value)
    if value is not None:
        assert "QUMULO_" not in str(refused.value)


HOSTS = [
    {"qumulo_api_host": "alpha.example.test"},
    {"qumulo_api_host": "alpha.example.test", "qumulo_api_password": "host-password"},
    {"qumulo_api_host": "alpha.example.test", "qumulo_api_token": "host-token", "qumulo_api_username": ""},
    {
        "qumulo_api_host": "alpha.example.test",
        "qumulo_api_port": "8443",
        "qumulo_api_username": "svc-host",
        "qumulo_validate_certs": "no",
        "qumulo_ca_path": "/etc/qumulo/host-ca.pem",
        "qumulo_cluster_uuid": "7d0e3f6a-1b2c-4d5e-8f90-a1b2c3d4e5f6",
        "qumulo_api_password": "host-password",
    },
    {"qumulo_api_host": "alpha.example.test", "qumulo_api_port": None, "qumulo_validate_certs": "", "qumulo_cluster_uuid": None},
]


# The environments the agreement is checked in, by the number of clusters. With one, the module reads an empty
# QUMULO_API_PORT or QUMULO_VALIDATE_CERTS and refuses it, as the filter does in the refusal tests above; with several,
# the plugin keeps an empty variable from the module with the default.
AGREEMENT_ENVIRONMENTS = [
    *[(1, variables) for variables in ({}, ENVIRONMENT, {**ENVIRONMENT, "QUMULO_API_TOKEN": "environment-token"})],
    *[(3, variables) for variables in ({}, ENVIRONMENT, {**ENVIRONMENT, "QUMULO_API_TOKEN": "environment-token"}, dict.fromkeys(ENVIRONMENT, ""))],
]
AGREEMENT_IDS = ["one cluster, none", "one cluster, settings", "one cluster, a token", "three, none", "three, settings", "three, a token", "three, empty"]


@pytest.mark.parametrize(("clusters", "environment_variables"), AGREEMENT_ENVIRONMENTS, ids=AGREEMENT_IDS)
@pytest.mark.parametrize("host", HOSTS, ids=["address only", "a password", "a token and an empty user", "every setting", "null and empty"])
def test_the_filter_agrees_with_what_the_module_reads_from_the_plugin_s_options(environment, clusters, environment_variables, host):
    """The plugin fills the module's options from host, and the module's own argument check applies its QUMULO_*
    fallbacks and defaults; the filter, given host's variables, gives the same settings. Where the plugin refuses the
    host, the filter refuses each setting the environment would have filled, in the plugin's words."""
    environment(environment_variables)
    seen = context(clusters, **{variable: value for variable, value in host.items() if variable in ("qumulo_api_token", "qumulo_api_password")})
    try:
        options = connection({}, inventory_host("alpha", host), lambda name: None, clusters=Clusters(seen["hostvars"], seen["groups"]["all"]))
    except Refused as e:
        refused = str(e)
    else:
        refused = None
        read = ArgumentSpecValidator(connection_argument_spec()).validate(options).validated_parameters

    answers = {}
    for option in ("api_username", "api_port", "validate_certs", "ca_path", "expected_cluster_uuid"):
        try:
            answers[option] = connection_setting(seen, host.get(VARIABLES[option]), option)
        except AnsibleFilterError as e:
            answers[option] = e
    try:
        answers["uses_token"] = connection_setting(seen, host.get("qumulo_api_token"), "uses_token", password=host.get("qumulo_api_password"))
    except AnsibleFilterError as e:
        answers["uses_token"] = e

    if refused:
        failures = [str(answer).removeprefix("connection_setting: ") for answer in answers.values() if isinstance(answer, AnsibleFilterError)]
        named_by_plugin = refused.split(" leaves ")[1].split(" unset ")[0].split(", ")
        for failure in failures:
            named = failure.split(" leaves ")[1].split(" unset ")[0].split(", ")
            assert failure == shared("alpha", named, [EXPORTED[variable] for variable in named], clusters)
            assert all(variable in named_by_plugin for variable in named)
        # Each setting the plugin refuses the host for, the filter refuses too.
        for option, answer in answers.items():
            variables = ["qumulo_api_password", "qumulo_api_token"] if option == "uses_token" else [VARIABLES[option]]
            assert isinstance(answer, AnsibleFilterError) is any(variable in named_by_plugin for variable in variables), (option, refused)
        return
    # The client reads a blank expected UUID as no check, as the filter gives it.
    read["expected_cluster_uuid"] = (read["expected_cluster_uuid"] or "").strip() or None
    for option in ("api_username", "api_port", "validate_certs", "ca_path", "expected_cluster_uuid"):
        assert answers[option] == read[option], option
    assert answers["uses_token"] is (bool(read["api_token"]) and not read["api_password"])


@pytest.mark.parametrize(("variable", "exported", "value"), [case for case in COVERED if case[0] not in ("qumulo_api_password", "qumulo_api_token")])
def test_with_more_than_one_cluster_a_setting_the_environment_would_fill_is_refused_as_the_plugin_refuses_it(environment, variable, exported, value):
    environment({exported: value})
    option = next(option for option, name in VARIABLES.items() if name == variable)

    with pytest.raises(AnsibleFilterError) as refused:
        connection_setting(SEVERAL, None, option)

    assert str(refused.value) == f"connection_setting: {shared('alpha', [variable], [exported], 3)}"
    assert value not in str(refused.value)


@pytest.mark.parametrize(("variable", "exported", "value"), [case for case in COVERED if case[0] in ("qumulo_api_password", "qumulo_api_token")])
def test_with_more_than_one_cluster_a_credential_the_environment_would_give_is_refused_as_the_plugin_refuses_it(environment, variable, exported, value):
    environment({exported: value})

    with pytest.raises(AnsibleFilterError) as refused:
        connection_setting(SEVERAL, None, "uses_token", password=None)

    assert str(refused.value) == f"connection_setting: {shared('alpha', [variable], [exported], 3)}"
    assert value not in str(refused.value)


@pytest.mark.parametrize(
    ("option", "expected"),
    [("api_username", "admin"), ("api_port", 8000), ("validate_certs", True), ("ca_path", None), ("expected_cluster_uuid", None)],
)
@pytest.mark.parametrize("environment_variables", [{}, dict.fromkeys(ENVIRONMENT, "")], ids=["nothing exported", "each exported empty"])
def test_with_more_than_one_cluster_a_setting_nothing_fills_takes_the_module_s_default(environment, environment_variables, option, expected):
    environment({name: value for name, value in environment_variables.items() if name != "QUMULO_CA_PATH"})

    assert connection_setting(SEVERAL, None, option) == expected
    assert connection_setting(SEVERAL, None, "uses_token", password=None) is False


def test_with_more_than_one_cluster_the_host_s_own_settings_are_given_whatever_is_exported(environment):
    environment({**ENVIRONMENT, "QUMULO_API_PASSWORD": "environment-password", "QUMULO_API_TOKEN": "environment-token"})

    assert connection_setting(SEVERAL, 8443, "api_port") == 8443
    assert connection_setting(SEVERAL, "svc-host", "api_username") == "svc-host"
    assert connection_setting(SEVERAL, None, "uses_token", password="host-password") is False
    assert connection_setting(SEVERAL, "host-token", "uses_token", password=None) is True


def test_the_ca_path_is_not_covered_and_comes_from_the_environment_whatever_the_inventory_holds(environment):
    environment({"QUMULO_CA_PATH": "/etc/qumulo/environment-ca.pem"})

    assert connection_setting(SEVERAL, None, "ca_path") == "/etc/qumulo/environment-ca.pem"


@pytest.mark.parametrize(("play_hosts", "refused"), [(["alpha", "beta"], True), (["alpha"], False)], ids=["two play hosts", "one play host"])
def test_a_host_whose_address_is_a_play_variable_counts_every_host_of_the_play_as_the_plugin_does(environment, play_hosts, refused):
    """hostvars shows no address for alpha or beta; the template's own variables give alpha one."""
    environment({"QUMULO_API_PORT": "9443"})
    seen = {
        "inventory_hostname": "alpha",
        "hostvars": {"alpha": {}, "beta": {}},
        "groups": {"all": ["alpha", "beta"]},
        "ansible_play_hosts_all": play_hosts,
        "qumulo_api_host": "alpha.example.test",
    }

    if refused:
        with pytest.raises(AnsibleFilterError) as refusal:
            connection_setting(seen, None, "api_port")
        assert str(refusal.value) == f"connection_setting: {shared('alpha', ['qumulo_api_port'], ['QUMULO_API_PORT'], 2)}"
    else:
        assert connection_setting(seen, None, "api_port") == 9443


def test_hosts_that_set_only_their_upgrade_address_are_clusters_for_the_filter_too(environment):
    environment({"QUMULO_API_PORT": "9443"})
    seen = {
        "inventory_hostname": "alpha",
        "hostvars": {"alpha": {"qumulo_upgrade_api_host": "a.example.test"}, "beta": {"qumulo_upgrade_api_host": "b.example.test"}},
        "groups": {"all": ["alpha", "beta"]},
        "ansible_play_hosts_all": ["alpha"],
        "qumulo_api_host": "a.example.test",
    }

    with pytest.raises(AnsibleFilterError) as refusal:
        connection_setting(seen, None, "api_port")

    assert str(refusal.value) == f"connection_setting: {shared('alpha', ['qumulo_api_port'], ['QUMULO_API_PORT'], 2)}"


@pytest.mark.parametrize(("clusters", "expected"), [(1, "svc-environment"), (3, "admin")], ids=["one cluster", "three clusters"])
def test_the_user_of_a_host_that_sets_its_token_is_what_the_plugin_passes_never_a_refusal(environment, clusters, expected):
    """A token login sends no user; with several clusters the plugin gives the default user, with one it leaves the user
    to QUMULO_API_USERNAME, and the filter answers the same, as the filter's example reads it before uses_token."""
    environment({"QUMULO_API_USERNAME": "svc-environment"})

    assert connection_setting(context(clusters, qumulo_api_token="host-token"), None, "api_username") == expected


@pytest.mark.parametrize(("address", "refused"), [("alpha.lab.example.test", True), ("alpha.example.test", False)], ids=["another address", "the same"])
def test_a_play_variable_over_the_host_s_inventory_address_counts_every_host_of_the_play_for_the_filter_too(environment, address, refused):
    environment({"QUMULO_API_PORT": "9443"})
    seen = {
        "inventory_hostname": "alpha",
        "hostvars": {"alpha": {"qumulo_api_host": "alpha.example.test"}, "beta": {}},
        "groups": {"all": ["alpha", "beta"]},
        "ansible_play_hosts_all": ["alpha", "beta"],
        "qumulo_api_host": address,
    }

    if refused:
        with pytest.raises(AnsibleFilterError) as refusal:
            connection_setting(seen, None, "api_port")
        assert str(refusal.value) == f"connection_setting: {shared('alpha', ['qumulo_api_port'], ['QUMULO_API_PORT'], 2)}"
    else:
        assert connection_setting(seen, None, "api_port") == 9443


@pytest.mark.parametrize(("option", "text", "expected"), [("api_port", "9443", 9443), ("validate_certs", "no", False)])
def test_a_setting_encrypted_in_place_is_converted_from_its_text_as_the_module_converts_it(option, text, expected):
    """The plugin hands the module a vaulted value's text, which the module converts; the filter gives the same."""
    assert connection_setting(ONE, vaulted(text), option) == expected
