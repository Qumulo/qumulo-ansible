# Copyright (c) 2026 Qumulo, Inc.
# GNU General Public License v3.0+ (see LICENSES/GPL-3.0-or-later.txt or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later
"""The action plugin that every module in the qumulo action group runs under: plugins/action/cluster_connection.py binds
QumuloAction as its ActionModule, and meta/runtime.yml routes each module of the group to it.

A task that names an inventory host in cluster connects with that host's qumulo_* variables: the plugin fills the
connection options from them, removes cluster, and runs the module. An option the host leaves unset is left out, so the
module reads it from its QUMULO_* environment variable or takes its default, apart from the address, without which the
host is refused, and the credential the host does not give beside one it gives, which is passed as "" so that the
environment's cannot make two. The environment fills a host's unset port, user, password, token, certificate setting
and UUID only in an inventory of one cluster, as Clusters counts them: with more, a host that leaves one of them to a
QUMULO_* variable that is exported, and that its connection would use, is refused. A task that names no cluster and gives no api_host
and no credential connects the same way with the play host's variables, the port, certificate settings, UUID and
timeouts it gives winning over theirs. A task that gives api_host runs its module with its options exactly as the task
and its module_defaults give them, as under ansible-core's generic action plugin. So does a task whose play host has
none of the variables, unless it belongs to one of this collection's roles: that task is refused, so that a role never
reaches the cluster the QUMULO_* environment variables name. An api_host given as null or "" is refused, and so is a
credential given without api_host where the play host's address would receive it.

Before any of that, a task that gives an option this collection removed is refused, as removed_options says.
"""

from __future__ import annotations

import itertools
import os
import re

from ansible import constants as C
from ansible.errors import AnsibleUndefinedVariable
from ansible.module_utils.common.text.converters import to_text
from ansible.module_utils.common.validation import check_type_bool, check_type_int, check_type_path
from ansible.plugins.action.normal import ActionModule as CoreAction
from ansible.plugins.loader import module_loader
from ansible.template import Templar
from ansible_collections.qumulo.cluster.plugins.module_utils.client import connection_argument_spec
from ansible_collections.qumulo.cluster.plugins.plugin_utils import removed_options
from jinja2.exceptions import TemplateAssertionError, TemplateSyntaxError

try:
    from ansible.errors import AnsibleValueOmittedError
except ImportError:  # before 2.19 a value that renders to omit comes back as the omit placeholder, which HostVariables reads
    AnsibleValueOmittedError = None
try:
    # From 2.19 a variable that renders to omit reaches a filter as this sentinel, which ansible-core does not export.
    from ansible._internal._templating._utils import Omit
except ImportError:
    Omit = None

# Each connection option the plugin fills, and the inventory variable that gives it.
VARIABLES = {
    "api_host": "qumulo_api_host",
    "api_port": "qumulo_api_port",
    "api_username": "qumulo_api_username",
    "api_password": "qumulo_api_password",
    "api_token": "qumulo_api_token",
    "validate_certs": "qumulo_validate_certs",
    "ca_path": "qumulo_ca_path",
    "expected_cluster_uuid": "qumulo_cluster_uuid",
}
# The only connection options a task may give beside cluster.
TIMEOUTS = frozenset({"request_timeout", "retry_timeout"})
CONNECTION = frozenset(VARIABLES) | TIMEOUTS
# The options that log in. A task that gives one without api_host may have another cluster's in mind, which the play
# host's address must not receive.
CREDENTIALS = frozenset({"api_username", "api_password", "api_token"})
COLLECTION = "qumulo.cluster"
# The name meta/runtime.yml routes every module of the action group to this plugin by.
ROUTED_HERE = f"{COLLECTION}.cluster_connection"


# The settings the QUMULO_* environment variables fill only in an inventory of one cluster, and each one's variable. The
# CA path and the timeouts are left to the environment in any inventory.
COVERED = ("api_port", "api_username", "api_password", "api_token", "validate_certs", "expected_cluster_uuid")
EXPORTED = {option: connection_argument_spec()[option]["fallback"][1][0] for option in COVERED}
# What the module takes for a covered setting nothing gives: its argument spec's default, and no credential and no UUID,
# which the module counts "" as.
NOT_FILLED = {
    **{option: connection_argument_spec()[option].get("default") for option in ("api_port", "api_username", "validate_certs")},
    **dict.fromkeys(("api_password", "api_token", "expected_cluster_uuid"), ""),
}


