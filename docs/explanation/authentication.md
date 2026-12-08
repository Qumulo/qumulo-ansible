<!--
Copyright (c) 2026 Qumulo, Inc.
SPDX-License-Identifier: MIT
-->

# Authentication, trust and secrets

This page explains how a module of the collection proves who it is to a cluster, what it checks about the cluster before
it does, and why the collection treats certificates and secrets the way it does.
It does not list the connection variables or give steps. The variables are in [Inventory variables](../reference/variables.md#connection),
and the steps are in the pages linked at the end.

A module sends its password only to a cluster it has identified, and the identity guard is how it identifies one.
A module sends a credential only over a connection it has verified, unless you turn verification off for a stated reason.
A secret lives outside the inventory's plain text, in the places that can keep it.

## How a module connects

Every module that talks to a cluster takes the same connection options, which a shared documentation fragment
([`plugins/doc_fragments/connection.py`](../../plugins/doc_fragments/connection.py)) defines once.
The modules run on the controller and call the cluster's REST API ([Architecture of the collection](architecture.md) explains why), so the
options describe one HTTPS connection: `api_host`, `api_port`, a login (`api_username` with `api_password`, or `api_token`),
`validate_certs`, `ca_path`, two timeouts, and `expected_cluster_uuid`.

In a playbook of the collection the options come from the inventory.
A task that names no `cluster` and gives no `api_host` takes each option from a `qumulo_*` variable of the play host, so
that no task repeats them and no play needs a `module_defaults` header
([when it does](../reference/variables.md#a-task-that-names-no-cluster)).
Where a task gives `api_host`, or the play host has none of the variables, a module reads each option's `QUMULO_*`
environment variable when the task leaves the option out.
Where the plugin fills the connection, it gives the module each setting the host sets and leaves out each one the host
leaves unset, so the module reads that one from its `QUMULO_*` environment variable, or takes its default, as it does
for any option a task leaves out, when the inventory holds one cluster ([One cluster or several](#one-cluster-or-several)).
The address is the exception: a host the plugin fills needs `qumulo_api_host`, and `QUMULO_API_HOST` never stands in.
The two sources do not mix for one option, and a module never replaces an option it is given, empty or not, with its
environment variable.
Of the password and the token, a host that sets one gets the other as an empty string, which keeps the environment's
out, so a password and a token never meet from the two sources.
This is why the client counts an empty password or token as unset.
The plugin reads the environment only to decide whether to refuse a host, or to give the module a default in its
place; the module reads the values.
Where a result holds the module's invocation, it holds the settings the module read there as it holds given ones; which
results hold it, and whether the password and the token are masked there, depends on the ansible-core version
([What the host's variables give](../reference/variables.md#what-the-hosts-variables-give)).
A task that gives `cluster` takes the connection from the named inventory host's variables in the same way
([The `cluster` option](../reference/variables.md#the-cluster-option)).
A task of one of the collection's roles that names no `cluster` and gives no `api_host` is refused on a play host with
none of the variables, so a role never connects to the cluster the environment names, even in a run that skips a
playbook's own check of the address.

A module given a password logs in once per run, with `POST /v1/session/login`, and sends the session token it gets with
each later request.
A module given an access token sends that token instead and never logs in.
Sessions expire, so when the cluster answers 401 to a request, a module that logged in with a password logs in again
and sends that request once more, after the identity guard has read the cluster's UUID again
([the identity guard](#the-identity-guard)).
A module that was given an access token cannot do that, because a token is not renewed by logging in, and it fails on
the first 401.

The identity check and the login that a request makes first count against the request's own `retry_timeout`, whose
description in the connection options says which requests are resent and for how long.
A write that may already have been applied is not resent after a lost connection, which
[Maybe applied](state-management.md#maybe-applied) explains.

### One cluster or several

The `QUMULO_*` environment variables describe one cluster: one address, one password, one expected UUID.
An inventory of one cluster can lean on them, and an inventory of several cannot without sending one cluster's password
to another, or guarding every cluster against one UUID.
So the plugin lets them fill a host's unset port, user, password, token, certificate setting and expected UUID only when
the run can reach one cluster. The clusters are the inventory's hosts whose `qumulo_api_host` or
`qumulo_upgrade_api_host` is set, together with every host of the play when the address in use for the host being
filled is not one those show, as one a play, role, block or task variable gives, each host counted once.
With several, a host that leaves one of those settings unset while its variable is exported is refused before its
module runs, and the refusal names the host and the variables, never a value.
The inventory's hosts count whatever the play and `--limit` name, so a run cannot widen what one exported value
reaches by naming fewer hosts.

An inventory of one cluster, `edge01`, can give only its address, with the password exported for the run:

```yaml
# host_vars/edge01.yml
qumulo_api_host: edge01.example.test
```

An inventory of a hub and an edge gives each host its own password, from a vault or an environment variable of its own:

```yaml
# host_vars/hub01.yml
qumulo_api_host: hub01.example.test
qumulo_api_password: "{{ vault_hub01_password }}"
```

```yaml
# host_vars/edge01.yml
qumulo_api_host: edge01.example.test
qumulo_api_password: "{{ lookup('ansible.builtin.env', 'EDGE01_PASSWORD') }}"
```

With one cluster, nothing is shared: the environment reaches that cluster's host alone.
A shared value is still possible, written where a reader of the inventory sees it, as
`qumulo_api_password: "{{ lookup('ansible.builtin.env', 'QUMULO_API_PASSWORD') }}"` in `group_vars/all`.
`QUMULO_CA_PATH` and the two timeouts are not covered: a CA bundle names whom to trust, not what to send, and one bundle
can hold every cluster's CA.
[One cluster or several](../reference/variables.md#one-cluster-or-several) gives the whole rule and its message.

## Password or token

A module needs a login, and exactly one of `api_password` and `api_token` supplies it.
The client refuses to start when both are set or neither is, and says so before it sends anything.

An access token is bound to one cluster and does not survive a rebuild (G-TOKEN in the
[gaps register](../reference/gaps.md)).
A rebuilt edge is a new cluster, so a token that worked on the old edge is dead on the new one, and the module's error
for a rejected token says so.
The edge rebuild's pre-flight check treats any access token on the old edge as state the replay cannot create again, and
refuses to go on until you acknowledge it.
A password has no such tie: the replay connects to a newly formed edge as `admin`, with the password the edge forms with
and no token.
That is why the collection recommends a password for an edge.

## The identity guard

A module asks the cluster at `api_host` which cluster it is before it first sends a credential, and a module given a
password asks again before each later login, whether a 401 or a login that got no session token sent it to log in
again.
`GET /v1/node/state` answers without a login, and reports the cluster's UUID.
The module compares that UUID, ignoring case, with `expected_cluster_uuid`, which the connection fills from the host's `qumulo_cluster_uuid`, or, for a host without one, from `QUMULO_EXPECTED_CLUSTER_UUID` when that is exported and the inventory holds one cluster.
When they differ, the module stops with a message that names both UUIDs and says that no credentials were sent, or,
once a login has been tried, that the password was not sent again.
A node that is not yet part of a cluster reports an empty UUID, which never matches, and the message calls it
`UNCONFIGURED`.

The UUID is read before the login for this reason.
An address can come to answer for a different cluster than the one you wrote down, for example when a rebuilt edge takes
the old edge's address or a name is repointed.
A module that logged in first would send the `admin` password to a cluster it was never meant to configure, and
could then change that cluster.
Reading the identity first turns every such mistake into a failure that has sent nothing.

`network_config` moves its connection to `api_host_after` after it writes a network document that differs from the
cluster's. With `expected_cluster_uuid` set, the first request at the new address reads the node state there before any
token goes there, whether an access token or the session token of the login made at `api_host`, and a mismatch stops the
task with the same message and sends nothing. Without `expected_cluster_uuid` nothing is read.

The address can also change hands in the middle of a task, such as the wait of an upgrade, which runs for a long time.
A request there can be answered with a 401, because the session expired or because another cluster now answers, and a
module that logged in again would send the password to whatever answers now.
A wait in a module also polls past a login that failed, such as one that got no answer or that a gateway or a starting
node answered with a 404 or a 5xx, and logs in again perhaps minutes later.
So the module reads the UUID again before each such login.
One read covers the login the module starts: when the client resends that login after a lost connection or a 502, 503
or 504, until `retry_timeout` runs out, it does not read the UUID again.
When the UUID still matches, the module logs in and goes on.
When it differs, the module stops.
When the read fails, the request fails without a login.
When the cluster did not answer the read, or answered it with any HTTP status but 401, 403 or 407, such as a gateway's
404 while a node restarts, the read is taken for a cluster that is not ready, before the first login as before a later one.
A wait in the module polls on, and a module that is not waiting fails on it.
Qumulo Core serves the read without a login and never answers it 401, 403 or 407, even while a node restarts.
Those come from a reverse proxy or a load balancer at `api_host` that wants its own authentication, which polling
cannot clear, so the read fails with that status, and a wait ends on it ([What a wait polls past](#what-a-wait-polls-past)).
A read that got no answer carries `cluster_unanswered`, and a read the client takes for a cluster that is not ready carries `cluster_not_ready`;
no read carries both. [Return values](../reference/README.md#return-values) lists the keys.
[Why a failover goes on without the source](replication.md#why-a-failover-goes-on-without-the-source) says what the
replication failover takes for a source that is gone.
After a 401 the session token has already reached whatever answered it, and only the password is held back.

The login and the identity read are not the only requests a 404 can answer this way.
Qumulo Core names an error class in every 404 of its own, the one for a missing object and the one for a route its
release lacks (`http_not_found_error`) alike, so a 404 with no class is not Core's answer.
It is a gateway's page while a node restarts, or the answer of another server at `api_host`.
For every request the client takes such a 404 for a cluster that is not ready.
[Troubleshooting](../reference/troubleshooting.md#connecting) gives the message, and
[Return values](../reference/README.md#return-values) the result's keys.
A wait in the module polls past it, as it does past a 5xx.
Outside a wait the task fails, and nothing reads that 404 as the object being missing or the route being absent: a
resource module does not create an object that exists, a delete does not report the object as already gone, and an info
subset fails instead of being listed as unavailable, so a run during a restart fails where it used to report the subset
missing, and a rerun once the node is back clears it.
Every rule that reads a 404 as a missing object, or as a route the release lacks, still applies to Qumulo Core's own
404, which always carries a class.

The node-state read, which a request sends with no login, is read the same way.
The waits that read it poll past such a 404 until their timeout: step 1's wait for a reboot under way in the
`cluster_upgrade` role, which ends at `cluster_upgrade_reboot_timeout`, and the waits of `cluster_guard` with `wait`, of
`unprotected_edge_create` with `wait` and of `capacity_clamp` after its write, which end at `wait_timeout`.
A host that is not a Qumulo cluster, such as a web server at a wrong `api_host`, answers the same way, and nothing in
the answer tells it from a gateway in front of a restarting node.
Those waits therefore poll it until their timeout too, and the message they end with quotes the 404, which names
`api_host`.
A module that is not waiting still fails at once.
A wait that runs out says what it last polled past: `not ready` for a failure with `cluster_not_ready` or a 5xx status,
and `unreachable` or `not answering` when nothing answered ([Return values](../reference/README.md#return-values) lists
the keys).

A 2xx answer whose body is not JSON is read the same way when the module asked for JSON.
Qumulo Core answers every route the collection reads as JSON with JSON, and the one text route is asked for as text, so
such an answer is not Core's either.
It is a cluster that is not ready, whatever request it answers, the identity read and the login included, and a wait
polls past it.
The message does not quote the body, as a page can be long and a login's answer could hold a secret;
[Troubleshooting](../reference/troubleshooting.md#connecting) gives it, and
[Return values](../reference/README.md#return-values) the result's keys.

The guard catches a mistaken target, an address or a name that now answers for another cluster.
It does not authenticate the cluster: TLS verification is what stops an impostor.
The read and the login are separate HTTPS requests on separate connections, so a match does not prove that the login
reaches the machine that answered the read.
[TLS](#tls) says what that verification covers.

An empty `expected_cluster_uuid` switches the guard off.
A module that goes on to log in then warns that the identity guard is disabled, on every run, and says that credentials
and a login again after a 401 go to whatever cluster answers.
The guard has no consent flag; the only way past it is to change or, for a single task, empty the expected UUID.
`cluster_guard` itself refuses an empty expected UUID, and the baseline runs it before its first request to the
cluster, so the baseline does not run against a host with no `qumulo_cluster_uuid` unless `QUMULO_EXPECTED_CLUSTER_UUID`
is exported in an inventory of one cluster, which then gives the expected UUID; only a module run on its own warns and
goes on.
[Refusals and guards](refusals-and-guards.md) explains why no consent lifts it.
The UUID is an inventory fact that you, the Terraform plugin or a capture supply; the roles that match clusters by UUID,
for a portal, replication and the rebuild, read it from the inventory alone.
A rebuilt edge has a new UUID, so the guard stops a play that still names the old one, and the rebuild report gives the
patch to apply.
The rebuild checks the old edge's UUID during its pre-destroy phase and the new edge's after formation.

[`cluster_guard`](../../plugins/modules/cluster_guard.py) is the one module whose job is the guard.
Every module checks the UUID, but the other modules do not wait for the cluster to be ready, and a cluster that has just
started can answer its node state before it can serve a login.
`cluster_guard` in its default mode checks the UUID, and then waits until the node is `ACTIVE`, a login succeeds and the
root directory's attributes can be read, so that the tasks after it do not race the cluster's start.
A UUID that differs fails at once, and the module does not wait for a cluster it should not be talking to.
It reads only, and never reports a change.
With `wait: false` it checks the UUID once and logs in to nothing.

### What a wait polls past

A wait reads the cluster again and again, and the result's keys tell a failed read that polling can clear from one it cannot.
A read that got no answer (`cluster_unanswered: true`), a read the client took for a cluster that is not ready
(`cluster_not_ready: true`) and a read answered with a 5xx status are one more poll: the cluster is down, or a node is
restarting behind a gateway, or the controller's resolver failed for now, and the next read may succeed.
Any other failed read ends the wait at once with that read's own message, because polling does not change it: a 401, a
403 to the request, a 401, 403 or 407 to the identity read, the identity guard's finding another cluster at the address,
a certificate that does not verify, a name that does not resolve for good, or an answer to the node-state read that is
not a node state.
The [`qumulo.cluster.polled_past`](../../plugins/test/polled_past.yml) test says this of a registered result, and every wait of a role that tests a failed
read uses it, so the rule has this one statement and the test's own documentation.
A module's own wait that polled to its timeout says what it last polled past, as above.
`replication_failover` takes a source as down by a narrower rule, which [Why a failover goes on without the
source](replication.md#why-a-failover-goes-on-without-the-source) gives; a read with `cluster_not_ready` meets it only
when its `status` is 502, 503 or 504.

The waits of the roles follow this rule, so a run that cannot recover ends with the read's message instead of at the
wait's timeout, and one that can recover is not ended early by a gateway's 404:

- step 1 of the `cluster_upgrade` role, which waits out a reboot and then the upgrade's preflight, and the peer waits of
  its steps 6 and 8;
- the waits of the `portal_pair` role for the spoke, in a pairing and in a decommission's drain;
- the wait of the `replication_pair` role for the source's record after the authorize, and the polls and rounds of its
  restore;
- the polls by id and the failback's wait for the recovery points in the `replication_failover` role.

What a read that ended its wait does differs by wait.
The peer wait of the upgrade reports it and never fails the hop, a restore's poll fails that relationship, a restore's
round read fails the edge, and each of the other waits fails its task with the read's message.
In a looped poll, the failover's polls by id and the restore's polls, a refused read ends only its own poll at once; the
step's other polls go on to their end before the step fails.

A wait that ran to its timeout on reads it polled past says so, with the last such read's failure, where one that ended
on a refused read gives that read's message alone.
[Troubleshooting](../reference/troubleshooting.md) lists the messages of each wait.

### How long a role's wait takes

Each read of a role's wait is sent once, with `retry_timeout: 0`, so the wait's own retries and delay set its timing, as
the waits inside the modules do, and a read does not also retry for `retry_timeout` (300 seconds by default) at each
poll.
A poll whose connection hangs still takes up to `request_timeout`, 60 seconds by default.
Every wait of the roles also ends by the clock, so a poll that hangs cannot stretch it past a fixed bound.
Four end once their timeout has passed since they started: the `portal_pair` waits for the spoke, after the accept and
in a decommission's drain, the peer wait of the `cluster_upgrade` role's steps 6 and 8, and the restore's round read.
They take at most the timeout plus one delay and the poll after it, which takes up to one `request_timeout` when its connection hangs.
The peer wait's timeout is one `cluster_upgrade_peer_timeout` for each batch of `forks` up to the host's own, as below.
The other six poll until their retries run out, which the role takes from the timeout and the delay, rounded up to a
whole delay: step 1's two waits, the `replication_pair` wait for the source's record, the restore's polls by id, the
failover's polls by id and the failback's wait for the recovery points.
Each poll runs the module once, which takes about a second when the cluster answers, so these six take their timeout
plus the time their polls take.
Their clock gives each poll its delay and 10 seconds more, so it ends no wait whose polls answer within 10 seconds
sooner than its retries would, and a poll whose connection hangs cannot stretch the wait past it.
Step 1's reboot wait, for example, with `cluster_upgrade_reboot_timeout` at 43200 seconds and a delay of 30, makes at
most 1440 retries and ends within 16 hours (1440 times 40 seconds), plus one delay and the poll after it.
Step 1's two waits, the `replication_pair` wait for the source's record and its restore's polls by id, the
`replication_failover` polls by id and the failback's wait for the recovery points, and the upgrade's peer wait, start
their clock for every host at once, while a host past the first batch of `forks` waits for a fork, so each host's
clock is one clock for each batch up to its own, and the step takes up to one clock for each batch.
The peer wait counts its batches among the hosts that read portals, and its clock is one
`cluster_upgrade_peer_timeout` for each.
A host in a later batch gets its fork only when a wait ahead of it ends, so it keeps the whole timeout once its turn
comes: the waits that count their retries from the start fact take off the clocks of the batches ahead, and the peer
wait's retries begin with the host's own wait.
A host in the first batch gets one clock.
These waits only read, so they run as wide as `forks` under any `throttle` a caller's play puts around the role.
In the failover's polls by id and the restore's polls, which read one record after another, each record still makes
its one read once the clock has passed.
Each role's page names the variable that sets each wait's timeout.

## TLS

The REST API is served over HTTPS, and a module verifies the certificate by default (`validate_certs: true`).
It verifies against the file `ca_path` names, or against the controller's trust store when `ca_path` is unset.
`ca_path` is the CA that signed the cluster's certificate, not the certificate itself.
That distinction matters on Python 3.13 and later, which verify certificates strictly: a self-signed certificate used as
the trust anchor must itself be a certificate authority, with `basicConstraints CA:TRUE`.
A bare self-signed leaf certificate cannot be pinned through `ca_path` there, and only `validate_certs: false`
accepts one.
`ssl_certificate` warns when the certificate it installs is self-signed and not a CA, since it could not then be pinned.
When verification fails, the error says to set `ca_path` to the cluster's CA, or to set `validate_certs: false` for a lab
cluster.

Turning verification off is a decision about what is on the wire.
With it off, the admin password, the token and every secret a task sends can be read by anyone who can sit on the path,
and the identity guard's UUID is no more trustworthy than the connection it came over.
The collection treats it as acceptable only for a lab cluster, for the run that installs a certificate on an edge that
still serves its factory certificate, and for a rebuild's replay, below.

### The factory certificate

A newly formed or rebuilt edge serves a factory certificate, a bare self-signed leaf, and no CA can verify it
([G-FACTORY-TLS](../reference/gaps.md)).
On Python 3.13 and later even a CA file holding that leaf is refused as a trust anchor.
So the first run against such an edge cannot verify, and the collection gives that run a narrow way through instead
of an instruction to disable verification for good.

You declare the certificate the edge should serve in `qumulo_ssl`, with `ca_path_after` naming the CA that signed it.
[Manage certificates](../how-to/manage-certificates.md#replace-the-factory-certificate) installs it in a run of its own
that changes nothing else, and applies the baseline afterwards with verification on.
The reason is the password.
A baseline run that starts with `qumulo_validate_certs: false` sends the `admin` password over unverified TLS for every
step before the certificate step: the guard, network, DNS, time, name, file-system and web UI steps listed below.
Installing the certificate first confines the unverified connection to a run that sends no other setting.

The role can also switch inside one run, and the edge_rebuild replay uses that, because a replay connects to the edge
it has just rebuilt, which serves its factory certificate, within the run that rebuilt it.
The replay starts with `qumulo_validate_certs: false`.
The baseline's certificate step installs the declared certificate, and then sets `qumulo_ca_path` to `ca_path_after` and
`qumulo_validate_certs` to `true`, for the rest of the run.
It sets them as facts under their inventory names, because each task that follows reads those variables.
Every later step, including those that send passwords such as an Active Directory join, therefore goes over verified TLS.
In a check run that would change the certificate, the old certificate is still served, so the step leaves the switch alone.
Verification is off only for the steps before the certificate step, and it comes back by itself.
The facts last for the run only.
Afterwards the inventory has to say what the run switched to: remove the `qumulo_validate_certs: false`, and set
`qumulo_ca_path` to the CA in `ca_path_after`, or the next run starts unverified again, or fails to verify.
A `qumulo_validate_certs: false` left in `host_vars` keeps the guard, network, DNS, time, name, file-system and web UI
steps unverified on every later run, and after a renewal from another CA a `qumulo_ca_path` that still names the old CA
fails the next run at its first step.

When verification is on, [`ssl_certificate`](../../plugins/modules/ssl_certificate.py) checks before it installs, by
serving the new chain to itself on the controller, that the chain verifies against `ca_path` for `api_host`, and refuses
one that does not unless `allow_management_disruption` is set.
The certificate step sets that option whenever `qumulo_ssl.ca_path_after` is declared, because that step is the switch.
A certificate that later tasks cannot verify would cut the play off from the cluster it just configured, and the module
declines to cause that unannounced.
The same applies to a renewal signed by a different CA, where `ca_path_after` names the new CA.

### Why not `-e qumulo_validate_certs=false`

`-e qumulo_validate_certs=false` does not have the same effect.
An extra variable applies to every host of the play, and the baseline reads a portal's hub connection from the hub's
variables, so the hub is then unverified too.
An exported `QUMULO_VALIDATE_CERTS=false` does not reach the hub: an inventory with a hub holds two clusters, so the
plugin refuses a host that leaves `qumulo_validate_certs` to it.
An extra variable also outranks the facts a run sets, so the certificate step cannot turn verification back on.
Every password the run sends after the certificate, the domain join's among them, would go over unverified TLS.
[Inventory variables](../reference/variables.md#precedence) gives the precedence rule that causes this.

The edge rebuild gets the same effect without that risk.
With `edge_rebuild_validate_factory_certs: false` in the new edge's `host_vars`, the replay switches verification off
for that one host.
The hub stays verified throughout, and the certificate step turns verification back on for the edge with
`qumulo_ssl.ca_path_after`.
The option exists beside the global switch because it is scoped to one cluster and ends at a known step.
[Rebuild an unprotected edge](../how-to/edge-rebuild.md) gives the steps.

### Why a certificate is compared by probing it

The cluster has no call that returns the certificate it serves or its private key ([G-SSL-READBACK](../reference/gaps.md)), so
`ssl_certificate` cannot read what is installed and compare it with what you declared.
It connects to each address in `probe` instead, and compares the certificate that address serves with the first
certificate of the chain you declared.
That probe stands in for a read-back.
The module never compares keys, and does not need to: the cluster refuses a key that does not match its certificate,
so a served certificate that matches the declared one means its key is installed.
With no `probe`, the module compares only `api_host` on `api_port`.
An address it does not probe is not compared, so a node or port left out can keep serving the old certificate unnoticed.

After installing, the module waits until every probed address serves the new certificate, because the cluster takes a moment
to reload it.
A task that followed straight away could otherwise run against the old certificate.
[Manage the cluster's TLS certificate](../how-to/manage-certificates.md#renew-the-certificate) shows how to declare, replace
and renew one.

## Where secrets live

The collection never needs a secret in plain text in the project.
The secrets an inventory holds are the cluster passwords and tokens, the certificate key, local user passwords, the
Active Directory join password, the keytab of a standalone Kerberos KDC, the license document and the Nexus
credentials.
[Keep secrets out of the inventory](../how-to/store-secrets.md) shows how to encrypt each with Ansible Vault or look it up
when a run starts.
[The join account](identity.md#the-join-account) says why the account in `qumulo_ad.join_user` should hold only the
rights a join and a leave need.
A capture writes no secret either. It reads one: the `kerberos` area reads the keytab's keys with its entries, to name
the principals, registers them for masking and never writes them. It names each secret the inventory must supply, in
comments in the file it writes ([What capture and clone read and write](../reference/capture-and-clone.md)), and it does
not write the connection variables into the file.

The modules mark each secret option `no_log`, among them `api_password`, `api_token`, a local user's `password`, the
certificate's `private_key`, the license document's `license_key`, the Active Directory `join_password`, the Kerberos
`keytab` (the keytab file in base64), a Nexus `join_key` and the Nexus API token, an unprotected edge's
`admin_password`, a snapshot lock's `private_key` and an upgrade's `image_secret`.
Ansible therefore does not print them in task output or in logs.
`kerberos_keytab` goes further, because the cluster returns the keys of the keytab it holds, as base64: no result, diff
or message carries a key, the module compares keys through one digest, and it registers each key with
`register_secret`, where ansible-core provides it, so that Ansible masks it too.
Where ansible-core provides `register_secret`, the client also registers the session token a login returns, so that
Ansible masks it too.
A URL that an error message quotes has its query string and user information replaced before the message is shown.

The Terraform inventory plugin applies the same rule to its input.
A cluster's admin password is never in the Terraform output the plugin reads.
The output gives a `password_ref`, the type and id of the place that holds the password, and `group_vars` resolve it with
a lookup into `qumulo_api_password`.
The plugin refuses a field whose name looks like a secret, such as `password` or `api_token`, and reads, caches and shows
none of its value, so a secret put into the output under a name such as `password` is refused, and its value never
reaches a variable, the cache or a message.
The output carries no secret, so it need not be marked `sensitive` in Terraform.
[Use a Terraform root's output as the inventory](../how-to/terraform.md) has the lookup for each store.

## Passwords the cluster does not show back

The cluster never returns a local user's password, so the collection cannot tell whether the stored one matches the one
you declare ([G-PASSWORD](../reference/gaps.md)), so the collection sends one only when `update_password` says to.
[Comparing in the form the cluster reads back](state-management.md#comparing-in-the-form-the-cluster-reads-back)
explains how this follows from the way modules compare, and gives the `on_create` and `always` behaviour.

The `admin` password carries one more consequence.
The server applies it to the console and SSH password of every node as well as to the REST API ([G-ADMIN-OS](../reference/gaps.md)).
Changing it is a change to how people log in to the machines, not only to a setting.
`local_user` therefore refuses to change `admin`'s password unless `allow_admin_password_change` is set.
When the change is to the password the task itself connects with, later tasks must connect with the new one, and
`allow_management_disruption` says that you know this.
The module reports `connection_password_changed` so that a play can switch to the new password for the rest of its run.
[`playbooks/admin_password_rotate.yml`](../../playbooks/admin_password_rotate.yml) does this.
Because a password cannot be read back, it first tries to log in with the new password: a login that works means the
password is already rotated, so a second run changes nothing.
[Rotate the admin password](../how-to/rotate-admin-password.md) gives the steps.

## Access tokens the collection makes

[`access_token`](../../plugins/modules/access_token.py) makes, keeps, rotates and revokes the access tokens of a user.
The cluster returns a token's bearer, the string that logs in, only in its answer to the request that makes the token,
so the collection can never read one back ([G-TOKEN](../reference/gaps.md)).
The cluster also stores no name for a token, so the module manages a user's tokens as one set, and a user holds at most
two, expired ones counted.

### Where the bearer appears

The module puts the bearer in two places, both in the run that made the token: in `bearer_token` of the task's result,
also when a later step of that run fails, and in `access-token-<user>-<id>.yml` in `secret_destination`, a file readable only by its owner in a directory readable
only by its owner.
No diff, note, warning or message holds it, and the module quotes none of the cluster's answers to the create.
`identity_info` lists every token with its user, creator, id, times and `enabled`, and never a bearer, because the
cluster's list route returns none.
Where ansible-core provides `register_secret`, the module also registers the bearer so that Ansible masks it.

### Why both `no_log` and a file are required

The two protect against different losses.
Without `no_log`, Ansible prints the task's result, bearer included, to the terminal and to every log and callback.
Without a file, the bearer exists only in that task's result, and a play that fails before it stores the result has lost
the bearer for good: the cluster will not show it again, and a rotation has deleted the old token by then.
The module therefore refuses to make a token in a task without `no_log`, or without `secret_destination`, before it
writes anything, in check mode too.
It also makes the directory, or makes the one there private, and writes and removes a probe file in it before it makes
the token.

`no_log` hides a task's result, its notes and diff included, and keeps its warnings; when the task fails, ansible-core
still prints its `msg`, so a refusal is on screen.
The module reports a token that is expired, and stays so, as a warning, because a note would be hidden.

### Why a rotation makes the new token before it deletes the old

With `state: rotated`, the module makes the new token, writes its bearer to the file, confirms the token in a listing,
and only then deletes the tokens the user held before.
The order protects two things.
It protects the play's own connection, because the token the play connects with is deleted last, and nothing is sent
after it.
It also protects the user's tokens when a step fails: until the new token is stored and confirmed no old token is
touched, and a failure after that keeps the old tokens not yet deleted.
Such a failure can leave the user with two tokens, and the module has no way to delete only the old one.
The failed result still carries `access_token_id`, `secret_file` and `bearer_token`, and the message, which the module
also gives as a warning, names the new token, its file and the old tokens it kept, and says how to delete an old token
by its id outside the collection, with `qq auth_delete_access_token` or `DELETE /v1/auth/access-tokens/{id}`
([G-TOKEN](../reference/gaps.md)).
A user who already holds two tokens has no room for a third, so a rotation is refused before any write.
The message names each token, marks the one the task connects with, and gives the same delete-by-id way out, or
`state: absent` then `state: present` to replace both.
A rotation with `enabled: false` is refused when the token the task connects with is among the old ones, because the
play would be left with no token to connect with.

The order does not protect the token's other consumers.
The old tokens are deleted at the end of the same task, so every other holder of the user's token loses access until it
holds the new bearer, the same gap an S3 key's replacement leaves ([G-S3-ROTATE](../reference/gaps.md)).
That is why each consumer should have a user of its own: one user's tokens are one set, and a rotation for one consumer
cuts off the rest.
A token holds the roles of its user, so the token of a member of Administrators is a full administrator's credential,
and its file deserves the care an admin password gets.

### The token the play connects with

A task that connects with `api_token` asks the cluster which token that is, with `GET /v1/session/who-am-i`, whose
`access_token_id` names it.
A task that would delete that token, disable it, or give it an expiration less than an hour after the controller's
clock is refused, unless it sets `allow_management_disruption`.
The hour covers the rest of the play, and a controller whose clock is behind the cluster's.
With the option set, the module sends the write that deletes, disables or expires that token after its other writes,
and nothing after it, and reports `connection_token_changed` when it deleted the token.
The play must connect with the new `bearer_token` from then on.
A token that the task disabled or expired is not reported there; `access_tokens` in the result shows its `enabled` and
`expiration_time`.
[Rotate the access token a host connects with](../how-to/rotate-access-token.md)
gives the play.
The admin password has the same rule, which [above](#passwords-the-cluster-does-not-show-back) describes.

### Files that stay, and a rebuild

The module removes no file of a token it kept.
The file of a token that a later task deletes stays, with a bearer that no longer works, and the newest file of a user
holds the bearer of the token the user was last given.
A token is also bound to its cluster, so a rebuilt cluster has none of the old tokens, and every file of the old
cluster's tokens is dead with it.

## The Nexus token and join key

A Nexus API token is a different credential from a cluster login.
It belongs to a user of the Nexus service, it is sent to Nexus as a bearer token, and it is never sent to the cluster.
What it may do depends on that user's role in the Nexus organization, so each module that calls Nexus says which calls
it makes.
Calls to Nexus always verify the certificate, and the cluster's `validate_certs` and `ca_path` do not apply to them, because
Nexus presents a publicly trusted certificate.

`nexus_registration` registers a cluster with a join key.
A join key is single use, the module sends it only when the cluster is not yet registered, and never returns it.
Registration is decided by the cluster's status, so a REGISTERED cluster is left alone and a rerun neither spends a key
nor mints one.
A key spent on a failed registration cannot be used again ([G-NEXUS-KEY](../reference/gaps.md)).
With `nexus_api_token` set and no `join_key`, the module mints a key in Nexus and uses that.
[Licensing and capacity](licensing-and-capacity.md) covers what Nexus is for.

Registration writes send no `If-Match`, because the cluster's background rotation of its Nexus secret changes the shared
ETag and no registration write depends on what it read
([How a write is sent](state-management.md#how-a-write-is-sent)).
For the same reason, no other monitoring or Nexus setting should change while a registration runs.

## Learn more

- [Set up an inventory for your clusters](../how-to/set-up-inventory.md) gives every host its connection.
- [Keep secrets out of the inventory](../how-to/store-secrets.md) encrypts or looks up each secret.
- [Manage the cluster's TLS certificate](../how-to/manage-certificates.md) replaces the factory certificate and renews one.
- [Rotate the admin password](../how-to/rotate-admin-password.md) changes the password that logs every module in.
- [Rotate the access token a host connects with](../how-to/rotate-access-token.md)
  replaces the token a play logs in with, and moves the new bearer into the vault.
- [Register a cluster with Nexus](../how-to/nexus.md) registers a cluster with a join key or an API token.
- [Rebuild an unprotected edge](../how-to/edge-rebuild.md) replays the certificate switch for a rebuilt edge.
- [Inventory variables](../reference/variables.md#connection) lists the connection variables and their defaults.
- [Troubleshooting](../reference/troubleshooting.md#connecting) quotes the messages a failed connection gives.
- [Refusals and guards](refusals-and-guards.md) explains why the identity guard has no consent flag.
