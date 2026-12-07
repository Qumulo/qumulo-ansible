# Copyright (c) 2026 Qumulo, Inc.
# SPDX-License-Identifier: MIT
from __future__ import annotations


class ModuleDocFragment:
    # The connection options of every qumulo.cluster module, as client.connection_argument_spec() defines them.
    DOCUMENTATION = r"""
options:
  api_host:
    description:
      - Address or name of the Qumulo cluster's REST API.
      - An IPv6 address is given bare, as V(fd00::5); the URL puts it in brackets.
      - If not set, the value of the E(QUMULO_API_HOST) environment variable is used.
    type: str
    required: true
  api_port:
    description:
      - TCP port of the REST API.
      - If not set, the value of the E(QUMULO_API_PORT) environment variable is used.
    type: int
    default: 8000
  api_username:
    description:
      - User that logs in with O(api_password).
      - If not set, the value of the E(QUMULO_API_USERNAME) environment variable is used.
    type: str
    default: admin
  api_password:
    description:
      - Password of O(api_username).
      - Set exactly one of O(api_password) and O(api_token). An empty string counts as unset.
      - If not set, the value of the E(QUMULO_API_PASSWORD) environment variable is used.
    type: str
  api_token:
    description:
      - An access token, sent in place of logging in.
      - An access token is bound to one cluster and does not survive a rebuild.
      - Set exactly one of O(api_password) and O(api_token). An empty string counts as unset.
      - If not set, the value of the E(QUMULO_API_TOKEN) environment variable is used.
    type: str
  validate_certs:
    description:
      - Verify the cluster's TLS certificate.
      - If not set, the value of the E(QUMULO_VALIDATE_CERTS) environment variable is used.
    type: bool
    default: true
  ca_path:
    description:
      - PEM file of the certificate authority that signed the cluster's certificate.
      - On Python 3.13 and later this must be a CA certificate, with basic constraints.
      - A bare self-signed leaf certificate cannot be pinned here on Python 3.13 and later; such a cluster is reached
        only with O(validate_certs=false).
      - If not set, the value of the E(QUMULO_CA_PATH) environment variable is used.
    type: path
  request_timeout:
    description:
      - Seconds to wait for one HTTP response.
      - If not set, the value of the E(QUMULO_REQUEST_TIMEOUT) environment variable is used.
    type: int
    default: 60
  retry_timeout:
    description:
      - Seconds to keep retrying a request that is safe to resend, after a lost connection or an HTTP 502, 503 or 504.
      - It bounds the whole request. The identity read and the login that a request makes first share it with the
        request itself, and each is still sent once when the time is used up.
      - If not set, the value of the E(QUMULO_RETRY_TIMEOUT) environment variable is used.
    type: int
    default: 300
  expected_cluster_uuid:
    description:
      - The UUID the cluster at O(api_host) must have.
      - Before the first credentials are sent, the module reads the cluster's UUID from C(GET /v1/node/state), which needs no login,
        and fails when it differs, so that no credentials are sent to the wrong cluster. On a mismatch the task fails with
        C(live_cluster_uuid) and C(expected_cluster_uuid) in its result.
      - A module given a password reads the UUID again before each later login, after a 401 or after a login that got no
        session token, and logs in only when it still matches.
      - An empty value disables this identity guard, and a module that logs in warns.
      - If not set, the value of the E(QUMULO_EXPECTED_CLUSTER_UUID) environment variable is used.
    type: str
  cluster:
    description:
      - The name of an inventory host. The task connects with that host's C(qumulo_*) variables.
      - The collection's action plugin reads it on the controller before the module runs. It fills the connection options
        from the host's variables, removes O(cluster), and runs the module, which never receives it. A module that
        receives it fails before it sends a request.
      - When O(cluster) names the play's own host (C(inventory_hostname)), the variables are the task's own, which are
        inventory, group, play, C(vars_files), role, block and include variables, facts set earlier with C(set_fact),
        and extra variables.
      - When it names any other host, the variables are that host's inventory and group variables, its facts, variables
        from C(include_vars), and the extra variables, rendered in that host's own variables. That host's play
        variables, C(vars_files), role variables and role defaults are not seen, nor are C(hostvars) and C(vars), so a
        variable of that host that reads either is refused as naming an undefined variable. A name that is not in the
        inventory is refused, C(localhost) included unless it is the play's own host.
      - C(qumulo_api_host) fills O(api_host), C(qumulo_api_port) fills O(api_port), C(qumulo_api_username) fills
        O(api_username), C(qumulo_api_password) fills O(api_password), C(qumulo_api_token) fills O(api_token),
        C(qumulo_validate_certs) fills O(validate_certs), C(qumulo_ca_path) fills O(ca_path) and C(qumulo_cluster_uuid)
        fills O(expected_cluster_uuid). The option of a variable that is missing, null, empty or renders to C(omit) is
        left out, so the module reads its C(QUMULO_*) environment variable, or takes its default, as for a task that does
        not give it, when the run can reach one cluster, one host whose C(qumulo_api_host) or
        C(qumulo_upgrade_api_host) is set, every host of the play counting too for a host whose address in use a play
        or task variable gives. With more than one,
        the controller's C(QUMULO_API_PORT), C(QUMULO_API_USERNAME), C(QUMULO_API_PASSWORD), C(QUMULO_API_TOKEN),
        C(QUMULO_VALIDATE_CERTS) and C(QUMULO_EXPECTED_CLUSTER_UUID) fill no host. A host that leaves one of those
        settings unset while its variable is exported, and its connection would use it, fails the task, a token login
        never using the user, and one whose variable is not exported, or is
        empty, takes the module's default. C(QUMULO_CA_PATH) and the timeouts apply in any inventory. A host that sets
        one of C(qumulo_api_password) and C(qumulo_api_token) gets the other as an empty value, which keeps its
        environment variable out. A host with no C(qumulo_api_host), or an empty one, fails the
        task; C(QUMULO_API_HOST) never stands in for it.
      - Of the connection options, only O(request_timeout) and O(retry_timeout) may be given beside O(cluster), whichever
        host it names. Any other connection option beside it fails the task, even when O(cluster) names the play's own
        host, and so does one that C(module_defaults) for C(group/qumulo.cluster.qumulo) adds. A connection option given
        as null or an empty string counts as not given.
      - No environment variable sets O(cluster). Every host of the inventory counts toward its clusters, whatever the
        play's hosts and C(--limit), a host added with C(add_host) included, and two hosts are two clusters whatever
        their addresses.
      - A task without O(cluster) that gives no O(api_host) takes the connection from the play host's own variables, as
        above, when that host has any of the C(qumulo_*) connection variables. An O(api_port), O(validate_certs),
        O(ca_path), O(expected_cluster_uuid), O(request_timeout) or O(retry_timeout) that the task gives, or that
        C(module_defaults) adds, wins over the host's. A task that gives O(api_username), O(api_password) or O(api_token)
        with a value fails instead, and an option given as null or an empty string counts as not given. A task that
        gives O(api_host) as null or an empty string fails whatever the play host has. Any other task without
        O(cluster), one that gives O(api_host) with a value or whose play host has none of those variables, runs with
        the options the task and its C(module_defaults) give, and the module reads the C(QUMULO_*) environment
        variables for the rest. A task of one of this collection's roles that gives neither O(cluster) nor
        O(api_host), on a play host with none of those variables, fails instead.
    type: str
    version_added: 0.2.0
"""