# The settings a role or playbook may work out as the module will use them, by setting(); never the address, which no
# environment variable gives a host the plugin fills, nor a password or token, whose value only the module needs.
SETTINGS = ("api_username", "api_port", "validate_certs", "ca_path", "expected_cluster_uuid")
# What 2.16 and 2.18 render a template that gives omit to, when it is read as a value.
OMIT_PLACEHOLDER = "__omit_place_holder__"


class Refused(Exception):
    """A task the plugin fails before its module runs. The message names hosts, variables and options, never a value."""


class HostVariables:
    """An inventory host's variables, each rendered when it is read."""

    def __init__(self, name, variables, render):
        self.name = name
        self._variables = variables
        self._render = render

    def __contains__(self, variable):
        return variable in self._variables

    def __getitem__(self, variable):
        return self._render(self._variables[variable])

    def omitted(self, value):
        """Whether value is the omit placeholder that 2.16 and 2.18 render omit to; later cores raise instead."""
        placeholder = self._variables.get("omit")
        return isinstance(placeholder, str) and isinstance(value, str) and value == placeholder


def connection(args, play_host, peer, role=None, *, clusters, environ=None):
    """The options to run the module with, or None to run it with the task's own options unchanged.

    play_host is the HostVariables of the host the play runs for; peer(name) gives another inventory host's, or None when
    no inventory host has that name. role is the full name of the collection's own role the task belongs to, or None.
    clusters is the inventory's Clusters, and environ the controller's environment, os.environ unless given.
    Raises Refused.
    """
    environ = os.environ if environ is None else environ
    # Where the plugin fills the connection, an option given as null or "" counts as not given, so every core reads it
    # alike: 2.16 renders "{{ none }}" as "" and later cores keep None.
    given = {name: value for name, value in args.items() if name not in CONNECTION or value not in (None, "")}
    if "cluster" not in given:
        # An api_host given as null or "" is an address that came out empty, as a header renders one for a host without
        # qumulo_api_host, and the play host's address must not stand in for it.
        if "api_host" in args and "api_host" not in given:
            raise Refused("api_host is empty: give the cluster's address, or leave api_host out to connect to the play host")
        # A task that gives api_host, as a play's module_defaults of its own does, keeps its options, and the module
        # reads the QUMULO_* environment variables for the rest.
        if "api_host" in given:
            return None
        if not any(variable in play_host for variable in VARIABLES.values()):
            # A role of this collection never connects to the cluster the QUMULO_* variables name: a play of your own
            # has no check of the address, and a playbook's check is a task, which --start-at-task skips, as does
            # --skip-tags always where the check is tagged always.
            if role is not None:
                raise Refused(
                    f"{play_host.name} has no qumulo_api_host: set it to the address of the cluster's REST API; the {role} role never"
                    " connects to the cluster that the QUMULO_* environment variables name"
                )
            # A task that a play gives itself, on a host with none of the variables, keeps its options too.
            return None
        credentials = sorted(set(given) & CREDENTIALS)
        if credentials:
            raise Refused(f"the task gives {', '.join(credentials)} without api_host; give api_host with them and the rest of the connection")
        return unshared(play_host.name, {**filled(play_host), **given}, environ, clusters)
    name = given.pop("cluster")
    if name in (None, ""):
        raise Refused("cluster is empty: name an inventory host, or leave cluster out")
    if not isinstance(name, str):
        raise Refused("cluster must name an inventory host, as a string")
    # A connection option beside cluster is what a play's module_defaults left over the task looks like, and the plugin
    # cannot tell it from one the task wrote. Refusing it keeps a task meant for one cluster from sending one host's
    # credentials to another's address, or another's credentials to it.
    extra = sorted(set(given) & CONNECTION - TIMEOUTS)
    if extra:
        raise Refused(
            f"cluster names {name}, so the task cannot also give {', '.join(extra)}; "
            "remove them, or the module_defaults for group/qumulo.cluster.qumulo that set them"
        )
    host = play_host if name == play_host.name else peer(name)
    if host is None:
        raise Refused(f"cluster {name} is not an inventory host")
    return unshared(name, {**filled(host), **given}, environ, clusters)


def filled(host):
    """The connection options host's variables give, leaving out each one they leave unset but for the other of a password
    and a token; refuses a host without an address, or a variable it cannot render.

    A render error is refused in the plugin's own words, and nothing of the error's text is kept: it can quote the
    variable's, which may be a password. The refusals for an undefined variable, a filter or test ansible-core does not
    have, a syntax error and a vaulted value read the same on every core; any other names the exception's class, which
    can differ by core and Python.
    """
    found = {}
    for option, variable in VARIABLES.items():
        if variable not in host:
            continue
        try:
            value = host[variable]
            # Comparing a vaulted value decrypts it on 2.16 to 2.18, so the comparison is inside the try.
            unset = host.omitted(value) or value in (None, "")
        except AnsibleUndefinedVariable:
            raise Refused(f"{host.name}'s {variable} names a variable that is not defined for {host.name}") from None
        # Any exception: 2.16 and 2.18 pass on a filter's own, whose text can quote the rendered value.
        except Exception as e:  # noqa: BLE001
            if AnsibleValueOmittedError is not None and isinstance(e, AnsibleValueOmittedError):
                continue
            raise Refused(f"{host.name}'s {variable} {unrendered(e)}") from None
        if not unset:
            found[option] = value
    if "api_host" not in found:
        raise Refused(f"{host.name} has no qumulo_api_host, so qumulo.cluster cannot connect to it")
    # The module counts "" as unset, and reads no environment variable for an option it is given.
    for given, other in (("api_password", "api_token"), ("api_token", "api_password")):
        if given in found and other not in found:
            found[other] = ""
    return found


def unshared(name, options, environ, clusters):
    """options, the connection of host name, as the QUMULO_* variables environ gives may fill it: in an inventory of one
    cluster each covered setting options leaves out stays out, for the module to read from its variable; in one of more,
    a setting left to a variable that is exported is refused, and one left to a variable exported empty is given the
    module's default, which keeps the variable from the module. The inventory is counted only when some covered
    variable is in environ for a setting options leaves out."""
    left = [option for option in COVERED if option not in options and EXPORTED[option] in environ]
    if not left or not clusters.more_than_one(filled=name, address=options.get("api_host")):
        return options
    # A token login never sends the user, so an exported one is not refused, only kept from the module.
    unused = {"api_username"} if options.get("api_token") else set()
    exported = [option for option in left if environ[EXPORTED[option]] and option not in unused]
    if exported:
        raise Refused(shared_refusal(name, exported, clusters.count(filled=name, address=options.get("api_host"))))
    return {**options, **{option: NOT_FILLED[option] for option in left}}


def shared_refusal(name, options, count):
    """Why host name cannot take options, covered settings it leaves unset, from their exported QUMULO_* variables in an
    inventory of count clusters, and what to set; it names the variables, never their values."""
    variables, exported = [VARIABLES[option] for option in options], [EXPORTED[option] for option in options]
    asked = requested(options)
    to_set = ("; " if any(" or " in item[0] for item in asked) else ", ").join(item[0] for item in asked)
    example = asked[0][1]
    return (
        f"{name} leaves {', '.join(variables)} unset and {', '.join(exported)} {'is' if len(exported) == 1 else 'are'} exported, but the"
        f" run can reach {count} clusters, and the QUMULO_* variables fill a host's connection only when it can reach one: set"
        f" {to_set} for {name}, from a vault or an environment variable of its own, such as"
        f" {VARIABLES[example]}: \"{{{{ lookup('env', '{own_variable(name, EXPORTED[example])}') }}}}\""
    )


def requested(options):
    """What a host that leaves options, covered settings, to their exported variables must set instead, in their order,
    each as (text, the option it names first). The module refuses a password beside a token, so a host that leaves both
    needs one of them; and a token login sends no user, so the user is asked for only beside the password."""
    token, password, user = ("api_token" in options), ("api_password" in options), ("api_username" in options)
    asked = []
    for option in options:
        if option == "api_username" and token or option == "api_token" and password:
            continue
        if option == "api_password" and token:
            if user:
                asked.append(("one of qumulo_api_token, or qumulo_api_username with qumulo_api_password", "api_token"))
            else:
                asked.append(("one of qumulo_api_password or qumulo_api_token", "api_password"))
        else:
            asked.append((VARIABLES[option], option))
    return asked


def own_variable(name, exported):
    """An environment variable of host name's own for exported, a QUMULO_* variable, as the refusal's example gives it:
    one that a shell can export, never a QUMULO_* one. Two hosts can get the same; it is only an example."""
    stem = re.sub(r"[^A-Za-z0-9]+", "_", name).strip("_").upper()
    own = f"{stem}_{exported.removeprefix('QUMULO_')}" if stem else exported.removeprefix("QUMULO_")
    return f"HOST_{own}" if not stem or stem[0].isdigit() or own.startswith("QUMULO_") else own


class Clusters:
    """The clusters a run can connect to: the hosts named in names, those of the inventory's all group, whose
    qumulo_api_host or qumulo_upgrade_api_host is set, as hostvars gives each, counted only as far as a question needs.
    Two hosts are two clusters, whatever their addresses. A host added during the run is in the all group, and --limit
    does not change it.

    hostvars shows no play, role or task variable. A filled host whose address in use is not one its hostvars show got
    it from one, which can give every host of the play an address, so then each of play_hosts, the play's hosts, counts
    too. upgrade.yml's play variable gives the host's own qumulo_upgrade_api_host, which hostvars shows."""

    def __init__(self, hostvars, names, play_hosts=(), filled=None, address=None):
        self._hostvars = hostvars
        self._names = list(names)
        self._play_hosts = list(play_hosts)
        self._filled = filled
        self._address = address

    def more_than_one(self, filled=None, address=None):
        """Whether more than one host has an address. filled, else the filled given when made, names the host being
        filled, if any, and address, else the address given when made, the address its connection uses, if known."""
        return self._counted(filled or self._filled, address or self._address, enough=2) > 1

    def count(self, filled=None, address=None):
        return self._counted(filled or self._filled, address or self._address)

    def _counted(self, filled, address, enough=None):
        found = 0
        for _cluster in self._members(filled, address):
            found += 1
            if enough is not None and found >= enough:
                break
        return found

    def _members(self, filled, address):
        """Each cluster once: the filled host first, with the play's hosts when its address in use is not one hostvars
        shows, then the inventory's hosts with an address."""
        seen = set()
        first = [] if filled is None else [filled] if self._shows(filled, address) else [*self._play_hosts, filled]
        for name in first:
            if name not in seen:
                seen.add(name)
                yield name
        for name in self._names:
            if name not in seen and self._has_address(name):
                seen.add(name)
                yield name

    def _shows(self, name, address):
        """Whether hostvars shows name's address: address, under qumulo_api_host or qumulo_upgrade_api_host, or, when
        address is not known, any address. One that does not render is not shown."""
        if address is None:
            return self._has_address(name)
        for variable in ("qumulo_api_host", "qumulo_upgrade_api_host"):
            try:
                variables = self._hostvars[name]
                if variable in variables and str(variables[variable]) == str(address):
                    return True
            except Exception:  # noqa: BLE001, S112 - an address that does not render is not the one in use
                continue
        return False

    def _has_address(self, name):
        try:
            variables = self._hostvars[name]
            return any(variable in variables and not unset(variables[variable]) for variable in ("qumulo_api_host", "qumulo_upgrade_api_host"))
        # An address that renders to omit is none. Any other that does not render is set, though its value is unknown,
        # and so counts: to count it out could let the environment fill a host in an inventory of two clusters.
        except Exception as e:  # noqa: BLE001
            return not (AnsibleValueOmittedError is not None and isinstance(e, AnsibleValueOmittedError))


def unset(value):
    """Whether a host's connection variable, as rendered, reads as unset: null, "" or omit, which filled() leaves out.
    Omit is the placeholder text on 2.16 and 2.18 and a sentinel from 2.19, found by its type where it cannot be
    imported."""
    if value is None or (Omit is not None and value is Omit) or type(value).__name__ == "_OmitType":
        return True
    return value == "" or (isinstance(value, str) and value.startswith(OMIT_PLACEHOLDER))


def setting(option, value, environ=None, *, clusters, host, token=None):
    """The value the module uses for option, one of SETTINGS, when the plugin fills the connection from host, whose
    variable for it renders to value, in an inventory whose Clusters is clusters: that value when it is set, else the
    option's QUMULO_* environment variable as unshared() lets it fill the host, else the module's default, each
    converted as the module's argument check converts it. Raises ValueError naming where a value the module would
    refuse came from, and, where the plugin refuses the host for that variable, with the plugin's refusal. token is the
    host's qumulo_api_token: a token login sends no user, so the plugin never refuses the user beside one."""
    environ = os.environ if environ is None else environ
    rules = connection_argument_spec()[option]
    variable = rules["fallback"][1][0]
    where = VARIABLES[option]
    if unset(value):
        if variable not in environ:
            return rules.get("default")
        if option in COVERED and clusters.more_than_one():
            if environ[variable] and not (option == "api_username" and not unset(token)):
                raise ValueError(shared_refusal(host, [option], clusters.count()))
            return rules.get("default")
        value, where = environ[variable], f"{variable}, read because the host leaves {VARIABLES[option]} unset,"
    # On 2.16 to 2.18 a value encrypted in place stays a vaulted object, which the checks below refuse by its type; the
    # module gets its text, which this converts as the module does.
    if getattr(value, "__ENCRYPTED__", False):
        value = to_text(value)
    try:
        value = {"int": check_type_int, "bool": check_type_bool, "path": check_type_path}.get(rules["type"], str)(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where} is not a value the module takes as {rules['type']}") from None
    # The client reads a blank UUID as no check.
    return (value.strip() or None) if option == "expected_cluster_uuid" else value


def uses_token(token, password, environ=None, *, clusters, host):
    """Whether the module logs in with a token when the plugin fills the connection from host, whose qumulo_api_token
    and qumulo_api_password render to token and password, in an inventory whose Clusters is clusters: the host's one
    credential keeps the environment's other out, and a host that gives neither leaves both to QUMULO_API_TOKEN and
    QUMULO_API_PASSWORD as unshared() lets them fill it. Raises ValueError with the plugin's refusal where the plugin
    refuses the host for them."""
    environ = os.environ if environ is None else environ
    if not unset(token):
        return True
    if not unset(password):
        return False
    credentials = [option for option in ("api_password", "api_token") if EXPORTED[option] in environ]
    if credentials and clusters.more_than_one():
        exported = [option for option in credentials if environ[EXPORTED[option]]]
        if exported:
            raise ValueError(shared_refusal(host, exported, clusters.count()))
        return False
    return bool(environ.get("QUMULO_API_TOKEN"))


def unrendered(error):
    """Why a variable did not render, from the classes of error and its causes, never from their text but for a jinja2
    assertion's, which is read only to tell a missing filter or test from another fault and is never shown."""
    chain = []
    while error is not None and error not in chain:
        chain.append(error)
        error = getattr(error, "orig_exc", None) or error.__cause__ or error.__context__
    # 2.16 and 2.18 report a filter or test they do not have as a syntax error caused by a KeyError; later cores as an
    # assertion error, which jinja2 also raises for other faults found as it compiles, such as a block defined twice.
    if any(isinstance(cause, TemplateAssertionError) and str(cause).startswith(("No filter named", "No test named")) for cause in chain) or any(
        isinstance(cause, TemplateSyntaxError) and isinstance(after, KeyError) for cause, after in itertools.pairwise(chain)
    ):
        return "uses a filter or test that ansible-core does not have"
    if any(isinstance(cause, TemplateSyntaxError) for cause in chain):
        return "is not a template ansible-core can render; write a literal value that holds {{, {% or {# as !unsafe"
    # AnsibleVaultError and AnsibleVaultFormatError on 2.16 and 2.18, UndecryptableVaultError later.
    if any("Vault" in type(cause).__name__ for cause in chain):
        return "could not be rendered: a vaulted value in it could not be decrypted"
    named = next((cause for cause in chain if not type(cause).__module__.startswith(("ansible", "jinja2"))), chain[0])
    return f"could not be rendered ({type(named).__name__})"


class QumuloAction(CoreAction):
    """ansible-core's own generic action plugin, which runs the task's module as on that core, given the connection of
    the inventory host that cluster names, or of the play host, as connection() decides."""

    _filled = None  # the module's options when connection() filled them; None runs it with the task's own

    # From 2.20, ansible-core finalizes a routed module's task arguments with the generic plugin's methods, not with
    # this class's, so overriding supports_raw_params or finalize_task_arg here would not take effect.

    def run(self, tmp=None, task_vars=None):
        module = self._module_routed_here()
        if module is None:
            return super().run(tmp, task_vars)
        # Before the connection is filled, so a task the module would refuse reads no host's variables.
        removed = removed_options.refusal(module, self._task.args)
        if removed is not None:
            return {"failed": True, "msg": removed}
        task_vars = task_vars or {}
        clusters = Clusters(
            task_vars.get("hostvars") or {}, (task_vars.get("groups") or {}).get("all", ()), play_hosts=task_vars.get("ansible_play_hosts_all") or ()
        )
        try:
            self._filled = connection(
                self._task.args, self._play_host(task_vars), lambda name: self._peer(task_vars, name), self._our_role(), clusters=clusters
            )
        except Refused as e:
            # Returned rather than raised: on 2.16 and 2.18 a raised AnsibleActionFail prints an exception banner above
            # its message, and its result carries a traceback. qumulo_connection_refused tells a role that reads a
            # cluster under ignore_errors that the task never reached a cluster, as a failed module's result cannot.
            return {"failed": True, "msg": str(e), "qumulo_connection_refused": True}
        return super().run(tmp, task_vars)

    def _execute_module(self, module_name=None, module_args=None, *args, **kwargs):
        # The generic plugin runs the task's own module with no module_args, so ActionBase reads the task's arguments;
        # the connection filled for the task takes their place, and None keeps them.
        if module_name is None and module_args is None:
            module_args = self._filled
        return super()._execute_module(module_name, module_args, *args, **kwargs)

    def _module_routed_here(self):
        """The full name of the task's module when it is one of this collection's that meta/runtime.yml routes to this
        plugin; None otherwise.

        ansible-core also runs this plugin for a task whose short name, cluster_connection, it resolves to another
        collection's module or a playbook's library/ module of that name. Such a module runs with its own options, and
        no host's connection variables are read for it.
        """
        module = module_loader.find_plugin_with_context(self._task.action, collection_list=self._task.collections)
        routed = bool(module.resolved) and (module.resolved_fqcn or "").startswith(f"{COLLECTION}.") and module.action_plugin == ROUTED_HERE
        return module.resolved_fqcn if routed else None

    def _our_role(self):
        """The full name of this collection's role the task belongs to, or None.

        ansible-core gives each task of a role the role, whether the role runs from a play's roles, include_role or
        import_role, and each task that an include_tasks or import_tasks inside the role runs, as it gives the
        ansible_collection_name variable. A role of the same name from another collection or a roles path is not ours.
        """
        role = self._task._role
        if role is None or role._role_collection != COLLECTION:
            return None
        return role.get_name()

    def _play_host(self, task_vars):
        """The play host's variables as the task sees them: inventory, play, role, block and include variables, facts and
        extra variables."""
        return HostVariables(task_vars.get("inventory_hostname"), task_vars, lambda value: self._templar.template(value, fail_on_undefined=True))

    def _peer(self, task_vars, name):
        """Another host's inventory and group variables, facts, include_vars and extra variables, rendered in that host's
        own variables, or None when no inventory host has that name. Its play and role variables are not among them,
        nor are hostvars and vars, which a variable of the play's own host may read."""
        hostvars = task_vars.get("hostvars") or {}
        # hostvars makes up a host for localhost or a loopback address that is not in the inventory, which the groups
        # do not list.
        if name not in hostvars or (name in C.LOCALHOST and name not in task_vars.get("groups", {}).get("all", ())):
            return None
        # raw_get and a Templar of the host's own variables, not hostvars[name][variable]: 2.16 and 2.18 hand back a
        # variable that names an undefined one unrendered instead of failing on it.
        variables = hostvars.raw_get(name)
        templar = Templar(loader=self._loader, variables=variables)
        return HostVariables(name, variables, lambda value: templar.template(value, fail_on_undefined=True))
